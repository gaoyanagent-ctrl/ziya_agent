"""仓储实现：atlas.ports.auth / task / artifact / operations 端口的
SQLAlchemy 实现。

会话只存令牌摘要；审计只存动作摘要，不存口令、Cookie 或令牌明文。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import cast

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from atlas.adapters.models import (
    ApprovalRow,
    ArtifactRow,
    AuditRow,
    AuthAttemptRow,
    HeavySlotRow,
    IdempotencyKeyRow,
    OperationRow,
    ProjectRow,
    RunRow,
    SessionRow,
    TaskEventRow,
    TaskRow,
    UserRow,
)
from atlas.domain.auth import utcnow
from atlas.domain.policy import ApprovalState, DataLevel, OperationState, RiskLevel
from atlas.domain.task import DEFAULT_PROJECT_NAME, TaskStatus
from atlas.ports.artifact import ArtifactRecord
from atlas.ports.auth import SessionRecord, UserRecord
from atlas.ports.execution import HeavySlotRecord
from atlas.ports.operations import ApprovalRecord, OperationRecord
from atlas.ports.task import (
    IdempotencyRecord,
    ProjectRecord,
    RunRecord,
    TaskEventRecord,
    TaskRecord,
)


class SqlUserRepository:
    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: UserRow) -> UserRecord:
        return UserRecord(
            id=str(row.id),
            login=row.login,
            password_hash=row.password_hash,
            is_admin=row.is_admin,
            created_at=row.created_at,
        )

    async def get_by_login(self, login: str) -> UserRecord | None:
        row = self._db.scalar(select(UserRow).where(UserRow.login == login))
        return self._to_record(row) if row is not None else None

    async def get_by_id(self, user_id: str) -> UserRecord | None:
        row = self._db.get(UserRow, uuid.UUID(user_id))
        return self._to_record(row) if row is not None else None

    async def create(
        self, *, login: str, password_hash: str, is_admin: bool, now: datetime
    ) -> UserRecord:
        row = UserRow(login=login, password_hash=password_hash, is_admin=is_admin)
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._to_record(row)


class SqlSessionRepository:
    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: SessionRow) -> SessionRecord:
        return SessionRecord(
            id=str(row.id),
            user_id=str(row.user_id),
            device=row.device,
            token_hash=row.token_hash,
            csrf_hash=row.csrf_hash,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            last_auth_at=row.last_auth_at,
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
        )

    async def create(
        self,
        *,
        user_id: str,
        device: str,
        token_hash: str,
        csrf_hash: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> SessionRecord:
        row = SessionRow(
            user_id=uuid.UUID(user_id),
            device=device,
            token_hash=token_hash,
            csrf_hash=csrf_hash,
            created_at=created_at,
            last_seen_at=created_at,
            last_auth_at=created_at,
            expires_at=expires_at,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._to_record(row)

    async def get_by_token_digest(self, digest: str) -> SessionRecord | None:
        row = self._db.scalar(select(SessionRow).where(SessionRow.token_hash == digest))
        return self._to_record(row) if row is not None else None

    async def get_by_id(self, session_id: str) -> SessionRecord | None:
        row = self._db.get(SessionRow, uuid.UUID(session_id))
        return self._to_record(row) if row is not None else None

    async def list_for_user(self, user_id: str) -> list[SessionRecord]:
        rows = self._db.scalars(
            select(SessionRow)
            .where(SessionRow.user_id == uuid.UUID(user_id))
            .order_by(SessionRow.created_at.desc())
        ).all()
        return [self._to_record(row) for row in rows]

    async def revoke(self, session_id: str, now: datetime) -> bool:
        row = self._db.get(SessionRow, uuid.UUID(session_id))
        if row is None or row.revoked_at is not None:
            return False
        row.revoked_at = now
        self._db.commit()
        return True

    async def touch(self, session_id: str, now: datetime) -> None:
        row = self._db.get(SessionRow, uuid.UUID(session_id))
        if row is not None:
            row.last_seen_at = now
            self._db.commit()


class SqlLoginAttemptRepository:
    def __init__(self, db: Session):
        self._db = db

    async def record(self, *, login_key: str, source_ip: str, success: bool, now: datetime) -> None:
        self._db.add(
            AuthAttemptRow(
                login_key=login_key, source_ip=source_ip, success=success, created_at=now
            )
        )
        self._db.commit()

    async def consecutive_failures(
        self, *, login_key: str, source_ip: str, now: datetime, window_seconds: int
    ) -> int:
        """连续失败计数：最近一次成功之后的失败数（窗口内）。"""
        window_start = now - timedelta(seconds=window_seconds)
        rows = self._db.scalars(
            select(AuthAttemptRow)
            .where(
                AuthAttemptRow.login_key == login_key,
                AuthAttemptRow.source_ip == source_ip,
                AuthAttemptRow.created_at >= window_start,
            )
            .order_by(AuthAttemptRow.created_at.desc())
        ).all()
        count = 0
        for row in rows:  # 时间倒序：遇到第一次成功即停止
            if row.success:
                break
            count += 1
        return count


class SqlAuditSink:
    def __init__(self, db: Session):
        self._db = db

    async def record(
        self,
        *,
        actor_id: str | None,
        action: str,
        target: str,
        outcome: str,
        trace_id: str,
        now: datetime,
        payload: dict | None = None,
    ) -> None:
        self._db.add(
            AuditRow(
                actor_id=uuid.UUID(actor_id) if actor_id else None,
                action=action,
                target=target,
                outcome=outcome,
                trace_id=trace_id,
                # B01：审计可关联具体操作、结论与证据摘要（受控引用，正文不入审计）
                payload=payload if payload is not None else {},
                created_at=now,
            )
        )
        self._db.commit()


# ---------------------------------------------------------------------------
# W02：任务与事件仓储。
# 事务纪律：本层只 add/flush，不 commit；由 TaskService 统一提交/回滚，
# 保证「更新状态、递增版本、追加事件」在同一事务内（Atlas-02 §3.1）。
# ---------------------------------------------------------------------------


class SqlProjectRepository:
    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: ProjectRow) -> ProjectRecord:
        return ProjectRecord(
            id=str(row.id),
            owner_id=str(row.owner_id),
            name=row.name,
            privacy=row.privacy,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def get_for_owner(self, project_id: str, owner_id: str) -> ProjectRecord | None:
        row = self._db.scalar(
            select(ProjectRow).where(
                ProjectRow.id == uuid.UUID(project_id),
                ProjectRow.owner_id == uuid.UUID(owner_id),
            )
        )
        return self._to_record(row) if row is not None else None

    async def ensure_default(self, owner_id: str) -> ProjectRecord:
        row = self._db.scalar(
            select(ProjectRow)
            .where(
                ProjectRow.owner_id == uuid.UUID(owner_id),
                ProjectRow.name == DEFAULT_PROJECT_NAME,
            )
            .order_by(ProjectRow.created_at.asc())
            .limit(1)
        )
        if row is None:
            # 并发创建竞态：保存点插入，唯一约束 (owner_id, name) 冲突时
            # 回滚保存点并重读胜者创建的行（W10 唯一索引落地后必需）
            try:
                with self._db.begin_nested():
                    self._db.add(
                        ProjectRow(
                            id=uuid.uuid4(),
                            owner_id=uuid.UUID(owner_id),
                            name=DEFAULT_PROJECT_NAME,
                            privacy="private",
                        )
                    )
                    self._db.flush()
            except IntegrityError:
                pass
            row = self._db.scalar(
                select(ProjectRow)
                .where(
                    ProjectRow.owner_id == uuid.UUID(owner_id),
                    ProjectRow.name == DEFAULT_PROJECT_NAME,
                )
                .order_by(ProjectRow.created_at.asc())
                .limit(1)
            )
            if row is None:  # 不变量：冲突后重读必能找到（本事务插入或并发胜者）
                raise RuntimeError("default project missing after insert race")
        return self._to_record(row)

    async def add(self, project: ProjectRecord) -> None:
        row = ProjectRow(
            id=uuid.UUID(project.id),
            owner_id=uuid.UUID(project.owner_id),
            name=project.name,
            privacy=project.privacy,
        )
        # 保存点隔离 (owner_id, name) 唯一约束冲突，外层事务可继续处理 409
        with self._db.begin_nested():
            self._db.add(row)
            self._db.flush()

    async def list_for_owner(self, owner_id: str) -> list[ProjectRecord]:
        rows = self._db.scalars(
            select(ProjectRow)
            .where(ProjectRow.owner_id == uuid.UUID(owner_id))
            .order_by(ProjectRow.created_at.asc(), ProjectRow.id.asc())
        ).all()
        return [self._to_record(row) for row in rows]


class SqlTaskRepository:
    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: TaskRow) -> TaskRecord:
        return TaskRecord(
            id=str(row.id),
            owner_id=str(row.owner_id),
            project_id=str(row.project_id),
            kind=row.kind,
            goal=row.goal_ref,
            status=TaskStatus(row.status),
            version=row.version,
            privacy=row.privacy,
            priority=row.priority,
            available_at=row.available_at,
            parent_id=str(row.parent_id) if row.parent_id else None,
            created_at=row.created_at,
            updated_at=row.updated_at,
            pending_input=row.pending_input,
            material_refs=list(row.material_refs or []),
        )

    def _apply(self, row: TaskRow, task: TaskRecord) -> None:
        row.project_id = uuid.UUID(task.project_id)
        row.kind = task.kind
        row.goal_ref = task.goal
        row.status = task.status.value
        row.version = task.version
        row.privacy = task.privacy
        row.priority = task.priority
        row.available_at = task.available_at
        row.parent_id = uuid.UUID(task.parent_id) if task.parent_id else None
        row.pending_input = task.pending_input
        row.material_refs = list(task.material_refs)
        row.updated_at = task.updated_at

    async def add(self, task: TaskRecord) -> None:
        row = TaskRow(id=uuid.UUID(task.id), owner_id=uuid.UUID(task.owner_id))
        self._apply(row, task)
        row.created_at = task.created_at
        self._db.add(row)
        self._db.flush()

    async def get_for_owner(
        self, task_id: str, owner_id: str, *, lock: bool = False
    ) -> TaskRecord | None:
        stmt = select(TaskRow).where(
            TaskRow.id == uuid.UUID(task_id),
            TaskRow.owner_id == uuid.UUID(owner_id),
        )
        if lock:
            # 锁定任务行后按提交顺序处理（Atlas-02 §3.1）
            stmt = stmt.with_for_update()
        row = self._db.scalar(stmt)
        return self._to_record(row) if row is not None else None

    async def update(self, task: TaskRecord) -> None:
        row = self._db.get(TaskRow, uuid.UUID(task.id))
        if row is None:  # 不变量：服务层先取后改
            raise RuntimeError(f"task not found: {task.id}")
        self._apply(row, task)
        self._db.flush()

    async def list_for_owner(
        self,
        owner_id: str,
        *,
        project_id: str | None,
        status: TaskStatus | None,
        after: tuple[datetime, str] | None,
        limit: int,
    ) -> tuple[list[TaskRecord], tuple[datetime, str] | None]:
        stmt = select(TaskRow).where(TaskRow.owner_id == uuid.UUID(owner_id))
        if project_id:
            stmt = stmt.where(TaskRow.project_id == uuid.UUID(project_id))
        if status is not None:
            stmt = stmt.where(TaskRow.status == status.value)
        if after is not None:
            after_time, after_id = after
            stmt = stmt.where(
                or_(
                    TaskRow.created_at < after_time,
                    and_(TaskRow.created_at == after_time, TaskRow.id < uuid.UUID(after_id)),
                )
            )
        stmt = stmt.order_by(TaskRow.created_at.desc(), TaskRow.id.desc()).limit(limit + 1)
        rows = list(self._db.scalars(stmt))
        has_more = len(rows) > limit
        rows = rows[:limit]
        next_cursor: tuple[datetime, str] | None = None
        if has_more and rows:
            last = rows[-1]
            next_cursor = (last.created_at, str(last.id))
        return [self._to_record(r) for r in rows], next_cursor

    async def list_children(self, parent_id: str) -> list[TaskRecord]:
        """W19 会话用：直接子任务（创建时间升序）。"""
        stmt = (
            select(TaskRow)
            .where(TaskRow.parent_id == uuid.UUID(parent_id))
            .order_by(TaskRow.created_at.asc(), TaskRow.id.asc())
        )
        return [self._to_record(r) for r in self._db.scalars(stmt)]

    async def list_queued(self, limit: int) -> list[TaskRecord]:
        # 模拟 Worker / W03 调度入口；真实租约领取在 W03 用 FOR UPDATE SKIP LOCKED
        stmt = (
            select(TaskRow)
            .where(TaskRow.status == TaskStatus.QUEUED.value)
            .order_by(TaskRow.priority.desc(), TaskRow.available_at.asc(), TaskRow.id.asc())
            .limit(limit)
        )
        return [self._to_record(r) for r in self._db.scalars(stmt)]

    async def list_by_statuses(self, statuses: list[TaskStatus], limit: int) -> list[TaskRecord]:
        """W11 通知同步：按状态集合扫描（不限 owner），updated_at 新者优先。"""
        if not statuses:
            return []
        stmt = (
            select(TaskRow)
            .where(TaskRow.status.in_([s.value for s in statuses]))
            .order_by(TaskRow.updated_at.desc(), TaskRow.id.asc())
            .limit(limit)
        )
        return [self._to_record(r) for r in self._db.scalars(stmt)]

    async def lock_by_id(self, task_id: str) -> TaskRecord | None:
        """调度器内部用（W03 回收器）：不限 owner 锁定任务行。"""
        stmt = select(TaskRow).where(TaskRow.id == uuid.UUID(task_id)).with_for_update()
        row = self._db.scalar(stmt)
        return self._to_record(row) if row is not None else None

    async def claim_candidate(self, now: datetime) -> TaskRecord | None:
        """W03 租约领取候选（Atlas-02 §3.2 第 1 条）：QUEUED/RETRY_WAIT 且到期，
        按 priority 降序、available_at 与 id 升序，FOR UPDATE SKIP LOCKED。
        锁随领取事务提交释放；外部调用不得持有本事务。"""
        stmt = (
            select(TaskRow)
            .where(
                TaskRow.status.in_([TaskStatus.QUEUED.value, TaskStatus.RETRY_WAIT.value]),
                TaskRow.available_at <= now,
            )
            .order_by(TaskRow.priority.desc(), TaskRow.available_at.asc(), TaskRow.id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        row = self._db.scalar(stmt)
        return self._to_record(row) if row is not None else None

    async def count_for_project(self, project_id: str) -> int:
        return (
            self._db.scalar(
                select(func.count())
                .select_from(TaskRow)
                .where(TaskRow.project_id == uuid.UUID(project_id))
            )
            or 0
        )


class SqlTaskEventRepository:
    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: TaskEventRow) -> TaskEventRecord:
        return TaskEventRecord(
            task_id=str(row.task_id),
            seq=row.seq,
            type=row.event_type,
            payload=row.payload,
            trace_id=row.trace_id,
            created_at=row.created_at,
        )

    async def next_seq(self, task_id: str) -> int:
        value = self._db.scalar(
            select(func.coalesce(func.max(TaskEventRow.seq), 0)).where(
                TaskEventRow.task_id == uuid.UUID(task_id)
            )
        )
        return int(value or 0) + 1

    async def append(
        self, task_id: str, seq: int, event_type: str, payload: dict, trace_id: str
    ) -> TaskEventRecord:
        row = TaskEventRow(
            id=uuid.uuid4(),
            task_id=uuid.UUID(task_id),
            seq=seq,
            event_type=event_type,
            payload=payload,
            trace_id=trace_id,
            created_at=utcnow(),
        )
        self._db.add(row)
        self._db.flush()
        return self._to_record(row)

    async def list_after(
        self, task_id: str, after_seq: int, limit: int = 500
    ) -> list[TaskEventRecord]:
        stmt = (
            select(TaskEventRow)
            .where(
                TaskEventRow.task_id == uuid.UUID(task_id),
                TaskEventRow.seq > after_seq,
            )
            .order_by(TaskEventRow.seq.asc())
            .limit(limit)
        )
        return [self._to_record(r) for r in self._db.scalars(stmt)]

    async def latest_seq(self, task_id: str) -> int:
        value = self._db.scalar(
            select(func.coalesce(func.max(TaskEventRow.seq), 0)).where(
                TaskEventRow.task_id == uuid.UUID(task_id)
            )
        )
        return int(value or 0)


class SqlIdempotencyRepository:
    def __init__(self, db: Session):
        self._db = db

    async def get(self, owner_id: str, route: str, key: str) -> IdempotencyRecord | None:
        row = self._db.scalar(
            select(IdempotencyKeyRow).where(
                IdempotencyKeyRow.owner_id == uuid.UUID(owner_id),
                IdempotencyKeyRow.route == route,
                IdempotencyKeyRow.key == key,
            )
        )
        if row is None:
            return None
        return IdempotencyRecord(
            owner_id=str(row.owner_id),
            route=row.route,
            key=row.key,
            request_hash=row.request_hash,
            status_code=row.status_code,
            response=row.response,
            expires_at=row.expires_at,
        )

    async def insert(self, record: IdempotencyRecord) -> bool:
        row = IdempotencyKeyRow(
            id=uuid.uuid4(),
            owner_id=uuid.UUID(record.owner_id),
            route=record.route,
            key=record.key,
            request_hash=record.request_hash,
            status_code=record.status_code,
            response=record.response,
            expires_at=record.expires_at,
        )
        try:
            # 保存点隔离唯一约束冲突，不污染外层事务
            with self._db.begin_nested():
                self._db.add(row)
                self._db.flush()
            return True
        except IntegrityError:
            return False


class SqlRunRepository:
    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: RunRow) -> RunRecord:
        return RunRecord(
            id=str(row.id),
            task_id=str(row.task_id),
            graph_version=row.graph_version,
            epoch=row.epoch,
            lease_owner=row.lease_owner,
            lease_until=row.lease_until,
            attempt=row.attempt,
            remaining_steps=row.remaining_steps,
            created_at=row.created_at,
            updated_at=row.updated_at,
            checkpoint_ref=row.checkpoint_ref,
            active=row.active,
        )

    async def add(self, run: RunRecord) -> None:
        row = RunRow(
            id=uuid.UUID(run.id),
            task_id=uuid.UUID(run.task_id),
            graph_version=run.graph_version,
            epoch=run.epoch,
            lease_owner=run.lease_owner,
            lease_until=run.lease_until,
            attempt=run.attempt,
            remaining_steps=run.remaining_steps,
            checkpoint_ref=run.checkpoint_ref,
            active=run.active,
        )
        row.created_at = run.created_at
        self._db.add(row)
        self._db.flush()

    async def get_active(self, task_id: str) -> RunRecord | None:
        # W02 约定每任务至多一个运行；「活动运行部分唯一」随 W03 租约落地
        row = self._db.scalar(
            select(RunRow)
            .where(RunRow.task_id == uuid.UUID(task_id))
            .order_by(RunRow.epoch.desc())
            .limit(1)
        )
        return self._to_record(row) if row is not None else None

    async def update(self, run: RunRecord) -> None:
        row = self._db.get(RunRow, uuid.UUID(run.id))
        if row is None:  # 不变量：服务层先取后改
            raise RuntimeError(f"run not found: {run.id}")
        row.graph_version = run.graph_version
        row.epoch = run.epoch
        row.lease_owner = run.lease_owner
        row.lease_until = run.lease_until
        row.checkpoint_ref = run.checkpoint_ref
        row.attempt = run.attempt
        row.remaining_steps = run.remaining_steps
        row.active = run.active
        row.updated_at = run.updated_at
        self._db.flush()

    async def get_by_id(self, run_id: str) -> RunRecord | None:
        row = self._db.get(RunRow, uuid.UUID(run_id))
        return self._to_record(row) if row is not None else None

    async def heartbeat(
        self, run_id: str, epoch: int, worker_id: str, *, now: datetime, lease_until: datetime
    ) -> bool:
        """条件续租：匹配 run_id、epoch、当前租约持有者且租约未过期（fencing）。"""
        result = self._db.execute(
            update(RunRow)
            .where(
                RunRow.id == uuid.UUID(run_id),
                RunRow.epoch == epoch,
                RunRow.lease_owner == worker_id,
                RunRow.active.is_(True),
                RunRow.lease_until.is_not(None),
                RunRow.lease_until > now,
            )
            .values(lease_until=lease_until, updated_at=now)
        )
        return cast(CursorResult, result).rowcount == 1

    async def fenced_touch(
        self,
        run_id: str,
        epoch: int,
        worker_id: str,
        *,
        now: datetime,
        lease_until: datetime | None = None,
        checkpoint_ref: str | None = None,
        remaining_steps: int | None = None,
        active: bool | None = None,
    ) -> bool:
        """栅栏式进度提交（Atlas-02 §3.2 第 1 条）：匹配 run_id、epoch 与当前租约。"""
        values: dict = {"updated_at": now}
        if lease_until is not None:
            values["lease_until"] = lease_until
        if checkpoint_ref is not None:
            values["checkpoint_ref"] = checkpoint_ref
        if remaining_steps is not None:
            values["remaining_steps"] = remaining_steps
        if active is not None:
            values["active"] = active
        result = self._db.execute(
            update(RunRow)
            .where(
                RunRow.id == uuid.UUID(run_id),
                RunRow.epoch == epoch,
                RunRow.lease_owner == worker_id,
                RunRow.active.is_(True),
                RunRow.lease_until.is_not(None),
                RunRow.lease_until > now,
            )
            .values(**values)
        )
        return cast(CursorResult, result).rowcount == 1

    async def find_expired(self, now: datetime, limit: int = 50) -> list[RunRecord]:
        stmt = (
            select(RunRow)
            .where(
                RunRow.active.is_(True),
                RunRow.lease_until.is_not(None),
                RunRow.lease_until < now,
            )
            .order_by(RunRow.lease_until.asc())
            .limit(limit)
        )
        return [self._to_record(r) for r in self._db.scalars(stmt)]


class SqlArtifactRepository:
    """成果仓储（W10）。flush-only：事务提交由应用服务负责（与 W02 纪律一致）。"""

    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: ArtifactRow) -> ArtifactRecord:
        return ArtifactRecord(
            id=str(row.id),
            owner_id=str(row.owner_id),
            project_id=str(row.project_id),
            task_id=row.task_id or "",
            filename=row.filename,
            object_key=row.object_key,
            mime=row.mime,
            sha256=row.sha256,
            size=row.size,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def add(self, record: ArtifactRecord) -> None:
        row = ArtifactRow(
            id=uuid.UUID(record.id),
            owner_id=uuid.UUID(record.owner_id),
            project_id=uuid.UUID(record.project_id),
            task_id=record.task_id or None,
            filename=record.filename,
            object_key=record.object_key,
            mime=record.mime,
            sha256=record.sha256,
            size=record.size,
        )
        self._db.add(row)
        self._db.flush()

    async def get_for_owner(self, artifact_id: str, owner_id: str) -> ArtifactRecord | None:
        row = self._db.scalar(
            select(ArtifactRow).where(
                ArtifactRow.id == uuid.UUID(artifact_id),
                ArtifactRow.owner_id == uuid.UUID(owner_id),
            )
        )
        return self._to_record(row) if row is not None else None

    async def list_for_project(self, project_id: str) -> list[ArtifactRecord]:
        rows = self._db.scalars(
            select(ArtifactRow)
            .where(ArtifactRow.project_id == uuid.UUID(project_id))
            .order_by(ArtifactRow.created_at.asc(), ArtifactRow.id.asc())
        ).all()
        return [self._to_record(row) for row in rows]

    async def all_object_keys(self) -> set[str]:
        rows = self._db.scalars(select(ArtifactRow.object_key)).all()
        return set(rows)

    async def count_for_project(self, project_id: str) -> int:
        return (
            self._db.scalar(
                select(func.count())
                .select_from(ArtifactRow)
                .where(ArtifactRow.project_id == uuid.UUID(project_id))
            )
            or 0
        )


class SqlApprovalRepository:
    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: ApprovalRow) -> ApprovalRecord:
        return ApprovalRecord(
            id=str(row.id),
            owner_id=str(row.owner_id),
            task_id=str(row.task_id),
            op_key=row.op_key,
            digest=row.digest,
            risk=RiskLevel(row.risk),
            data_level=DataLevel(row.data_level),
            status=ApprovalState(row.status),
            summary=row.summary or {},
            expires_at=row.expires_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
            decided_at=row.decided_at,
            decided_by=str(row.decided_by) if row.decided_by else None,
        )

    def _apply(self, row: ApprovalRow, approval: ApprovalRecord) -> None:
        row.op_key = approval.op_key
        row.digest = approval.digest
        row.risk = approval.risk.value
        row.data_level = approval.data_level.value
        row.status = approval.status.value
        row.summary = approval.summary
        row.expires_at = approval.expires_at
        row.decided_at = approval.decided_at
        row.decided_by = uuid.UUID(approval.decided_by) if approval.decided_by else None
        row.updated_at = approval.updated_at

    async def add(self, approval: ApprovalRecord) -> None:
        row = ApprovalRow(
            id=uuid.UUID(approval.id),
            owner_id=uuid.UUID(approval.owner_id),
            task_id=uuid.UUID(approval.task_id),
        )
        self._apply(row, approval)
        row.created_at = approval.created_at
        self._db.add(row)
        self._db.flush()

    async def get(self, approval_id: str, *, lock: bool = False) -> ApprovalRecord | None:
        stmt = select(ApprovalRow).where(ApprovalRow.id == uuid.UUID(approval_id))
        if lock:
            stmt = stmt.with_for_update()
        row = self._db.scalar(stmt)
        return self._to_record(row) if row is not None else None

    async def get_active(
        self, task_id: str, op_key: str, *, lock: bool = False
    ) -> ApprovalRecord | None:
        stmt = select(ApprovalRow).where(
            ApprovalRow.task_id == uuid.UUID(task_id),
            ApprovalRow.op_key == op_key,
            ApprovalRow.status.in_([ApprovalState.PENDING.value, ApprovalState.APPROVED.value]),
        )
        if lock:
            stmt = stmt.with_for_update()
        row = self._db.scalar(stmt)
        return self._to_record(row) if row is not None else None

    async def list_for_task(self, task_id: str) -> list[ApprovalRecord]:
        rows = self._db.scalars(
            select(ApprovalRow)
            .where(ApprovalRow.task_id == uuid.UUID(task_id))
            .order_by(ApprovalRow.created_at, ApprovalRow.id)
        ).all()
        return [self._to_record(row) for row in rows]

    async def update(self, approval: ApprovalRecord) -> None:
        row = self._db.get(ApprovalRow, uuid.UUID(approval.id))
        if row is None:  # 不变量：服务层先取后改
            raise RuntimeError(f"approval not found: {approval.id}")
        self._apply(row, approval)
        self._db.flush()


class SqlOperationRepository:
    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: OperationRow) -> OperationRecord:
        return OperationRecord(
            id=str(row.id),
            owner_id=str(row.owner_id),
            task_id=str(row.task_id),
            op_key=row.op_key,
            approval_id=str(row.approval_id),
            tool=row.tool,
            tool_version=row.tool_version,
            logical_step=row.logical_step,
            intent_version=row.intent_version,
            request_digest=row.request_digest,
            state=OperationState(row.state),
            idempotency_key=row.idempotency_key,
            external_receipt=row.external_receipt,
            dispatched_at=row.dispatched_at,
            confirmed_at=row.confirmed_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def _apply(self, row: OperationRow, operation: OperationRecord) -> None:
        row.state = operation.state.value
        row.external_receipt = operation.external_receipt
        row.dispatched_at = operation.dispatched_at
        row.confirmed_at = operation.confirmed_at
        if operation.updated_at is not None:
            row.updated_at = operation.updated_at

    async def add(self, operation: OperationRecord) -> None:
        """插入账本记录；op_key 唯一约束冲突由调用方在保存点内捕获（IntegrityError）。"""
        row = OperationRow(
            id=uuid.UUID(operation.id),
            owner_id=uuid.UUID(operation.owner_id),
            task_id=uuid.UUID(operation.task_id),
            approval_id=uuid.UUID(operation.approval_id),
            op_key=operation.op_key,
            tool=operation.tool,
            tool_version=operation.tool_version,
            logical_step=operation.logical_step,
            intent_version=operation.intent_version,
            state=operation.state.value,
            idempotency_key=operation.idempotency_key,
            request_digest=operation.request_digest,
        )
        self._apply(row, operation)
        row.created_at = operation.created_at or row.created_at
        self._db.add(row)
        self._db.flush()

    async def get_by_op_key(self, op_key: str, *, lock: bool = False) -> OperationRecord | None:
        stmt = select(OperationRow).where(OperationRow.op_key == op_key)
        if lock:
            stmt = stmt.with_for_update()
        row = self._db.scalar(stmt)
        return self._to_record(row) if row is not None else None

    async def list_for_task(self, task_id: str) -> list[OperationRecord]:
        rows = self._db.scalars(
            select(OperationRow)
            .where(OperationRow.task_id == uuid.UUID(task_id))
            .order_by(OperationRow.created_at, OperationRow.id)
        ).all()
        return [self._to_record(row) for row in rows]

    async def update(self, operation: OperationRecord) -> None:
        row = self._db.get(OperationRow, uuid.UUID(operation.id))
        if row is None:  # 不变量：服务层先取后改
            raise RuntimeError(f"operation not found: {operation.id}")
        self._apply(row, operation)
        self._db.flush()


class SqlHeavySlotRepository:
    """跨进程重任务槽位仓储（W03）。flush-only：事务提交由应用服务负责。"""

    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: HeavySlotRow) -> HeavySlotRecord:
        return HeavySlotRecord(
            slot_name=row.slot_name,
            holder_run_id=str(row.holder_run_id) if row.holder_run_id else "",
            holder_task_id=str(row.holder_task_id) if row.holder_task_id else "",
            holder_worker=row.holder_worker,
            lease_until=row.lease_until,
            epoch=row.epoch,
        )

    async def ensure(self, slot_name: str) -> None:
        # 槽位行可能被清理（测试截断等）；申请时自动补种
        stmt = (
            pg_insert(HeavySlotRow)
            .values(slot_name=slot_name, epoch=0, holder_worker="")
            .on_conflict_do_nothing(index_elements=["slot_name"])
        )
        self._db.execute(stmt)

    async def get_for_update(self, slot_name: str) -> HeavySlotRecord | None:
        row = self._db.scalar(
            select(HeavySlotRow).where(HeavySlotRow.slot_name == slot_name).with_for_update()
        )
        return self._to_record(row) if row is not None else None

    async def save(self, slot: HeavySlotRecord) -> None:
        row = self._db.get(HeavySlotRow, slot.slot_name)
        if row is None:  # 不变量：服务层先 ensure
            raise RuntimeError(f"slot not found: {slot.slot_name}")
        row.holder_run_id = uuid.UUID(slot.holder_run_id) if slot.holder_run_id else None
        row.holder_task_id = uuid.UUID(slot.holder_task_id) if slot.holder_task_id else None
        row.holder_worker = slot.holder_worker
        row.lease_until = slot.lease_until
        row.epoch = slot.epoch
        self._db.flush()

    async def release_run(self, slot_name: str, run_id: str) -> bool:
        result = self._db.execute(
            update(HeavySlotRow)
            .where(
                HeavySlotRow.slot_name == slot_name,
                HeavySlotRow.holder_run_id == uuid.UUID(run_id),
            )
            .values(holder_run_id=None, holder_task_id=None, holder_worker="", lease_until=None)
        )
        return cast(CursorResult, result).rowcount == 1

    async def find_expired(self, now: datetime, limit: int = 50) -> list[HeavySlotRecord]:
        stmt = (
            select(HeavySlotRow)
            .where(
                HeavySlotRow.holder_run_id.is_not(None),
                HeavySlotRow.lease_until.is_not(None),
                HeavySlotRow.lease_until < now,
            )
            .order_by(HeavySlotRow.lease_until.asc())
            .limit(limit)
        )
        return [self._to_record(r) for r in self._db.scalars(stmt)]
