"""调度与通知应用服务（M11 / W11，§M11 冻结口径）。

职责划分：
- ScheduleService：计划 CRUD——cron 五字段与 IANA 时区校验、项目归属核验、
  幂等创建、下次触发预览（未来 3 次）、暂停/恢复时重算 next_at；
- SchedulerService：tick 扫描触发、确认上传事件触发、任务生命周期 → 站内消息
  同步、通知独立投递/重试（绝不重跑业务任务）；
- NotificationService：站内消息查询与已读标记。

触发纪律（§M11）：
- 行锁 FOR UPDATE SKIP LOCKED：双调度器竞争时同一行只被一个调度器处理；
- 触发键唯一（source_id + fire_key）：每个触发键至多一个任务；唯一约束冲突
  时不创建第二个任务，仅推进 next_at；
- 停机补跑仅窗口内最近一次；超过 24 小时记为跳过（不建任务）；
- DST 缺失时间跳过；重复本地时刻仅触发一次（fire_key 按本地时刻生成）。
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from atlas.application.task import (
    IDEMPOTENCY_RETENTION,
    KINDS,
    MAX_GOAL_LENGTH,
    TaskService,
    request_hash,
)
from atlas.domain.scheduling import (
    CATCHUP_WINDOW,
    MORNING_REPORT_TEMPLATE,
    SCAN_INTERVAL_SECONDS,
    Notification,
    NotificationKind,
    NotificationStatus,
    Schedule,
    ScheduleError,
    SourceType,
    TriggerOutcome,
    TriggerRecord,
    compute_next_at,
    fire_key_for,
    missed_occurrences,
    next_occurrences,
    upload_fire_key,
    validate_cron,
    validate_timezone,
)
from atlas.domain.task import TaskStatus
from atlas.ports.auth import Clock
from atlas.ports.scheduling import (
    NotificationRepositoryPort,
    OutboxRepositoryPort,
    PushChannelPort,
    ScheduleRepositoryPort,
    TriggerRepositoryPort,
)
from atlas.ports.task import (
    IdempotencyRecord,
    IdempotencyRepository,
    ProjectRepository,
    TaskEventRepository,
    TaskRepository,
)

logger = logging.getLogger(__name__)

ROUTE_CREATE_SCHEDULE = "POST /schedules"
MAX_SCHEDULE_NAME_LENGTH = 100
CATCHUP_POLICIES = ("catchup_latest", "skip")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

# 任务状态 → 站内消息 kind（§M11：完成/待批/失败/核查进入站内消息）
STATUS_NOTIFICATION_KINDS: dict[TaskStatus, NotificationKind] = {
    TaskStatus.SUCCEEDED: NotificationKind.TASK_DONE,
    TaskStatus.WAITING_APPROVAL: NotificationKind.TASK_PENDING_APPROVAL,
    TaskStatus.FAILED: NotificationKind.TASK_FAILED,
    TaskStatus.NEEDS_REVIEW: NotificationKind.TASK_REVIEW,
}
NOTIFICATION_TITLES: dict[NotificationKind, str] = {
    NotificationKind.TASK_DONE: "任务已完成",
    NotificationKind.TASK_PENDING_APPROVAL: "任务待审批",
    NotificationKind.TASK_FAILED: "任务失败",
    NotificationKind.TASK_REVIEW: "任务待核查",
}

# 通知独立投递退避（秒）：只重发消息，绝不重跑业务任务
RETRY_BACKOFF_BASE_SECONDS = 60
RETRY_BACKOFF_CAP_SECONDS = 3600


class ScheduleService:
    """计划 CRUD（API 与 worker 共用）。"""

    def __init__(
        self,
        *,
        schedules: ScheduleRepositoryPort,
        projects: ProjectRepository,
        idempotency: IdempotencyRepository,
        clock: Clock,
        db: Session,
    ):
        self._schedules = schedules
        self._projects = projects
        self._idempotency = idempotency
        self._clock = clock
        self._db = db

    # -- 校验 --

    def _validate_name(self, name: str) -> str:
        name = (name or "").strip()
        if not name or len(name) > MAX_SCHEDULE_NAME_LENGTH or _CONTROL_CHARS.search(name):
            raise ScheduleError(
                "VALIDATION_ERROR",
                f"计划名须为 1–{MAX_SCHEDULE_NAME_LENGTH} 字符且不含控制字符",
                status=422,
            )
        return name

    def _validate_template(self, template: dict) -> dict:
        if not isinstance(template, dict):
            raise ScheduleError("VALIDATION_ERROR", "workflow_template 须为对象", status=422)
        workflow = template.get("workflow")
        if not isinstance(workflow, dict):
            raise ScheduleError(
                "VALIDATION_ERROR", "workflow_template.workflow 须为对象", status=422
            )
        if workflow.get("kind") not in KINDS:
            raise ScheduleError("VALIDATION_ERROR", "工作流 kind 不受支持", status=422)
        goal = workflow.get("goal")
        if not isinstance(goal, str) or not (1 <= len(goal) <= MAX_GOAL_LENGTH):
            raise ScheduleError(
                "VALIDATION_ERROR", f"工作流 goal 长度须为 1–{MAX_GOAL_LENGTH}", status=422
            )
        return template

    def _validate_catchup(self, policy: str) -> None:
        if policy not in CATCHUP_POLICIES:
            raise ScheduleError(
                "VALIDATION_ERROR",
                f"catchup_policy 仅支持 {'/'.join(CATCHUP_POLICIES)}",
                status=422,
            )

    # -- 响应 --

    @staticmethod
    def _preview(schedule: Schedule, now: datetime) -> list[dict]:
        """未来 3 次触发预览：欠账计划从欠账时刻起算，其余从当前时刻起算。"""
        anchor = schedule.next_at - timedelta(microseconds=1) if schedule.next_at <= now else now
        try:
            occurrences = next_occurrences(schedule.cron_expr, schedule.timezone, anchor, count=3)
        except ScheduleError:
            return []
        return [{"at_utc": utc.isoformat(), "local_time": local} for utc, local in occurrences]

    def _to_dict(self, schedule: Schedule, now: datetime) -> dict:
        return {
            "schedule_id": schedule.schedule_id,
            "project_id": schedule.project_id,
            "name": schedule.name,
            "cron_expr": schedule.cron_expr,
            "timezone": schedule.timezone,
            "next_at": schedule.next_at.isoformat(),
            "enabled": schedule.enabled,
            "catchup_policy": schedule.catchup_policy,
            "workflow_template": schedule.workflow_template,
            "next_occurrences": self._preview(schedule, now),
            "created_at": schedule.created_at.isoformat() if schedule.created_at else None,
            "updated_at": schedule.updated_at.isoformat() if schedule.updated_at else None,
        }

    # -- 命令 --

    async def create(
        self,
        *,
        owner_id: str,
        project_id: str,
        name: str,
        cron_expr: str,
        timezone: str,
        workflow_template: dict | None = None,
        catchup_policy: str = "catchup_latest",
        idempotency_key: str,
    ) -> dict:
        name = self._validate_name(name)
        validate_cron(cron_expr)
        validate_timezone(timezone)
        self._validate_catchup(catchup_policy)
        template = self._validate_template(
            workflow_template if workflow_template is not None else dict(MORNING_REPORT_TEMPLATE)
        )
        project = await self._projects.get_for_owner(project_id, owner_id)
        if project is None:
            raise ScheduleError("PROJECT_NOT_FOUND", "项目不存在或不可见", status=404)

        digest = request_hash(
            {
                "project_id": project_id,
                "name": name,
                "cron_expr": cron_expr,
                "timezone": timezone,
                "workflow_template": template,
                "catchup_policy": catchup_policy,
            }
        )
        existing = await self._idempotency.get(owner_id, ROUTE_CREATE_SCHEDULE, idempotency_key)
        if existing is not None:
            if existing.request_hash == digest:
                return existing.response
            raise ScheduleError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", status=409)

        now = self._clock.now()
        schedule = Schedule(
            schedule_id=str(uuid.uuid4()),
            owner_id=owner_id,
            project_id=project_id,
            name=name,
            cron_expr=cron_expr,
            timezone=timezone,
            next_at=compute_next_at(cron_expr, timezone, now),
            workflow_template=template,
            enabled=True,
            catchup_policy=catchup_policy,
        )
        saved = await self._schedules.add(schedule)
        response = self._to_dict(saved, now)
        inserted = await self._idempotency.insert(
            IdempotencyRecord(
                owner_id=owner_id,
                route=ROUTE_CREATE_SCHEDULE,
                key=idempotency_key,
                request_hash=digest,
                status_code=201,
                response=response,
                expires_at=now + IDEMPOTENCY_RETENTION,
            )
        )
        if not inserted:
            # 并发同键竞争：放弃本次创建，重放对方结果
            self._db.rollback()
            existing = await self._idempotency.get(owner_id, ROUTE_CREATE_SCHEDULE, idempotency_key)
            if existing is not None and existing.request_hash == digest:
                return existing.response
            raise ScheduleError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", status=409)
        self._db.commit()
        return response

    async def update(
        self,
        owner_id: str,
        schedule_id: str,
        *,
        name: str | None = None,
        cron_expr: str | None = None,
        timezone: str | None = None,
        workflow_template: dict | None = None,
        catchup_policy: str | None = None,
        enabled: bool | None = None,
    ) -> dict:
        schedule = await self._schedules.get(schedule_id)
        if schedule is None or schedule.owner_id != owner_id:
            raise ScheduleError("SCHEDULE_NOT_FOUND", "计划不存在或不可见", status=404)
        now = self._clock.now()

        if name is not None:
            schedule.name = self._validate_name(name)
        if cron_expr is not None:
            validate_cron(cron_expr)
            schedule.cron_expr = cron_expr
        if timezone is not None:
            validate_timezone(timezone)
            schedule.timezone = timezone
        if workflow_template is not None:
            schedule.workflow_template = self._validate_template(workflow_template)
        if catchup_policy is not None:
            self._validate_catchup(catchup_policy)
            schedule.catchup_policy = catchup_policy

        resuming = enabled is True and not schedule.enabled
        if enabled is not None:
            schedule.enabled = enabled
        # 恢复启用或 cron/时区变更 → 从当前时刻重算（暂停期间欠账不补跑）
        if resuming or cron_expr is not None or timezone is not None:
            schedule.next_at = compute_next_at(schedule.cron_expr, schedule.timezone, now)
        schedule.updated_at = now

        saved = await self._schedules.update(schedule)
        return self._to_dict(saved, now)

    async def delete(self, owner_id: str, schedule_id: str) -> None:
        schedule = await self._schedules.get(schedule_id)
        if schedule is None or schedule.owner_id != owner_id:
            raise ScheduleError("SCHEDULE_NOT_FOUND", "计划不存在或不可见", status=404)
        await self._schedules.delete(schedule_id)

    # -- 查询 --

    async def list_for_owner(self, owner_id: str) -> list[dict]:
        now = self._clock.now()
        schedules = await self._schedules.list_for_owner(owner_id)
        return [self._to_dict(schedule, now) for schedule in schedules]

    async def get(self, owner_id: str, schedule_id: str) -> dict:
        schedule = await self._schedules.get(schedule_id)
        if schedule is None or schedule.owner_id != owner_id:
            raise ScheduleError("SCHEDULE_NOT_FOUND", "计划不存在或不可见", status=404)
        return self._to_dict(schedule, self._clock.now())


class SchedulerService:
    """调度入口（worker 每 SCAN_INTERVAL_SECONDS 调用一次 tick）。"""

    def __init__(
        self,
        *,
        schedules: ScheduleRepositoryPort,
        triggers: TriggerRepositoryPort,
        notifications: NotificationRepositoryPort,
        outbox: OutboxRepositoryPort,
        tasks: TaskService,
        task_repo: TaskRepository,
        events: TaskEventRepository,
        clock: Clock,
        db: Session,
        push_channel: PushChannelPort | None = None,
    ):
        self._schedules = schedules
        self._triggers = triggers
        self._notifications = notifications
        self._outbox = outbox
        self._tasks = tasks
        self._task_repo = task_repo
        self._events = events
        self._clock = clock
        self._db = db
        self._push_channel = push_channel

    # -- tick 扫描触发 --

    async def tick(self, now: datetime | None = None) -> dict:
        """扫描到期计划并触发。返回本轮统计（created/duplicate/skipped/errors）。"""
        now = now or self._clock.now()
        stats = {
            "due": 0,
            "created": 0,
            "duplicate": 0,
            "skipped_out_of_window": 0,
            "errors": 0,
        }
        schedules = await self._schedules.lock_due(now)
        stats["due"] = len(schedules)
        for schedule in schedules:
            try:
                outcome = await self._fire_schedule(schedule, now)
            except Exception:
                # 单个计划失败不拖累整轮：回滚本计划未提交工作，下轮重试
                self._db.rollback()
                stats["errors"] += 1
                logger.exception("计划触发失败（schedule=%s）", schedule.schedule_id)
                continue
            stats[outcome] = stats.get(outcome, 0) + 1
        return stats

    async def _fire_schedule(self, schedule: Schedule, now: datetime) -> str:
        missed = missed_occurrences(schedule.cron_expr, schedule.timezone, schedule.next_at, now)
        if not missed:
            # 防御分支：lock_due 保证 next_at <= now，missed 不会为空
            schedule.next_at = compute_next_at(schedule.cron_expr, schedule.timezone, now)
            schedule.updated_at = now
            await self._schedules.update(schedule)
            return "duplicate"
        lateness = now - schedule.next_at
        if schedule.catchup_policy == "skip" and lateness > timedelta(
            seconds=SCAN_INTERVAL_SECONDS * 2
        ):
            return await self._skip_occurrence(schedule, missed[0][1], now)
        if len(missed) > 1 and lateness > CATCHUP_WINDOW:
            # 停机超过 24 小时窗口：记为跳过，不创建任务
            return await self._skip_occurrence(schedule, missed[0][1], now)

        # 补跑仅窗口内最近一次：取最后一个欠账时刻；正常准点时即当次时刻
        fire_utc, fire_local = missed[-1]
        fire_key = fire_key_for(schedule.schedule_id, fire_local)
        trigger = TriggerRecord(
            trigger_id=str(uuid.uuid4()),
            source_id=schedule.schedule_id,
            source_type=SourceType.SCHEDULE,
            fire_key=fire_key,
            task_id=None,
            outcome=TriggerOutcome.CREATED,
            fired_at=now,
        )
        inserted = await self._triggers.insert(trigger)
        if not inserted:
            # 重复触发键（双调度器竞争 / 重复事件）：不创建第二个任务，仅推进
            schedule.next_at = compute_next_at(schedule.cron_expr, schedule.timezone, fire_utc)
            schedule.updated_at = now
            await self._schedules.update(schedule)
            return "duplicate"

        body = self._workflow_body(schedule)
        created = await self._tasks.create_task(
            owner_id=schedule.owner_id,
            body=body,
            idempotency_key=fire_key,
            trace_id=f"scheduler:{schedule.schedule_id}:{fire_local}",
        )
        await self._triggers.set_task_id(trigger.trigger_id, created.response["id"])
        schedule.next_at = compute_next_at(schedule.cron_expr, schedule.timezone, fire_utc)
        schedule.updated_at = now
        await self._schedules.update(schedule)
        return "created"

    async def _skip_occurrence(self, schedule: Schedule, fire_local: str, now: datetime) -> str:
        """记录跳过（不创建任务）并推进到下一个未来触发时刻。"""
        trigger = TriggerRecord(
            trigger_id=str(uuid.uuid4()),
            source_id=schedule.schedule_id,
            source_type=SourceType.SCHEDULE,
            fire_key=fire_key_for(schedule.schedule_id, fire_local),
            task_id=None,
            outcome=TriggerOutcome.SKIPPED_OUT_OF_WINDOW,
            fired_at=now,
        )
        await self._triggers.insert(trigger)  # 冲突 → 已记录过，仍推进
        schedule.next_at = compute_next_at(schedule.cron_expr, schedule.timezone, now)
        schedule.updated_at = now
        await self._schedules.update(schedule)
        return "skipped_out_of_window"

    @staticmethod
    def _workflow_body(schedule: Schedule) -> dict:
        workflow = schedule.workflow_template.get("workflow") or {}
        return {
            "kind": workflow.get("kind", "research"),
            "goal": workflow.get("goal", f"计划任务：{schedule.name}"),
            "project_id": schedule.project_id,
        }

    # -- 确认上传事件（首版唯一文件事件来源；不监视宿主目录） --

    async def handle_upload_event(
        self,
        *,
        source_id: str,
        event_id: str,
        owner_id: str,
        project_id: str,
        goal: str,
        kind: str = "knowledge",
        now: datetime | None = None,
    ) -> dict:
        """确认上传事件触发：source_id + event_id 去重，重复事件不建第二个任务。"""
        now = now or self._clock.now()
        fire_key = upload_fire_key(source_id, event_id)
        trigger = TriggerRecord(
            trigger_id=str(uuid.uuid4()),
            source_id=source_id,
            source_type=SourceType.UPLOAD,
            fire_key=fire_key,
            task_id=None,
            outcome=TriggerOutcome.CREATED,
            fired_at=now,
        )
        inserted = await self._triggers.insert(trigger)
        if not inserted:
            return {"outcome": "duplicate", "fire_key": fire_key, "task_id": None}
        try:
            created = await self._tasks.create_task(
                owner_id=owner_id,
                body={"kind": kind, "goal": goal, "project_id": project_id},
                idempotency_key=fire_key,
                trace_id=f"upload:{source_id}:{event_id}",
            )
        except Exception:
            self._db.rollback()  # 触发记录随事务回滚，事件可重试
            raise
        task_id = created.response["id"]
        await self._triggers.set_task_id(trigger.trigger_id, task_id)
        return {"outcome": "created", "fire_key": fire_key, "task_id": task_id}

    # -- 任务生命周期 → 站内消息 --

    async def sync_task_notifications(self, now: datetime | None = None, limit: int = 50) -> int:
        """扫描处于 完成/待批/失败/核查 状态的任务 → 站内消息（幂等）。

        event_id = task_id:最新seq:kind，唯一约束去重；重复同步不产生第二条消息。
        本方法只读任务、只写消息，绝不修改任务或业务状态。
        """
        statuses = list(STATUS_NOTIFICATION_KINDS.keys())
        tasks = await self._task_repo.list_by_statuses(statuses, limit)
        created = 0
        for task in tasks:
            kind = STATUS_NOTIFICATION_KINDS[task.status]
            seq = await self._events.latest_seq(task.id)
            event_id = f"{task.id}:{seq}:{kind.value}"
            title = NOTIFICATION_TITLES[kind]
            goal_brief = task.goal[:60] + ("…" if len(task.goal) > 60 else "")
            notification = Notification(
                notification_id=str(uuid.uuid4()),
                owner_id=task.owner_id,
                event_id=event_id,
                kind=kind,
                title=title,
                body=f"任务「{goal_brief}」已{title}，请到任务列表查看。",
                channel="inapp",
                status=NotificationStatus.SENT,
            )
            inserted = await self._notifications.insert(notification)
            if inserted:
                created += 1
        return created

    # -- 通知独立投递/重试（绝不重跑业务） --

    async def retry_notifications(self, now: datetime | None = None, limit: int = 20) -> dict:
        """到期的 PENDING/FAILED 通知独立投递；失败按退避重排重试时刻。"""
        now = now or self._clock.now()
        stats = {"attempted": 0, "sent": 0, "rescheduled": 0}
        due = await self._notifications.due_for_retry(now, limit)
        for notification in due:
            stats["attempted"] += 1
            attempt = notification.attempt + 1
            delivered = await self._deliver(notification)
            if delivered:
                await self._notifications.mark_sent(
                    notification.notification_id, now, attempt=attempt
                )
                stats["sent"] += 1
            else:
                backoff = min(
                    RETRY_BACKOFF_CAP_SECONDS,
                    RETRY_BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)),
                )
                await self._notifications.mark_failed_for_retry(
                    notification.notification_id,
                    now,
                    now + timedelta(seconds=backoff),
                    attempt=attempt,
                )
                stats["rescheduled"] += 1
        return stats

    async def _deliver(self, notification: Notification) -> bool:
        if notification.channel == "inapp":
            return True  # 站内渠道：API 列表即送达（入库即 SENT）
        if self._push_channel is None:
            # 诚实标记：外部推送渠道未配置（可选能力），不以模拟渠道冒充送达
            logger.warning("外部推送渠道未配置，通知暂不可达（event_id=%s）", notification.event_id)
            return False
        try:
            return await self._push_channel.send(notification)
        except Exception:
            logger.exception("推送渠道异常（event_id=%s）", notification.event_id)
            return False


class NotificationService:
    """站内消息查询与已读（API 用）。"""

    def __init__(self, *, notifications: NotificationRepositoryPort, clock: Clock, db: Session):
        self._notifications = notifications
        self._clock = clock
        self._db = db

    @staticmethod
    def _to_dict(notification: Notification) -> dict:
        return {
            "notification_id": notification.notification_id,
            "kind": str(notification.kind),
            "title": notification.title,
            "body": notification.body,
            "channel": notification.channel,
            "status": str(notification.status),
            "attempt": notification.attempt,
            "read_at": notification.read_at.isoformat() if notification.read_at else None,
            "created_at": notification.created_at.isoformat() if notification.created_at else None,
        }

    async def list_for_owner(
        self, owner_id: str, *, status: str | None = None, limit: int = 20
    ) -> list[dict]:
        if status is not None and status not in {s.value for s in NotificationStatus}:
            raise ScheduleError(
                "VALIDATION_ERROR", "status 仅支持 pending/sent/failed/read", status=422
            )
        items = await self._notifications.list_for_owner(owner_id, status=status, limit=limit)
        return [self._to_dict(item) for item in items]

    async def mark_read(self, owner_id: str, notification_id: str) -> dict:
        notification = await self._notifications.get(notification_id)
        if notification is None or notification.owner_id != owner_id:
            raise ScheduleError("NOTIFICATION_NOT_FOUND", "通知不存在或不可见", status=404)
        await self._notifications.mark_read(notification_id, self._clock.now())
        # 重取最新状态（已读标记与 read_at 以库内为准；重复标记幂等）
        notification = await self._notifications.get(notification_id)
        assert notification is not None
        return self._to_dict(notification)
