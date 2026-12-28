"""工具注册表单元测试（W07 / M07）：注册校验强制与样例工具行为。

对照 Atlas-02 §M07 与 AT07 操作：注册时拒绝重名、缺 schema 或未知风险。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest

from atlas.adapters.tools.errors import ToolRegistrationError
from atlas.adapters.tools.registry import InMemoryToolRegistry
from atlas.adapters.tools.samples import build_sample_registry
from atlas.domain.policy import ActionEffect, DataLevel, RiskLevel
from atlas.domain.tools import RestrictedContext, ToolDescriptor


def _descriptor(**overrides) -> ToolDescriptor:
    base: dict[str, Any] = dict(
        name="t.x",
        version="1.0.0",
        description="x",
        input_schema={"type": "object", "properties": {}},
        effect=ActionEffect.READ_PROJECT,
        risk=RiskLevel.L1,
    )
    base.update(overrides)
    return ToolDescriptor(**base)


async def _noop(args: dict, context: RestrictedContext) -> dict:
    return {}


def test_register_ok() -> None:
    registry = InMemoryToolRegistry()
    registry.register(_descriptor(), _noop)
    assert registry.names() == frozenset({"t.x"})
    assert registry.get("t.x") is not None
    assert registry.descriptor_of("t.x") is not None
    assert registry.handler_of("t.x") is not None


def test_duplicate_name_rejected() -> None:
    registry = InMemoryToolRegistry()
    registry.register(_descriptor(), _noop)
    with pytest.raises(ToolRegistrationError) as excinfo:
        registry.register(_descriptor(version="2.0.0"), _noop)
    assert "DUPLICATE_NAME" in excinfo.value.violations
    # 拒绝覆盖安装：原描述符保持不变
    descriptor = registry.get("t.x")
    assert descriptor is not None and descriptor.version == "1.0.0"


def test_missing_schema_rejected() -> None:
    registry = InMemoryToolRegistry()
    with pytest.raises(ToolRegistrationError) as excinfo:
        registry.register(_descriptor(input_schema=None), _noop)
    assert "MISSING_SCHEMA" in excinfo.value.violations


def test_empty_schema_rejected() -> None:
    registry = InMemoryToolRegistry()
    with pytest.raises(ToolRegistrationError) as excinfo:
        registry.register(_descriptor(input_schema={}), _noop)
    assert "MISSING_SCHEMA" in excinfo.value.violations


def test_unknown_effect_rejected() -> None:
    registry = InMemoryToolRegistry()
    with pytest.raises(ToolRegistrationError) as excinfo:
        registry.register(_descriptor(effect="not-an-effect"), _noop)
    assert "UNKNOWN_EFFECT" in excinfo.value.violations


def test_unknown_risk_rejected() -> None:
    registry = InMemoryToolRegistry()
    with pytest.raises(ToolRegistrationError) as excinfo:
        registry.register(_descriptor(risk="L9"), _noop)
    assert "UNKNOWN_RISK" in excinfo.value.violations


@pytest.mark.parametrize("timeout", [0.0, -1.0, 600.1, 1000.0])
def test_invalid_timeout_rejected(timeout: float) -> None:
    registry = InMemoryToolRegistry()
    with pytest.raises(ToolRegistrationError) as excinfo:
        registry.register(_descriptor(timeout_seconds=timeout), _noop)
    assert "INVALID_TIMEOUT" in excinfo.value.violations


def test_get_version_semantics() -> None:
    registry = InMemoryToolRegistry()
    registry.register(_descriptor(version="1.0.0"), _noop)
    assert registry.get("t.x", "1.0.0") is not None
    assert registry.get("t.x", "2.0.0") is None
    assert registry.get("t.y") is None


def test_sample_registry_builds() -> None:
    registry = build_sample_registry()
    assert registry.names() == frozenset({"sample.echo", "sample.now", "sample.text_stats"})
    for descriptor in registry.descriptors():
        assert descriptor.effect is ActionEffect.READ_PROJECT
        assert descriptor.egress is False
        assert descriptor.required_scopes == frozenset({"read"})


def test_sample_echo_handler() -> None:
    registry = build_sample_registry()
    handler = registry.handler_of("sample.echo")
    assert handler is not None
    context = RestrictedContext(
        owner_id="u", task_id="t", step_id="s", data_level=DataLevel.PERSONAL
    )
    result = asyncio.run(handler({"text": "你好"}, context))
    assert result == {"echo": "你好", "length": 2}


def test_sample_now_injected_clock() -> None:
    fixed = datetime(2026, 12, 28, 8, 0, 0, tzinfo=UTC)
    registry = build_sample_registry(clock=lambda: fixed)
    handler = registry.handler_of("sample.now")
    assert handler is not None
    context = RestrictedContext(
        owner_id="u", task_id="t", step_id="s", data_level=DataLevel.PERSONAL
    )
    result = asyncio.run(handler({}, context))
    assert result["now"] == fixed.isoformat()


def test_sample_text_stats_handler() -> None:
    registry = build_sample_registry()
    handler = registry.handler_of("sample.text_stats")
    assert handler is not None
    context = RestrictedContext(
        owner_id="u", task_id="t", step_id="s", data_level=DataLevel.PERSONAL
    )
    result = asyncio.run(handler({"text": "你好\n世界"}, context))
    assert result["characters"] == 5
    assert result["cjk_characters"] == 4
    assert result["lines"] == 2
    assert len(result["sha256_prefix"]) == 18
