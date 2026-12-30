"""任务与事件端口（M02 / W02）。

端口为 Protocol；SQLAlchemy 适配器提供实现。领域层不依赖本模块。
记录对象与 W01 相同约定：需要就地更新状态的用可变 dataclass。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from atlas.domain.task import TaskStatus


@dataclass(frozen=True)
class ProjectRecord:
    id: str
    owner_id: str
    name: str
    privacy: str
    created_at: datetime
    updated_at: datetime


@dataclass
class TaskRecord:
    id: str
    owner_id: str
    project_id: str
    kind: str
    goal: str  # 目标文本（1–16000 字符）；存于 goal_ref 列（ADR-0002）
    status: TaskStatus
    version: int
    privacy: str
    priority: int
    available_at: datetime
    parent_id: str | None
    created_at: datetime
    updated_at: datetime
    last_seq: int = 0  # 由服务层从事件表取数填充，不持久化
    # A02：reply 命令提交的输入内容（WAITING_INPUT 等待期间暂存，Worker 恢复时消费一次后清空）
    pending_input: str | None = None
    # B02（W20 第二轮）：材料引用（learn 任务 "lesson:{id}" 或裸 lesson id；Worker 解析 lesson_id）
    material_refs: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TaskEventRecord:
    task_id: str
    seq: int
    type: str
    payload: dict
    trace_id: str
    created_at: datetime


@dataclass(frozen=True)
class IdempotencyRecord:
    owner_id: str
    route: str
    key: str
    request_hash: str
    status_code: int  # 原响应状态码
    response: dict  # 原响应快照；相同键与内容重放原结果（Atlas-02 §6）
    expires_at: datetime


@dataclass
class RunRecord:
    id: str
    task_id: str
    graph_version: str
    epoch: int
    lease_owner: str
    lease_until: datetime | None
    attempt: int
    remaining_steps: int | None
    created_at: datetime
    updated_at: datetime
    checkpoint_ref: str = ""  # 检查点引用由 W03 写入；W02 恒为空
    active: bool = True  # 活动运行标记；部分唯一索引 uq_runs_active_task（W03）


class ProjectRepository(Protocol):
    async def get_for_owner(self, project_id: str, owner_id: str) -> ProjectRecord | None: ...

    async def ensure_default(self, owner_id: str) -> ProjectRecord: ...

    async def add(self, project: ProjectRecord) -> None: ...

    async def list_for_owner(self, owner_id: str) -> list[ProjectRecord]: ...


class TaskRepository(Protocol):
    async def add(self, task: TaskRecord) -> None: ...

    async def get_for_owner(
        self, task_id: str, owner_id: str, *, lock: bool = False
    ) -> TaskRecord | None: ...

    async def update(self, task: TaskRecord) -> None: ...

    async def list_for_owner(
        self,
        owner_id: str,
        *,
        project_id: str | None,
        status: TaskStatus | None,
        after: tuple[datetime, str] | None,
        limit: int,
    ) -> tuple[list[TaskRecord], tuple[datetime, str] | None]: ...

    async def list_queued(self, limit: int) -> list[TaskRecord]: ...

    async def list_by_statuses(self, statuses: list[TaskStatus], limit: int) -> list[TaskRecord]:
        """W11 通知同步用：按状态集合扫描任务（不限 owner），供任务事件 → 站内消息。"""
        ...

    async def list_children(self, parent_id: str) -> list[TaskRecord]:
        """W19 会话用：直接子任务（创建时间升序），供对话谱系查询。"""
        ...

    async def count_for_project(self, project_id: str) -> int: ...

    async def lock_by_id(self, task_id: str) -> TaskRecord | None:
        """调度器内部用（W03 回收器）：不限 owner 锁定任务行。"""
        ...

    async def claim_candidate(self, now: datetime) -> TaskRecord | None:
        """W03 租约领取候选：QUEUED/RETRY_WAIT 且到期，按 priority 降序、
        available_at 与 id 升序，FOR UPDATE SKIP LOCKED 锁定任务行。"""
        ...


class TaskEventRepository(Protocol):
    async def next_seq(self, task_id: str) -> int: ...

    async def append(
        self, task_id: str, seq: int, event_type: str, payload: dict, trace_id: str
    ) -> TaskEventRecord: ...

    async def list_after(
        self, task_id: str, after_seq: int, limit: int = 500
    ) -> list[TaskEventRecord]: ...

    async def latest_seq(self, task_id: str) -> int: ...


class IdempotencyRepository(Protocol):
    async def get(self, owner_id: str, route: str, key: str) -> IdempotencyRecord | None: ...

    async def insert(self, record: IdempotencyRecord) -> bool: ...


class RunRepository(Protocol):
    async def add(self, run: RunRecord) -> None: ...

    async def get_active(self, task_id: str) -> RunRecord | None: ...

    async def update(self, run: RunRecord) -> None: ...

    async def get_by_id(self, run_id: str) -> RunRecord | None: ...

    async def heartbeat(
        self, run_id: str, epoch: int, worker_id: str, *, now: datetime, lease_until: datetime
    ) -> bool:
        """条件更新续租：匹配 run_id、epoch、当前租约持有者且租约未过期。
        返回 False 表示租约已丢失（旧执行器被拒）。"""
        ...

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
        """栅栏式进度提交：同一事务内匹配 run_id、epoch 与当前租约；
        旧执行器提交被拒（返回 False）。"""
        ...

    async def find_expired(self, now: datetime, limit: int = 50) -> list[RunRecord]:
        """回收器用：活动且租约已过期的运行。"""
        ...
