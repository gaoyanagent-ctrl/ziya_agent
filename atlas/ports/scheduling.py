"""调度端口（M11 / W11）：计划/触发/通知/Outbox 仓储端口。

触发写入纪律（§M11）：锁行并在同一事务插入唯一触发记录、任务并更新 next_at；
source_id + fire_key 唯一（每个触发键只有一个任务）。通知重试独立于业务
（禁止重跑业务任务）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from atlas.domain.scheduling import Notification, OutboxRecord, Schedule, TriggerRecord


class ScheduleRepositoryPort(Protocol):
    async def add(self, schedule: Schedule) -> Schedule: ...

    async def get(self, schedule_id: str) -> Schedule | None: ...

    async def list_for_owner(self, owner_id: str) -> list[Schedule]: ...

    async def update(self, schedule: Schedule) -> Schedule: ...

    async def delete(self, schedule_id: str) -> bool: ...

    async def lock_due(self, now: datetime, limit: int = 20) -> list[Schedule]:
        """锁定到期且启用的计划行（FOR UPDATE SKIP LOCKED，同一事务内消费）。

        双调度器竞争纪律：SKIP LOCKED 保证同一行只被一个调度器处理。
        """
        ...


class TriggerRepositoryPort(Protocol):
    async def insert(self, record: TriggerRecord) -> bool:
        """插入触发记录；唯一约束冲突（重复触发键）→ False（不创建第二个任务）。"""
        ...

    async def set_task_id(self, trigger_id: str, task_id: str) -> bool:
        """任务创建后回填触发记录与任务的关联。"""
        ...

    async def list_for_source(self, source_id: str, limit: int = 50) -> list[TriggerRecord]: ...


class NotificationRepositoryPort(Protocol):
    async def insert(self, notification: Notification) -> bool:
        """插入站内消息；event_id 重复 → False（任务事件同步幂等）。"""
        ...

    async def get(self, notification_id: str) -> Notification | None: ...

    async def list_for_owner(
        self, owner_id: str, *, status: str | None = None, limit: int = 20
    ) -> list[Notification]: ...

    async def mark_read(self, notification_id: str, now: datetime) -> bool: ...

    async def mark_failed_for_retry(
        self, notification_id: str, now: datetime, retry_at: datetime, *, attempt: int
    ) -> bool:
        """渠道故障 → FAILED + 独立重试时刻（attempt 由服务层递增后传入）。"""
        ...

    async def due_for_retry(self, now: datetime, limit: int = 20) -> list[Notification]:
        """到期待投递/待重试的通知（PENDING 首次投递 + FAILED 独立重试；
        重试只重发消息，禁止重跑业务任务）。"""
        ...

    async def mark_sent(self, notification_id: str, now: datetime, *, attempt: int) -> bool: ...


class PushChannelPort(Protocol):
    """外部推送渠道（可选能力，§M11）：只承载通用提醒与需鉴权链接，不载业务内容。

    未配置渠道时服务层诚实标记不可达（通知保持 FAILED 并按退避重试），
    绝不以模拟渠道冒充真实推送。
    """

    async def send(self, notification: Notification) -> bool: ...


class OutboxRepositoryPort(Protocol):
    async def insert(self, record: OutboxRecord) -> bool:
        """插入 Outbox；event_id + channel 唯一冲突 → False。"""
        ...

    async def due(self, now: datetime, limit: int = 20) -> list[OutboxRecord]: ...

    async def update_status(
        self, outbox_id: str, status: str, *, attempt: int, next_at: datetime | None
    ) -> bool: ...
