"""审批与操作账本端口（M05 / W05）。

端口为 Protocol；SQLAlchemy 适配器提供实现。记录对象约定与 W01/W02 相同：
需要就地更新状态的用可变 dataclass。领域层不依赖本模块。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from atlas.domain.policy import ApprovalState, DataLevel, OperationState, RiskLevel


@dataclass
class ApprovalRecord:
    id: str
    owner_id: str
    task_id: str
    op_key: str
    digest: str  # 动作摘要（绑定字段全集的 SHA-256）
    risk: RiskLevel
    data_level: DataLevel
    status: ApprovalState
    summary: dict  # 可读展示与绑定字段快照（工具/版本/目标/参数摘要等）
    expires_at: datetime
    created_at: datetime
    updated_at: datetime
    decided_at: datetime | None = None
    decided_by: str | None = None


@dataclass
class OperationRecord:
    id: str
    owner_id: str
    task_id: str
    op_key: str  # 操作键：任务+逻辑步骤+工具+意图版本；唯一约束保证同意图只插入一次
    approval_id: str
    tool: str
    tool_version: str
    logical_step: str
    intent_version: str
    request_digest: str
    state: OperationState
    idempotency_key: str  # 传递下游的幂等键（当前即 op_key）
    external_receipt: dict | None = None  # 可信回执（仅摘要与受控证据引用，Atlas-02 §M05）
    dispatched_at: datetime | None = None
    confirmed_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ApprovalRepository(Protocol):
    async def add(self, approval: ApprovalRecord) -> None: ...

    async def get(self, approval_id: str, *, lock: bool = False) -> ApprovalRecord | None: ...

    async def get_active(
        self, task_id: str, op_key: str, *, lock: bool = False
    ) -> ApprovalRecord | None:
        """取 (task_id, op_key) 的活跃审批（PENDING/APPROVED）；部分唯一索引保证至多一条。"""
        ...

    async def list_for_task(self, task_id: str) -> list[ApprovalRecord]: ...

    async def update(self, approval: ApprovalRecord) -> None: ...


class OperationRepository(Protocol):
    async def add(self, operation: OperationRecord) -> None: ...

    async def get_by_op_key(self, op_key: str, *, lock: bool = False) -> OperationRecord | None: ...

    async def list_for_task(self, task_id: str) -> list[OperationRecord]: ...

    async def update(self, operation: OperationRecord) -> None: ...
