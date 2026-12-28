"""图状态模式（M03 / W03；Atlas-02 §3.2 第 3 条）。

大文件仅保存引用；不把密钥、整页 HTML 或任意执行对象序列化进状态。
所有字段必须 JSON 可序列化（PostgresSaver 检查点持久化）。
"""

from __future__ import annotations

from typing import Any, TypedDict


class PlanStep(TypedDict, total=False):
    """结构化步骤：复杂任务生成步骤数组（§3.2 第 4 条）。"""

    step_id: str
    tool: str
    args: dict[str, Any]  # 小参数内联；大参数走 args_ref
    args_ref: str  # 大参数引用（W07/W10 存储）
    depends_on: list[str]
    success_check: str


class AtlasGraphState(TypedDict, total=False):
    # -- 设计冻结字段（§3.2 第 3 条） --
    task_id: str
    run_id: str
    graph_version: str
    project_id: str
    policy_version: str
    plan: list[PlanStep]
    cursor: int  # 下一个待执行步骤下标
    context_refs: list[str]
    tool_result_refs: list[str]
    remaining_steps: int
    deadline: float  # 活跃时间预算截止（epoch 秒）；等待人工不占活跃时间
    approval_ref: str  # 当前审批引用 "step_id:approval_id"
    errors: list[dict]
    # -- 执行上下文（审批摘要与事件需要） --
    owner_id: str
    kind: str
    goal: str
    # -- 限额与循环保护（§3.2 第 5 条） --
    model_calls: int
    tool_steps: int
    repair_rounds: int
    last_tool_key: str
    repeated_count: int
    loop_anchor_cursor: int  # 设置 last_tool_key 时的游标（循环保护计数口径）
    step_attempts: dict[str, int]
    # -- worker 协作字段 --
    step_results: list[dict]  # 仅小摘要；大结果存引用
    deferred: str  # 非空 = 延迟排队原因（如 no_slot）
    # 终局：succeeded/failed/paused/cancelled/cancel_unknown/
    #       needs_review/rejected/invalid_plan
    outcome: str
    route_hint: str  # 节点间路由提示（内部字段）
    interrupt_payload: dict  # interrupt 恢复值（服务端生成）
