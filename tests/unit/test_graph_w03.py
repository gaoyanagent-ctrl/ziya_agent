"""W03 单元测试：计划校验、限额与循环保护、确定性假工具、计划推导。

纯函数与确定性逻辑，不需要数据库；对应 Atlas-02 §3.2 第 4/5 条。
"""

from __future__ import annotations

import asyncio

import pytest

from atlas.graphs.limits import (
    DEFAULT_LIMITS,
    Limits,
    backoff_seconds,
    check_limits,
    should_exit_repeated,
    tool_key,
)
from atlas.graphs.plan import validate_plan
from atlas.graphs.planning import DEFAULT_PLANS, derive_plan
from atlas.graphs.tools import (
    TOOLS,
    ToolError,
    TransientToolError,
    UnknownEffectError,
    run_tool,
    tool_names,
)

# -- 计划校验 --


def test_validate_plan_ok() -> None:
    plan = [
        {"step_id": "s1", "tool": "fake.read", "args": {"a": 1}},
        {"step_id": "s2", "tool": "fake.echo", "depends_on": ["s1"]},
    ]
    assert validate_plan(plan, tool_names()) == []


def test_validate_plan_empty() -> None:
    errors = validate_plan([], tool_names())
    assert len(errors) == 1
    assert errors[0]["code"] == "PLAN_EMPTY"


def test_validate_plan_missing_step_id() -> None:
    errors = validate_plan([{"tool": "fake.read"}], tool_names())
    assert any(e["code"] == "STEP_ID_MISSING" for e in errors)


def test_validate_plan_duplicate_step_id() -> None:
    plan = [
        {"step_id": "s1", "tool": "fake.read"},
        {"step_id": "s1", "tool": "fake.echo"},
    ]
    errors = validate_plan(plan, tool_names())
    assert any(e["code"] == "STEP_ID_DUPLICATE" for e in errors)


def test_validate_plan_unknown_tool() -> None:
    errors = validate_plan([{"step_id": "s1", "tool": "no.such"}], tool_names())
    assert any(e["code"] == "TOOL_UNKNOWN" for e in errors)


def test_validate_plan_tool_not_in_allowed_subset() -> None:
    # 模型建议只能缩小允许范围：注册表存在但不在子集内 → 拒绝
    errors = validate_plan(
        [{"step_id": "s1", "tool": "fake.heavy_build"}], frozenset({"fake.read"})
    )
    assert any(e["code"] == "TOOL_UNKNOWN" for e in errors)


def test_validate_plan_bad_args() -> None:
    plan = [{"step_id": "s1", "tool": "fake.read", "args": "not-a-dict"}]
    errors = validate_plan(plan, tool_names())
    assert any(e["code"] == "ARGS_INVALID" for e in errors)


def test_validate_plan_depends_unknown() -> None:
    plan = [{"step_id": "s1", "tool": "fake.read", "depends_on": ["ghost"]}]
    errors = validate_plan(plan, tool_names())
    assert any(e["code"] == "DEPENDS_UNKNOWN" for e in errors)


def test_validate_plan_cycle_detected() -> None:
    plan = [
        {"step_id": "s1", "tool": "fake.read", "depends_on": ["s2"]},
        {"step_id": "s2", "tool": "fake.echo", "depends_on": ["s1"]},
    ]
    errors = validate_plan(plan, tool_names())
    assert any(e["code"] == "PLAN_CYCLE" for e in errors)


def test_validate_plan_self_cycle() -> None:
    plan = [{"step_id": "s1", "tool": "fake.read", "depends_on": ["s1"]}]
    errors = validate_plan(plan, tool_names())
    assert any(e["code"] == "PLAN_CYCLE" for e in errors)


# -- 限额与循环保护 --


def test_tool_key_stable_and_order_insensitive() -> None:
    k1 = tool_key({"step_id": "s", "tool": "fake.read", "args": {"a": 1, "b": 2}})
    k2 = tool_key({"step_id": "s", "tool": "fake.read", "args": {"b": 2, "a": 1}})
    assert k1 == k2


def test_tool_key_differs_on_args() -> None:
    k1 = tool_key({"tool": "fake.read", "args": {"a": 1}})
    k2 = tool_key({"tool": "fake.read", "args": {"a": 2}})
    assert k1 != k2


def test_check_limits_none_when_fresh() -> None:
    state = {"model_calls": 0, "tool_steps": 0, "repair_rounds": 0, "deadline": None}
    assert check_limits(state, DEFAULT_LIMITS, now_epoch=0.0) is None


