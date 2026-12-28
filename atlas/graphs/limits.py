"""执行限额与循环保护（M03 / W03；Atlas-02 §3.2 第 5 条）。

默认限制：20 次模型调用、30 个工具步骤、30 分钟活跃时间、两轮修复。
等待人工不占活跃时间（deadline 只在工具执行期间消耗——W03 假工具阶段
以节点级检查近似；W04 接真实模型后按活跃时间精确核算）。
连续三次相同工具参数且没有新增结果时退出并报告。
临时只读调用最多重试两次，退避 2、8 秒加抖动，尊重 Retry-After。
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from atlas.graphs.state import AtlasGraphState, PlanStep


@dataclass(frozen=True)
class Limits:
    max_model_calls: int = 20
    max_tool_steps: int = 30
    max_active_seconds: int = 1800
    max_repair_rounds: int = 2
    repeat_exit_threshold: int = 3
    read_retry_max: int = 2  # 最多重试两次（共三次尝试）
    retry_backoff_seconds: tuple[float, ...] = (2.0, 8.0)  # 第 1、2 次重试的退避基数
    retry_jitter_max: float = 0.5  # 抖动上限（秒）；测试可注入 0


DEFAULT_LIMITS = Limits()


def tool_key(step: PlanStep) -> str:
    """工具身份键：工具名 + 规范化参数（键排序、紧凑分隔）。"""
    args = step.get("args") or {}
    args_ref = step.get("args_ref") or ""
    raw = json.dumps(
        {"tool": step.get("tool", ""), "args": args, "args_ref": args_ref},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return raw


def check_limits(state: AtlasGraphState, limits: Limits, now_epoch: float) -> str | None:
    """返回限额超限原因码；未超限返回 None。"""
    if int(state.get("model_calls") or 0) >= limits.max_model_calls:
        return "LIMIT_MODEL_CALLS"
    if int(state.get("tool_steps") or 0) >= limits.max_tool_steps:
        return "LIMIT_TOOL_STEPS"
    if int(state.get("repair_rounds") or 0) >= limits.max_repair_rounds:
        return "LIMIT_REPAIR_ROUNDS"
    deadline = state.get("deadline")
    if deadline is not None and now_epoch > float(deadline):
        return "LIMIT_ACTIVE_TIME"
    return None


def backoff_seconds(retry_index: int, limits: Limits, jitter: float = 0.0) -> float:
    """第 retry_index 次重试（1 起）的退避：2、8 秒基数加抖动。

    超出退避表时沿用最后一项（真实工具若带 Retry-After 以其为准——W07 接入）。
    """
    table = limits.retry_backoff_seconds
    if not table:
        return 0.0
    base = table[min(retry_index, len(table)) - 1]
    return base + max(0.0, min(jitter, limits.retry_jitter_max))


def should_exit_repeated(state: AtlasGraphState, limits: Limits, key: str) -> bool:
    """连续 repeat_exit_threshold 次相同工具参数且没有新增结果时退出。"""
    return (
        state.get("last_tool_key") == key
        and int(state.get("repeated_count") or 0) + 1 >= limits.repeat_exit_threshold
    )
