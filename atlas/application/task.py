"""任务与事件用例（M02 / W02）。

契约（Atlas-02 §6）：创建幂等（Idempotency-Key）、命令携带 If-Match 版本、
事件事务内顺序编号（事务发件箱）、keyset 游标分页。
事务纪律：本服务负责 commit/rollback；仓储只 add/flush。
"""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from atlas.domain.policy import OperationState, operation_transition
from atlas.domain.task import (
    TERMINAL_STATUSES,
    TaskCommand,
    TaskStatus,
    allowed_actions,
    command_transition,
    internal_transition,
)
from atlas.ports.auth import AuditSink, Clock
from atlas.ports.operations import OperationRecord, OperationRepository
from atlas.ports.task import (
    IdempotencyRecord,
    IdempotencyRepository,
    ProjectRepository,
    RunRecord,
    RunRepository,
    TaskEventRecord,
    TaskEventRepository,
    TaskRecord,
    TaskRepository,
)

MAX_GOAL_LENGTH = 16000
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
IDEMPOTENCY_RETENTION = timedelta(days=7)  # 「至少保留 7 天」；清理作业 W13
KINDS = ("chat", "research", "knowledge", "build", "learn")
MAX_STEPS_LIMIT = 30
MAX_ACTIVE_SECONDS = 1800
ROUTE_CREATE_TASK = "POST /tasks"
ROUTE_COMMANDS = "POST /tasks/{id}/commands"
TERMINAL_EVENT = "task.finished"

#: 可由服务层发射的冻结非状态事件类型（W02 设计冻结；W05 增加发射通道，ADR-0005）
EMITTABLE_EVENT_TYPES = frozenset({"approval.requested", "input.requested", "artifact.ready"})

#: A01 修复：人工核查明确拒绝的占位证据（旧前端在输入为空时自动填入「（无）」）
RECONCILE_PLACEHOLDER_EVIDENCE = frozenset(
    {"（无）", "(无)", "无", "none", "n/a", "null", "-", "—", "nil"}
)


class TaskError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int = 400,
        retryable: bool = False,
        details: dict | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable
        self.details = details or {}


def request_hash(body: dict) -> str:
    """规范化请求摘要：键排序、紧凑分隔符、UTF-8。"""
    raw = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _evidence_digest(evidence: str) -> str:
    """A01：证据正文的受控引用（SHA-256 摘要前 16 位），正文不落库不外发。"""
    return hashlib.sha256((evidence or "").strip().encode("utf-8")).hexdigest()[:16]


def _validate_reconcile(resolution: str | None, evidence: str) -> None:
    """A01：核查命令必须给出明确结论与有效证据，否则 422 拒绝且任务保持冻结。"""
    if resolution not in ("succeeded", "not_executed"):
        raise TaskError(
            "VALIDATION_ERROR",
            "核查命令必须给出明确结论（succeeded / not_executed）",
            status=422,
        )
    text = (evidence or "").strip()
    if (
        not text
        or text in RECONCILE_PLACEHOLDER_EVIDENCE
        or text.lower() in RECONCILE_PLACEHOLDER_EVIDENCE
    ):
        raise TaskError(
            "VALIDATION_ERROR",
            "核查命令必须附带有效证据（不接受空值或占位文本）",
            status=422,
        )


