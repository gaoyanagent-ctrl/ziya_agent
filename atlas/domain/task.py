"""任务领域（M02 / W02）：状态机、命令与版本规则。

状态与转换按 Atlas-02 §3.1 冻结；本模块只依赖标准库，不含框架与网络。
"""

from __future__ import annotations

from enum import StrEnum


class TaskStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    PAUSING = "PAUSING"
    PAUSED = "PAUSED"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    WAITING_INPUT = "WAITING_INPUT"
    RETRY_WAIT = "RETRY_WAIT"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    CANCELLING = "CANCELLING"
    CANCELLED = "CANCELLED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


#: 终态（Atlas-02 §3.1）
TERMINAL_STATUSES = frozenset({TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED})

#: 默认项目名（个人收件箱）：任务未指定项目时归属该项目（ADR-0002）
DEFAULT_PROJECT_NAME = "个人收件箱"


class TaskCommand(StrEnum):
    PAUSE = "pause"
    RESUME = "resume"
    CANCEL = "cancel"
    REPLY = "reply"
    RECONCILE = "reconcile"
    RERUN = "rerun"


#: 用户命令 → 目标状态；返回 None 表示非法转换（调用方应返回 409）。
#: 规则来源：Atlas-02 §3.1 状态机表。
def command_transition(
    status: TaskStatus, command: TaskCommand, resolution: str | None = None
) -> TaskStatus | None:
    if command is TaskCommand.PAUSE:
        # RUNNING | 用户暂停 | PAUSING
        return TaskStatus.PAUSING if status is TaskStatus.RUNNING else None

    if command is TaskCommand.RESUME:
        # PAUSED、WAITING_INPUT | 继续 | QUEUED
        if status in (TaskStatus.PAUSED, TaskStatus.WAITING_INPUT):
            return TaskStatus.QUEUED
        return None

    if command is TaskCommand.CANCEL:
        # 非终态且未在核查：空闲任务直接终止，在途任务进入 CANCELLING
        if status in TERMINAL_STATUSES:
            return None
        if status is TaskStatus.NEEDS_REVIEW:
            return None  # NEEDS_REVIEW 只允许核查命令
        if status in (TaskStatus.RUNNING, TaskStatus.PAUSING, TaskStatus.CANCELLING):
            return TaskStatus.CANCELLING
        return TaskStatus.CANCELLED

    if command is TaskCommand.REPLY:
        # WAITING_INPUT | 提交合法输入 | QUEUED
        return TaskStatus.QUEUED if status is TaskStatus.WAITING_INPUT else None

    if command is TaskCommand.RECONCILE:
        # NEEDS_REVIEW | 核对已成功或确认未执行 | QUEUED 或 CANCELLED
        # A01 修复：必须给出明确结论（succeeded/not_executed）才可解除冻结；
        # 未指定结论时不得自动排队（服务层先以 422 拒绝，此处兜底返回 None）。
        if status is not TaskStatus.NEEDS_REVIEW:
            return None
        if resolution == "not_executed":
            return TaskStatus.CANCELLED
        if resolution == "succeeded":
            return TaskStatus.QUEUED
        return None

    if command is TaskCommand.RERUN:
        # 用户显式重跑创建关联的新任务；W02 冻结为仅终态可重跑（ADR-0002）
        return status if status in TERMINAL_STATUSES else None

    return None


#: 内部转换（Worker/调度驱动，非用户命令）：(当前状态, 触发) → 下一状态。
#: 触发名仅用于服务层分派，不是对外契约。
INTERNAL_TRANSITIONS: dict[tuple[TaskStatus, str], TaskStatus] = {
    (TaskStatus.QUEUED, "acquire"): TaskStatus.RUNNING,
    (TaskStatus.RETRY_WAIT, "acquire"): TaskStatus.RUNNING,
    (TaskStatus.PAUSING, "checkpoint_saved"): TaskStatus.PAUSED,
    # W03 回收分支：PAUSING 中租约过期且检查点未保存，暂停意图未完成，重新排队
    # （触发名仅用于内部调度分派，非对外契约；见 ADR-0006）。
    (TaskStatus.PAUSING, "requeue"): TaskStatus.QUEUED,
    (TaskStatus.RUNNING, "waiting_approval"): TaskStatus.WAITING_APPROVAL,
    (TaskStatus.RUNNING, "waiting_input"): TaskStatus.WAITING_INPUT,
    (TaskStatus.WAITING_APPROVAL, "approved"): TaskStatus.QUEUED,
    (TaskStatus.WAITING_APPROVAL, "rejected"): TaskStatus.CANCELLED,
    (TaskStatus.RUNNING, "retry"): TaskStatus.RETRY_WAIT,
    (TaskStatus.RUNNING, "unknown_effect"): TaskStatus.NEEDS_REVIEW,
    (TaskStatus.PAUSING, "unknown_effect"): TaskStatus.NEEDS_REVIEW,
    (TaskStatus.CANCELLING, "unknown_effect"): TaskStatus.NEEDS_REVIEW,
    (TaskStatus.CANCELLING, "inflight_processed"): TaskStatus.CANCELLED,
    (TaskStatus.RUNNING, "validated"): TaskStatus.SUCCEEDED,
    (TaskStatus.RUNNING, "unrecoverable"): TaskStatus.FAILED,
    (TaskStatus.PAUSING, "unrecoverable"): TaskStatus.FAILED,
    (TaskStatus.RETRY_WAIT, "unrecoverable"): TaskStatus.FAILED,
}


def internal_transition(status: TaskStatus, trigger: str) -> TaskStatus | None:
    return INTERNAL_TRANSITIONS.get((status, trigger))


#: 各状态下客户端可见的可用动作（契约字段 available_actions）。
_ACTIONS_BY_STATUS: dict[TaskStatus, list[TaskCommand]] = {
    TaskStatus.QUEUED: [TaskCommand.CANCEL, TaskCommand.RERUN],
    TaskStatus.RUNNING: [TaskCommand.PAUSE, TaskCommand.CANCEL],
    TaskStatus.PAUSING: [],
    TaskStatus.PAUSED: [TaskCommand.RESUME, TaskCommand.CANCEL, TaskCommand.RERUN],
    TaskStatus.WAITING_APPROVAL: [TaskCommand.CANCEL],
    TaskStatus.WAITING_INPUT: [TaskCommand.REPLY, TaskCommand.RESUME, TaskCommand.CANCEL],
    TaskStatus.RETRY_WAIT: [TaskCommand.CANCEL],
    TaskStatus.NEEDS_REVIEW: [TaskCommand.RECONCILE],
    TaskStatus.CANCELLING: [],
    TaskStatus.CANCELLED: [TaskCommand.RERUN],
    TaskStatus.SUCCEEDED: [TaskCommand.RERUN],
    TaskStatus.FAILED: [TaskCommand.RERUN],
}


def allowed_actions(status: TaskStatus) -> list[str]:
    """RERUN 的可用性以 command_transition 复核，避免两处规则漂移。"""
    actions = [command.value for command in _ACTIONS_BY_STATUS.get(status, [])]
    if TaskCommand.RERUN.value in actions:
        # command_transition 对 rerun 仅终态放行；保持单一规则来源
        actions = [a for a in actions if a != TaskCommand.RERUN.value]
        if status in TERMINAL_STATUSES:
            actions.append(TaskCommand.RERUN.value)
    return actions
