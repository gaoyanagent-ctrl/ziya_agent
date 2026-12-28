"""持久化执行端口（M03 / W03）：租约领取、心跳、栅栏提交与重任务槽位。

设计依据 Atlas-02 §3.1/§3.2；决策见 ADR-0006。
端口为 Protocol；SQLAlchemy 适配器提供实现。领域层不依赖本模块。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from atlas.ports.task import RunRecord, TaskRecord


@dataclass(frozen=True)
class LeaseClaim:
    """一次租约领取结果：任务、运行世代与租约到期时间。"""

    task: TaskRecord
    run: RunRecord
    worker_id: str
    lease_until: datetime
    lease_seconds: int = 60


@dataclass
class HeavySlotRecord:
    slot_name: str
    holder_run_id: str
    holder_task_id: str
    holder_worker: str
    lease_until: datetime | None
    epoch: int


class HeavySlotRepository(Protocol):
    async def ensure(self, slot_name: str) -> None: ...

    async def get_for_update(self, slot_name: str) -> HeavySlotRecord | None: ...

    async def save(self, slot: HeavySlotRecord) -> None: ...

    async def release_run(self, slot_name: str, run_id: str) -> bool: ...

    async def find_expired(self, now: datetime, limit: int = 50) -> list[HeavySlotRecord]: ...