def encode_cursor(created_at: datetime, task_id: str) -> str:
    raw = json.dumps({"t": created_at.isoformat(), "id": task_id}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        return datetime.fromisoformat(raw["t"]), str(raw["id"])
    except Exception as exc:
        raise TaskError("INVALID_CURSOR", "分页游标无效") from exc


@dataclass(frozen=True)
class CreatedTask:
    status_code: int
    response: dict


class TaskService:
    def __init__(
        self,
        *,
        tasks: TaskRepository,
        events: TaskEventRepository,
        idempotency: IdempotencyRepository,
        projects: ProjectRepository,
        runs: RunRepository,
        clock: Clock,
        db: Session,
        operations: OperationRepository | None = None,
        audit: AuditSink | None = None,
    ):
        self._tasks = tasks
        self._events = events
        self._idempotency = idempotency
        self._projects = projects
        self._runs = runs
        self._clock = clock
        self._db = db
        # A01：核查命令需要同步 UNKNOWN 操作账本并写审计；未注入时仅做任务状态转换（单测夹具）
        self._operations = operations
        self._audit = audit

    # -- 查询 --

    async def get_record(self, owner_id: str, task_id: str) -> TaskRecord:
        record = await self._tasks.get_for_owner(task_id, owner_id)
        if record is None:
            raise TaskError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        record.last_seq = await self._events.latest_seq(task_id)
        return record

    async def list_records(
        self,
        owner_id: str,
        *,
        project_id: str | None = None,
        status: TaskStatus | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> tuple[list[TaskRecord], str | None]:
        limit = min(max(limit, 1), MAX_LIMIT)
        after = decode_cursor(cursor) if cursor else None
        records, next_key = await self._tasks.list_for_owner(
            owner_id, project_id=project_id, status=status, after=after, limit=limit
        )
        for record in records:
            # W02 接受每页 N 次 latest_seq；批量聚合在 W10 性能优化时处理
            record.last_seq = await self._events.latest_seq(record.id)
        next_cursor = encode_cursor(*next_key) if next_key else None
        return records, next_cursor

    async def fetch_events_after(
        self, task_id: str, after_seq: int, limit: int = 200
    ) -> list[TaskEventRecord]:
        """前置条件：调用方已完成归属校验（get_record）。SSE 循环内部使用。"""
        return await self._events.list_after(task_id, after_seq, limit)

    async def list_queued_tasks(self, limit: int = 10) -> list[TaskRecord]:
        """供 Worker 调度（W02 模拟；W03 改为 FOR UPDATE SKIP LOCKED 租约领取）。"""
        return await self._tasks.list_queued(limit)

    async def get_conversation(self, owner_id: str, task_id: str) -> dict:
        """W19 会话谱系查询：任务 → 根任务 → 按创建时间排序的用户/助手消息对。

        助手回答取 step 事件（chat-answer 且含 answer 字段）的最后一条；
        未生成（QUEUED/RUNNING）时 content 为 null，前端按任务状态呈现。
        """
        task = await self.get_record(owner_id, task_id)  # 归属校验 + last_seq
        root = task
        while root.parent_id:
            parent = await self._tasks.get_for_owner(root.parent_id, owner_id)
            if parent is None:  # 防御：父链断裂停在当前可见根
                break
            root = parent
        lineage = [root]
        frontier = [root]
        while frontier:
            children: list[TaskRecord] = []
            for item in frontier:
                children.extend(await self._tasks.list_children(item.id))
            lineage.extend(children)
            frontier = children
        lineage.sort(key=lambda t: (t.created_at, t.id))
        messages: list[dict] = []
        for item in lineage:
            messages.append(
                {
                    "role": "user",
                    "task_id": item.id,
                    "content": item.goal,
                    "status": item.status.value,
                    "created_at": item.created_at.isoformat(),
                }
            )
            messages.append(
                {
                    "role": "assistant",
                    "task_id": item.id,
                    "content": await self._assistant_answer(item.id),
                    "status": item.status.value,
                    "created_at": item.updated_at.isoformat(),
                }
            )
        return {"conversation_id": root.id, "messages": messages}

    async def _assistant_answer(self, task_id: str) -> str | None:
        answer: str | None = None
        for event in await self._events.list_after(task_id, 0, limit=500):
            payload = event.payload
            if (
                isinstance(payload, dict)
                and payload.get("step_id") == "chat-answer"
                and isinstance(payload.get("answer"), str)
            ):
                answer = payload["answer"]  # 取最后一条最终事件
        return answer

    def snapshot(self, task: TaskRecord) -> dict:
        return {
            "id": task.id,
            "project_id": task.project_id,
            "kind": task.kind,
            "goal": task.goal,
            "privacy": task.privacy,
            "priority": task.priority,
            "parent_id": task.parent_id,
            "status": task.status.value,
            "version": task.version,
            "last_seq": task.last_seq,
            "available_actions": allowed_actions(task.status),
            "created_at": task.created_at.isoformat(),
            "updated_at": task.updated_at.isoformat(),
            "events_url": f"/api/v1/tasks/{task.id}/events",
        }

    # -- 创建（幂等） --

    async def create_task(
        self,
        *,
        owner_id: str,
        body: dict,
        idempotency_key: str,
        trace_id: str,
    ) -> CreatedTask:
        self._validate_create_body(body)

        # 先核验访问权（项目归属），再读幂等记录（Atlas-02 §6）
        project_id = body.get("project_id")
        if project_id:
            project = await self._projects.get_for_owner(project_id, owner_id)
            if project is None:
                raise TaskError("PROJECT_NOT_FOUND", "项目不存在或不可见", status=404)
        else:
            project = await self._projects.ensure_default(owner_id)
            project_id = project.id

        # W19：对话跟进——conversation_id（W02 契约预留字段）或 parent_id → 父链接；
        # 校验：必须存在、同属主、且为 chat 任务
        parent_id = body.get("parent_id") or body.get("conversation_id")
        if parent_id:
            parent = await self._tasks.get_for_owner(str(parent_id), owner_id)
            if parent is None:
                raise TaskError("PARENT_NOT_FOUND", "父任务不存在或不可见", status=404)
            if parent.kind != "chat":
                raise TaskError(
                    "PARENT_INVALID",
                    "parent_id 只能指向 chat 任务（对话跟进）",
                    status=400,
                )

        digest = request_hash(body)
        existing = await self._idempotency.get(owner_id, ROUTE_CREATE_TASK, idempotency_key)
        if existing is not None:
            if existing.request_hash == digest:
                return CreatedTask(existing.status_code, existing.response)
            raise TaskError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", status=409)

        now = self._clock.now()
        limits = body.get("limits") or {}
        task = TaskRecord(
            id=str(uuid.uuid4()),
            owner_id=owner_id,
            project_id=project_id,
            kind=body["kind"],
            goal=body["goal"],
            status=TaskStatus.QUEUED,
            version=1,
            privacy=body.get("privacy", "private"),
            priority=int(body.get("priority", 0)),
            available_at=now,
            parent_id=parent_id,
            created_at=now,
            updated_at=now,
            # B02（W20 第二轮）：材料引用持久化（learn 任务 Worker 分派时解析 lesson_id）
            material_refs=[str(ref) for ref in (body.get("material_refs") or [])],
        )
        await self._tasks.add(task)
        run = RunRecord(
            id=str(uuid.uuid4()),
            task_id=task.id,
            graph_version="w02-mock",
            epoch=0,
            lease_owner="",
            lease_until=None,
            attempt=0,
            remaining_steps=limits.get("max_steps"),
            created_at=now,
            updated_at=now,
        )
        await self._runs.add(run)
        # 记录本次联网搜索的明确授权，历史任务及重跑任务不自动继承：
        # research 需公开隐私 + 显式 scope；chat 仅需显式 scope（对话页勾选，
        # 页面明示消息原文会发送给搜索引擎）。Worker 分派时校验该事件。
        public_search = "web.public.read" in (body.get("requested_scopes") or []) and (
            task.kind == "chat" or (task.kind == "research" and task.privacy == "public")
        )
        await self._append_event(
            task,
            "task.created",
            trace_id=trace_id,
            extra={"public_search": True} if public_search else None,
        )
        response = self._creation_response(task)

        record = IdempotencyRecord(
            owner_id=owner_id,
            route=ROUTE_CREATE_TASK,
            key=idempotency_key,
            request_hash=digest,
            status_code=202,
            response=response,
            expires_at=now + IDEMPOTENCY_RETENTION,
        )
        inserted = await self._idempotency.insert(record)
        if not inserted:
            # 并发竞争：同键记录已被另一请求写入。放弃本次创建，重放对方结果
            self._db.rollback()
            existing = await self._idempotency.get(owner_id, ROUTE_CREATE_TASK, idempotency_key)
            if existing is not None and existing.request_hash == digest:
                return CreatedTask(existing.status_code, existing.response)
            raise TaskError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", status=409)
        self._db.commit()
        return CreatedTask(202, response)

    def _validate_create_body(self, body: dict) -> None:
        kind = body.get("kind")
        goal = body.get("goal")
        if kind not in KINDS:
            raise TaskError("VALIDATION_ERROR", "kind 不受支持", status=422)
        if not isinstance(goal, str) or not (1 <= len(goal) <= MAX_GOAL_LENGTH):
            raise TaskError("VALIDATION_ERROR", "goal 长度须为 1–16000", status=422)
        if kind == "build" and not body.get("project_id"):
            raise TaskError("VALIDATION_ERROR", "build 任务必须指定 project_id", status=422)
        if kind == "learn" and not body.get("material_refs"):
            raise TaskError("VALIDATION_ERROR", "learn 任务必须提供 material_refs", status=422)
        limits = body.get("limits") or {}
        max_steps = limits.get("max_steps")
        if max_steps is not None and not (1 <= int(max_steps) <= MAX_STEPS_LIMIT):
            raise TaskError("VALIDATION_ERROR", "max_steps 超过服务端上限", status=422)
        active_seconds = limits.get("active_seconds")
        if active_seconds is not None and not (1 <= int(active_seconds) <= MAX_ACTIVE_SECONDS):
            raise TaskError("VALIDATION_ERROR", "active_seconds 超过服务端上限", status=422)

    def _creation_response(self, task: TaskRecord) -> dict:
        return {
            "id": task.id,
            "status": task.status.value,
            "version": task.version,
            "last_seq": task.last_seq,
            "events_url": f"/api/v1/tasks/{task.id}/events",
        }

    # -- 命令 --

    async def apply_command(
        self,
        *,
        owner_id: str,
        task_id: str,
        command: TaskCommand,
        expected_version: int,
        trace_id: str,
        resolution: str | None = None,
        evidence: str = "",
        input_ref: str = "",
        op_key: str = "",
    ) -> CreatedTask:
        # 锁定任务行后按提交顺序处理（Atlas-02 §3.1）
        task = await self._tasks.get_for_owner(task_id, owner_id, lock=True)
        if task is None:
            raise TaskError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        if task.version != expected_version:
            raise TaskError(
                "VERSION_CONFLICT",
                "任务版本已变化，请以最新版本重试",
                status=409,
                details={"current_version": task.version},
            )
        # A01/A02 修复：命令内容校验先于状态转换；422 拒绝时任务保持原状态（冻结）
        if command is TaskCommand.RECONCILE:
            _validate_reconcile(resolution, evidence)
        if command is TaskCommand.REPLY and not input_ref.strip():
            raise TaskError("VALIDATION_ERROR", "回复命令必须附带输入内容", status=422)

        # B01：核查逐笔绑定目标操作——任务下存在待核查（UNKNOWN）操作时必须指定 op_key，
        # 且一次只确认该笔；目标不存在/不属于本任务 → 404，非待核查状态（如已被下游
        # 回执确认）→ 409；两种拒绝均不修改账本。
        reconcile_operation: OperationRecord | None = None
        pending_unknown: list[OperationRecord] = []
        if command is TaskCommand.RECONCILE:
            pending_unknown = await self._unknown_operations(task)
            if pending_unknown:
                target_key = op_key.strip()
                if not target_key:
                    raise TaskError(
                        "VALIDATION_ERROR",
                        "存在待核查操作，核查必须指定 op_key 逐笔进行",
                        status=422,
                    )
                candidate = (
                    await self._operations.get_by_op_key(target_key, lock=True)
                    if self._operations is not None
                    else None
                )
                if (
                    candidate is None
                    or candidate.task_id != task.id
                    or candidate.owner_id != owner_id
                ):
                    raise TaskError("OPERATION_NOT_FOUND", "目标操作不存在或不可见", status=404)
                if candidate.state is not OperationState.UNKNOWN:
                    raise TaskError(
                        "OPERATION_STATE_CONFLICT",
                        "目标操作并非待核查状态（可能已被下游回执确认）",
                        status=409,
                        details={"state": candidate.state.value},
                    )
                reconcile_operation = candidate

        target = command_transition(task.status, command, resolution)
        if target is None:
            raise TaskError(
                "TASK_STATE_CONFLICT",
                "当前状态不允许该命令",
                status=409,
                details={"status": task.status.value, "action": command.value},
            )

        if command is TaskCommand.RERUN:
            child = await self._create_child(task, trace_id)
            self._db.commit()
            return CreatedTask(202, self._creation_response(child))

        now = self._clock.now()
        remaining_unknown = 0
        if reconcile_operation is not None:
            # B01：只同步目标操作的账本结论；其余待核查操作保持 UNKNOWN，任务保持冻结。
            remaining_unknown = len(pending_unknown) - 1
            trigger = "confirm" if resolution == "succeeded" else "not_sent"
            transition = operation_transition(OperationState.UNKNOWN, trigger)
            if transition is None:  # 冻结状态机下不可达；防御性拒绝
                raise TaskError("OPERATION_STATE_CONFLICT", "目标操作不能应用该结论", status=409)
            reconcile_operation.state = transition
            reconcile_operation.external_receipt = {
                "source": "manual_review",
                "conclusion": resolution,
                "evidence_digest": _evidence_digest(evidence),
                "reviewed_at": now.isoformat(),
            }
            if transition is OperationState.CONFIRMED:
                reconcile_operation.confirmed_at = now
            reconcile_operation.updated_at = now
            if remaining_unknown > 0:
                target = TaskStatus.NEEDS_REVIEW
            else:
                # 最后一笔：按全部操作结果确定可恢复或终止（有已确认成功 → 恢复；否则终止）
                # 目标笔的结论以内存状态为准（update 在目标计算之后执行）。
                confirmed = reconcile_operation.state is OperationState.CONFIRMED
                if not confirmed and self._operations is not None:
                    operations = await self._operations.list_for_task(task.id)
                    confirmed = any(
                        o.state is OperationState.CONFIRMED
                        for o in operations
                        if o.owner_id == owner_id and o.id != reconcile_operation.id
                    )
                target = TaskStatus.QUEUED if confirmed else TaskStatus.CANCELLED
        task.status = target
        task.version += 1
        task.updated_at = now
        if command is TaskCommand.REPLY:
            # A02：回复内容持久化到任务行，Worker 恢复中断时消费一次后清空
            task.pending_input = input_ref
        await self._tasks.update(task)
        if reconcile_operation is not None and self._operations is not None:
            await self._operations.update(reconcile_operation)
        command_extra: dict = {"action": command.value}
        if command is TaskCommand.RECONCILE:
            command_extra["resolution"] = resolution
            command_extra["evidence_digest"] = _evidence_digest(evidence)
            if reconcile_operation is not None:
                command_extra["op_key"] = reconcile_operation.op_key
                command_extra["operation_state"] = reconcile_operation.state.value
                command_extra["remaining_unknown"] = remaining_unknown
        await self._append_event(task, "task.status", trace_id=trace_id, extra=command_extra)
        if command is TaskCommand.RECONCILE:
            # A01/B01：审计关联具体操作、结论与证据摘要引用（正文不入账本与事件流）
            await self._record_reconcile_audit(
                task,
                resolution=resolution,
                evidence=evidence,
                trace_id=trace_id,
                operation=reconcile_operation,
                remaining_unknown=remaining_unknown,
                now=now,
            )
        if target in TERMINAL_STATUSES:
            await self._append_event(
                task,
                TERMINAL_EVENT,
                trace_id=trace_id,
                extra={"outcome": target.value},
            )
        self._db.commit()
        return CreatedTask(202, self.snapshot(task))

    async def _unknown_operations(self, task: TaskRecord) -> list[OperationRecord]:
        """B01：任务下待核查操作清单（属主匹配且状态 UNKNOWN）。未注入账本时为空。"""
        if self._operations is None:
            return []
        operations = await self._operations.list_for_task(task.id)
        return [
            operation
            for operation in operations
            if operation.owner_id == task.owner_id and operation.state is OperationState.UNKNOWN
        ]

    async def _record_reconcile_audit(
        self,
        task: TaskRecord,
        *,
        resolution: str | None,
        evidence: str,
        trace_id: str,
        operation: OperationRecord | None,
        remaining_unknown: int,
        now: datetime,
    ) -> None:
        """A01/B01：写核查审计——关联具体操作、结论与证据摘要引用。

        证据正文不入审计与事件流，只持久化 SHA-256 摘要作为受控证据引用；
        逐笔核查时 payload 携带 operation_id/op_key/operation_state/remaining_unknown，
        无账本绑定的核查（任务级结论）仅携带任务级字段。
        """
        if self._audit is None:
            return
        payload: dict = {
            "task_id": task.id,
            "conclusion": resolution,
            "evidence_digest": _evidence_digest(evidence),
        }
        if operation is not None:
            payload.update(
                {
                    "operation_id": operation.id,
                    "op_key": operation.op_key,
                    "operation_state": operation.state.value,
                    "remaining_unknown": remaining_unknown,
                }
            )
        await self._audit.record(
            actor_id=task.owner_id,
            action="task.reconcile",
            target=task.id,
            outcome=str(resolution),
            trace_id=trace_id,
            now=now,
            payload=payload,
        )

    async def _create_child(self, parent: TaskRecord, trace_id: str) -> TaskRecord:
        now = self._clock.now()
        child = TaskRecord(
            id=str(uuid.uuid4()),
            owner_id=parent.owner_id,
            project_id=parent.project_id,
            kind=parent.kind,
            goal=parent.goal,
            status=TaskStatus.QUEUED,
            version=1,
            privacy=parent.privacy,
            priority=parent.priority,
            available_at=now,
            parent_id=parent.id,
            created_at=now,
            updated_at=now,
        )
        await self._tasks.add(child)
        run = RunRecord(
            id=str(uuid.uuid4()),
            task_id=child.id,
            graph_version="w02-mock",
            epoch=0,
            lease_owner="",
            lease_until=None,
            attempt=0,
            remaining_steps=None,
            created_at=now,
            updated_at=now,
        )
        await self._runs.add(run)
        await self._append_event(
            child, "task.created", trace_id=trace_id, extra={"parent_id": parent.id}
        )
        return child

    # -- Worker 入口（W02 为模拟实现；真实租约、检查点与恢复是 W03） --

    async def mock_acquire(
        self,
        *,
        owner_id: str,
        task_id: str,
        lease_owner: str = "mock-worker",
        trace_id: str = "",
    ) -> TaskRecord:
        task = await self._tasks.get_for_owner(task_id, owner_id, lock=True)
        if task is None:
            raise TaskError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        target = internal_transition(task.status, "acquire")
        if target is None:
            raise TaskError(
                "TASK_STATE_CONFLICT",
                "当前状态不能领取执行",
                status=409,
                details={"status": task.status.value},
            )
        now = self._clock.now()
        run = await self._runs.get_active(task_id)
        if run is None:
            run = RunRecord(
                id=str(uuid.uuid4()),
                task_id=task_id,
                graph_version="w02-mock",
                epoch=1,
                lease_owner=lease_owner,
                lease_until=None,
                attempt=1,
                remaining_steps=None,
                created_at=now,
                updated_at=now,
            )
            await self._runs.add(run)
        else:
            run.epoch += 1
            run.lease_owner = lease_owner
            run.attempt += 1
            run.updated_at = now
            await self._runs.update(run)
        task.status = target
        task.version += 1
        task.updated_at = now
        await self._tasks.update(task)
        await self._append_event(task, "task.status", trace_id=trace_id, extra={"epoch": run.epoch})
        self._db.commit()
        return task

    async def mock_complete(
        self,
        *,
        owner_id: str,
        task_id: str,
        outcome: TaskStatus,
        error_code: str | None = None,
        trace_id: str = "",
    ) -> TaskRecord:
        if outcome not in (TaskStatus.SUCCEEDED, TaskStatus.FAILED):
            raise TaskError("VALIDATION_ERROR", "outcome 须为 SUCCEEDED 或 FAILED", status=422)
        trigger = "validated" if outcome is TaskStatus.SUCCEEDED else "unrecoverable"
        task = await self._tasks.get_for_owner(task_id, owner_id, lock=True)
        if task is None:
            raise TaskError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        target = internal_transition(task.status, trigger)
        if target is None:
            raise TaskError(
                "TASK_STATE_CONFLICT",
                "当前状态不能结束运行",
                status=409,
                details={"status": task.status.value},
            )
        now = self._clock.now()
        task.status = target
        task.version += 1
        task.updated_at = now
        await self._tasks.update(task)
        extra = {"outcome": target.value}
        if error_code:
            extra["error_code"] = error_code
        await self._append_event(task, "task.status", trace_id=trace_id, extra=extra)
        await self._append_event(task, TERMINAL_EVENT, trace_id=trace_id, extra=extra)
        self._db.commit()
        return task

    async def emit_step_event(
        self,
        *,
        owner_id: str,
        task_id: str,
        event_type: str,
        trace_id: str = "",
        extra: dict | None = None,
    ) -> TaskEventRecord:
        """step.started / step.finished：不改变状态与版本。"""
        if event_type not in ("step.started", "step.finished"):
            raise TaskError("VALIDATION_ERROR", "仅支持 step 事件", status=422)
        task = await self._tasks.get_for_owner(task_id, owner_id)
        if task is None:
            raise TaskError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        record = await self._append_event(task, event_type, trace_id=trace_id, extra=extra)
        self._db.commit()
        return record

    # -- 内部 --
    async def apply_internal(
        self,
        *,
        owner_id: str,
        task_id: str,
        trigger: str,
        trace_id: str = "",
        extra: dict | None = None,
    ) -> TaskRecord:
        """内部转换（Worker 与审批服务共用，W05 增加）。

        与 mock_acquire/mock_complete 不同：本方法不提交 —— ApprovalService 需要与
        审批/账本变更处于同一事务，由调用方负责 commit（ADR-0005）。
        目标为终态时同样追加 task.finished（与 apply_command/mock_complete 一致）。
        """
        task = await self._tasks.get_for_owner(task_id, owner_id, lock=True)
        if task is None:
            raise TaskError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        target = internal_transition(task.status, trigger)
        if target is None:
            raise TaskError(
                "TASK_STATE_CONFLICT",
                "当前状态不允许该转换",
                status=409,
                details={"status": task.status.value, "trigger": trigger},
            )
        now = self._clock.now()
        task.status = target
        task.version += 1
        task.updated_at = now
        await self._tasks.update(task)
        payload_extra = dict(extra or {})
        await self._append_event(task, "task.status", trace_id=trace_id, extra=payload_extra)
        if target in TERMINAL_STATUSES:
            terminal_extra = dict(payload_extra)
            terminal_extra.setdefault("outcome", target.value)
            await self._append_event(task, TERMINAL_EVENT, trace_id=trace_id, extra=terminal_extra)
        return task

    async def emit_event(
        self,
        *,
        owner_id: str,
        task_id: str,
        event_type: str,
        trace_id: str = "",
        extra: dict | None = None,
    ) -> TaskEventRecord:
        """发射冻结的非状态事件（approval.requested / input.requested / artifact.ready）。

        不改变状态与版本；不提交，由调用方在同一事务内 commit（W05，ADR-0005）。
        """
        if event_type not in EMITTABLE_EVENT_TYPES:
            raise TaskError("VALIDATION_ERROR", "不支持的事件类型", status=422)
        task = await self._tasks.get_for_owner(task_id, owner_id)
        if task is None:
            raise TaskError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        return await self._append_event(task, event_type, trace_id=trace_id, extra=extra)

    async def _append_event(
        self,
        task: TaskRecord,
        event_type: str,
        *,
        trace_id: str,
        extra: dict | None = None,
    ) -> TaskEventRecord:
        seq = await self._events.next_seq(task.id)
        payload: dict = {
            "seq": seq,
            "version": task.version,
            "status": task.status.value,
            "trace_id": trace_id,
        }
        if extra:
            payload.update(extra)
        record = await self._events.append(task.id, seq, event_type, payload, trace_id)
        task.last_seq = seq
        return record
