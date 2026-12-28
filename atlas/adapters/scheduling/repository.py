"""调度与通知仓储（W11）：app.schedules / app.triggers / app.notifications / app.outbox。

纪律（§M11）：
- lock_due 使用 FOR UPDATE SKIP LOCKED 且**不提交**：行锁保持到调用方事务结束，
  双调度器竞争时同一行只被一个调度器处理；
- 唯一约束冲突（触发键 / event_id）→ 返回 False，由服务层决定不创建第二个任务；
- 写入方法 flush 后 commit（issue #21 教训：未提交 flush 会形成 idle-in-transaction
  锁并阻塞 TRUNCATE 清场）。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from atlas.adapters.models import NotificationRow, OutboxRow, ScheduleRow, TriggerRow
from atlas.domain.auth import utcnow
from atlas.domain.scheduling import (
    Notification,
    NotificationKind,
    NotificationStatus,
    OutboxRecord,
    OutboxStatus,
    Schedule,
    SourceType,
    TriggerOutcome,
    TriggerRecord,
)


def _to_uuid(value: str) -> uuid.UUID:
    return uuid.UUID(value)


class SqlScheduleRepository:
    def __init__(self, db: Session):
        self._db = db

    @staticmethod
    def _to_record(row: ScheduleRow) -> Schedule:
        return Schedule(
            schedule_id=str(row.id),
            owner_id=str(row.owner_id),
            project_id=str(row.project_id),
            name=row.name,
            cron_expr=row.cron_expr,
            timezone=row.timezone,
            next_at=row.next_at,
            workflow_template=dict(row.workflow_template or {}),
            enabled=row.enabled,
            catchup_policy=row.catchup_policy,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def add(self, schedule: Schedule) -> Schedule:
        # 仅 flush（与 SqlProjectRepository.add 同构）：提交时机由服务层掌握，
        # 幂等记录插入成功后才整体提交，避免并发同键创建泄漏计划行。
        row = ScheduleRow(
            id=_to_uuid(schedule.schedule_id),
            owner_id=_to_uuid(schedule.owner_id),
            project_id=_to_uuid(schedule.project_id),
            name=schedule.name,
            cron_expr=schedule.cron_expr,
            timezone=schedule.timezone,
            next_at=schedule.next_at,
            workflow_template=schedule.workflow_template,
            enabled=schedule.enabled,
            catchup_policy=schedule.catchup_policy,
        )
        self._db.add(row)
        self._db.flush()
        return self._to_record(row)

    async def get(self, schedule_id: str) -> Schedule | None:
        row = self._db.get(ScheduleRow, _to_uuid(schedule_id))
        return self._to_record(row) if row else None

    async def list_for_owner(self, owner_id: str) -> list[Schedule]:
        stmt = (
            select(ScheduleRow)
            .where(ScheduleRow.owner_id == _to_uuid(owner_id))
            .order_by(ScheduleRow.next_at.asc(), ScheduleRow.id.asc())
        )
        return [self._to_record(row) for row in self._db.scalars(stmt).all()]

    async def update(self, schedule: Schedule) -> Schedule:
        row = self._db.get(ScheduleRow, _to_uuid(schedule.schedule_id))
        if row is None:
            raise KeyError(schedule.schedule_id)
        row.name = schedule.name
        row.cron_expr = schedule.cron_expr
        row.timezone = schedule.timezone
        row.next_at = schedule.next_at
        row.workflow_template = schedule.workflow_template
        row.enabled = schedule.enabled
        row.catchup_policy = schedule.catchup_policy
        row.updated_at = schedule.updated_at if schedule.updated_at is not None else utcnow()
        self._db.flush()
        self._db.commit()
        return self._to_record(row)

    async def delete(self, schedule_id: str) -> bool:
        row = self._db.get(ScheduleRow, _to_uuid(schedule_id))
        if row is None:
            return False
        self._db.delete(row)
        self._db.flush()
        self._db.commit()
        return True

    async def lock_due(self, now: datetime, limit: int = 20) -> list[Schedule]:
        """锁定到期且启用的计划行；不提交——行锁保持到调用方事务结束。"""
        stmt = (
            select(ScheduleRow)
            .where(ScheduleRow.enabled.is_(True), ScheduleRow.next_at <= now)
            .order_by(ScheduleRow.next_at.asc(), ScheduleRow.id.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return [self._to_record(row) for row in self._db.scalars(stmt).all()]


class SqlTriggerRepository:
    def __init__(self, db: Session):
        self._db = db

    @staticmethod
    def _to_record(row: TriggerRow) -> TriggerRecord:
        return TriggerRecord(
            trigger_id=str(row.id),
            source_id=row.source_id,
            source_type=SourceType(row.source_type),
            fire_key=row.fire_key,
            task_id=str(row.task_id) if row.task_id else None,
            outcome=TriggerOutcome(row.outcome),
            fired_at=row.fired_at,
        )

    async def insert(self, record: TriggerRecord) -> bool:
        row = TriggerRow(
            id=_to_uuid(record.trigger_id),
            source_id=record.source_id,
            source_type=str(record.source_type),
            fire_key=record.fire_key,
            task_id=_to_uuid(record.task_id) if record.task_id else None,
            outcome=str(record.outcome),
            fired_at=record.fired_at,
        )
        self._db.add(row)
        try:
            self._db.flush()
        except IntegrityError:
            # source_id + fire_key 唯一约束冲突：重复触发键，不创建第二个任务
            self._db.rollback()
            return False
        return True

    async def set_task_id(self, trigger_id: str, task_id: str) -> bool:
        row = self._db.get(TriggerRow, _to_uuid(trigger_id))
        if row is None:
            return False
        row.task_id = _to_uuid(task_id)
        self._db.flush()
        self._db.commit()
        return True

    async def list_for_source(self, source_id: str, limit: int = 50) -> list[TriggerRecord]:
        stmt = (
            select(TriggerRow)
            .where(TriggerRow.source_id == source_id)
            .order_by(TriggerRow.fired_at.desc(), TriggerRow.id.asc())
            .limit(limit)
        )
        return [self._to_record(row) for row in self._db.scalars(stmt).all()]


class SqlNotificationRepository:
    def __init__(self, db: Session):
        self._db = db

    @staticmethod
    def _to_record(row: NotificationRow) -> Notification:
        return Notification(
            notification_id=str(row.id),
            owner_id=str(row.owner_id),
            event_id=row.event_id,
            kind=NotificationKind(row.kind),
            title=row.title,
            body=row.body,
            channel=row.channel,
            status=NotificationStatus(row.status),
            attempt=row.attempt,
            next_at=row.next_at,
            read_at=row.read_at,
            created_at=row.created_at,
        )

    async def insert(self, notification: Notification) -> bool:
        row = NotificationRow(
            id=_to_uuid(notification.notification_id),
            owner_id=_to_uuid(notification.owner_id),
            event_id=notification.event_id,
            kind=str(notification.kind),
            title=notification.title,
            body=notification.body,
            channel=notification.channel,
            status=str(notification.status),
            attempt=notification.attempt,
            next_at=notification.next_at,
        )
        self._db.add(row)
        try:
            self._db.flush()
        except IntegrityError:
            # event_id 唯一约束冲突：任务事件同步幂等，重复事件不产生第二条消息
            self._db.rollback()
            return False
        self._db.commit()
        return True

    async def get(self, notification_id: str) -> Notification | None:
        row = self._db.get(NotificationRow, _to_uuid(notification_id))
        return self._to_record(row) if row else None

    async def list_for_owner(
        self, owner_id: str, *, status: str | None = None, limit: int = 20
    ) -> list[Notification]:
        stmt = (
            select(NotificationRow)
            .where(NotificationRow.owner_id == _to_uuid(owner_id))
            .order_by(NotificationRow.created_at.desc(), NotificationRow.id.desc())
            .limit(limit)
        )
        if status:
            stmt = stmt.where(NotificationRow.status == status)
        return [self._to_record(row) for row in self._db.scalars(stmt).all()]

    async def mark_read(self, notification_id: str, now: datetime) -> bool:
        row = self._db.get(NotificationRow, _to_uuid(notification_id))
        if row is None or row.status == str(NotificationStatus.READ):
            return False
        row.status = str(NotificationStatus.READ)
        row.read_at = now
        self._db.flush()
        self._db.commit()
        return True

    async def mark_failed_for_retry(
        self, notification_id: str, now: datetime, retry_at: datetime, *, attempt: int
    ) -> bool:
        row = self._db.get(NotificationRow, _to_uuid(notification_id))
        if row is None:
            return False
        row.status = str(NotificationStatus.FAILED)
        row.attempt = attempt
        row.next_at = retry_at
        self._db.flush()
        self._db.commit()
        return True

    async def due_for_retry(self, now: datetime, limit: int = 20) -> list[Notification]:
        """PENDING（首次投递）与 FAILED（独立重试）且到期的通知。"""
        stmt = (
            select(NotificationRow)
            .where(
                NotificationRow.status.in_(
                    [str(NotificationStatus.PENDING), str(NotificationStatus.FAILED)]
                ),
                NotificationRow.next_at.is_not(None),
                NotificationRow.next_at <= now,
            )
            .order_by(NotificationRow.next_at.asc(), NotificationRow.id.asc())
            .limit(limit)
        )
        return [self._to_record(row) for row in self._db.scalars(stmt).all()]

    async def mark_sent(self, notification_id: str, now: datetime, *, attempt: int) -> bool:
        row = self._db.get(NotificationRow, _to_uuid(notification_id))
        if row is None:
            return False
        row.status = str(NotificationStatus.SENT)
        row.attempt = attempt
        row.next_at = None
        self._db.flush()
        self._db.commit()
        return True


class SqlOutboxRepository:
    def __init__(self, db: Session):
        self._db = db

    @staticmethod
    def _to_record(row: OutboxRow) -> OutboxRecord:
        return OutboxRecord(
            outbox_id=str(row.id),
            event_id=row.event_id,
            channel=row.channel,
            payload=dict(row.payload or {}),
            status=OutboxStatus(row.status),
            attempt=row.attempt,
            next_at=row.next_at,
            created_at=row.created_at,
        )

    async def insert(self, record: OutboxRecord) -> bool:
        row = OutboxRow(
            id=_to_uuid(record.outbox_id),
            event_id=record.event_id,
            channel=record.channel,
            payload=record.payload,
            status=str(record.status),
            attempt=record.attempt,
            next_at=record.next_at,
        )
        self._db.add(row)
        try:
            self._db.flush()
        except IntegrityError:
            # event_id + channel 唯一约束冲突：同一事件同一渠道只投递一次
            self._db.rollback()
            return False
        self._db.commit()
        return True

    async def due(self, now: datetime, limit: int = 20) -> list[OutboxRecord]:
        stmt = (
            select(OutboxRow)
            .where(
                OutboxRow.status.in_([str(OutboxStatus.PENDING), str(OutboxStatus.FAILED)]),
                (OutboxRow.next_at.is_(None)) | (OutboxRow.next_at <= now),
            )
            .order_by(OutboxRow.next_at.asc().nullsfirst(), OutboxRow.id.asc())
            .limit(limit)
        )
        return [self._to_record(row) for row in self._db.scalars(stmt).all()]

    async def update_status(
        self, outbox_id: str, status: str, *, attempt: int, next_at: datetime | None
    ) -> bool:
        row = self._db.get(OutboxRow, _to_uuid(outbox_id))
        if row is None:
            return False
        row.status = status
        row.attempt = attempt
        row.next_at = next_at
        self._db.flush()
        self._db.commit()
        return True