def test_check_limits_tool_steps() -> None:
    state = {"tool_steps": 30, "deadline": None}
    assert check_limits(state, DEFAULT_LIMITS, now_epoch=0.0) == "LIMIT_TOOL_STEPS"


def test_check_limits_model_calls() -> None:
    state = {"model_calls": 20, "deadline": None}
    assert check_limits(state, DEFAULT_LIMITS, now_epoch=0.0) == "LIMIT_MODEL_CALLS"


def test_check_limits_repair_rounds() -> None:
    state = {"repair_rounds": 2, "deadline": None}
    assert check_limits(state, DEFAULT_LIMITS, now_epoch=0.0) == "LIMIT_REPAIR_ROUNDS"


def test_check_limits_active_time() -> None:
    state = {"deadline": 100.0}
    assert check_limits(state, DEFAULT_LIMITS, now_epoch=101.0) == "LIMIT_ACTIVE_TIME"
    assert check_limits(state, DEFAULT_LIMITS, now_epoch=99.0) is None


def test_backoff_seconds_sequence() -> None:
    # 第 1、2 次重试退避基数 2、8 秒；无抖动
    assert backoff_seconds(1, DEFAULT_LIMITS, jitter=0.0) == 2.0
    assert backoff_seconds(2, DEFAULT_LIMITS, jitter=0.0) == 8.0
    # 超出退避表沿用最后一项
    assert backoff_seconds(3, DEFAULT_LIMITS, jitter=0.0) == 8.0


def test_backoff_jitter_bounded() -> None:
    base = backoff_seconds(1, DEFAULT_LIMITS, jitter=0.0)
    with_jitter = backoff_seconds(1, DEFAULT_LIMITS, jitter=100.0)
    assert with_jitter - base <= DEFAULT_LIMITS.retry_jitter_max


def test_should_exit_repeated_threshold() -> None:
    limits = Limits(repeat_exit_threshold=3)
    key = "k"
    assert not should_exit_repeated({"last_tool_key": "", "repeated_count": 0}, limits, key)
    assert not should_exit_repeated({"last_tool_key": key, "repeated_count": 1}, limits, key)
    assert should_exit_repeated({"last_tool_key": key, "repeated_count": 2}, limits, key)


# -- 确定性假工具 --


def test_run_tool_deterministic() -> None:
    tool = TOOLS["fake.echo"]
    r1 = asyncio.run(run_tool(tool, {"text": "hi"}, attempt=1))
    r2 = asyncio.run(run_tool(tool, {"text": "hi"}, attempt=1))
    assert r1 == r2
    assert r1["tool"] == "fake.echo"


def test_flaky_read_transient_then_success() -> None:
    tool = TOOLS["fake.flaky_read"]
    with pytest.raises(TransientToolError):
        asyncio.run(run_tool(tool, {"fail_times": 1}, attempt=1))
    result = asyncio.run(run_tool(tool, {"fail_times": 1}, attempt=2))
    assert result["tool"] == "fake.flaky_read"


def test_unknown_write_raises() -> None:
    tool = TOOLS["fake.unknown_write"]
    with pytest.raises(UnknownEffectError):
        asyncio.run(run_tool(tool, {"unknown_effect": True}, attempt=1))


def test_write_tool_failure_not_transient() -> None:
    tool = TOOLS["fake.write_workspace"]
    with pytest.raises(ToolError) as exc_info:
        asyncio.run(run_tool(tool, {"fail_times": 1}, attempt=1))
    assert exc_info.value.retryable is False


# -- 计划推导 --


def test_derive_plan_json_convention() -> None:
    import json

    goal = json.dumps({"plan": [{"step_id": "x1", "tool": "fake.read"}]})
    plan = derive_plan(goal, "research")
    assert plan == [{"step_id": "x1", "tool": "fake.read"}]


def test_derive_plan_kind_default() -> None:
    plan = derive_plan("随便一个目标", "build")
    assert plan == DEFAULT_PLANS["build"]
    assert any(s["tool"] == "fake.heavy_build" for s in plan)


def test_derive_plan_invalid_json_falls_back() -> None:
    plan = derive_plan("{not json", "chat")
    assert plan == DEFAULT_PLANS["chat"]


def test_derive_plan_unknown_kind_falls_back_to_chat() -> None:
    plan = derive_plan("目标", "unknown-kind")
    assert plan == DEFAULT_PLANS["chat"]
