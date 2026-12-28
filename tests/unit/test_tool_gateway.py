"""工具网关单元测试（W07）：前置检查顺序、零下游触达、超时与核查状态。

对照 ADR-0008 第 3、4 条与 AT07 通过条件：非法/越权调用被拒且未触达下游。
"""

from __future__ import annotations

import asyncio
from typing import Any

from atlas.adapters.tools.errors import ToolUnknownEffectError
from atlas.adapters.tools.registry import InMemoryToolRegistry
from atlas.adapters.tools.samples import build_sample_registry
from atlas.application.tools import ToolGateway
from atlas.domain.policy import ActionEffect, DataLevel, PolicyDecision, RiskLevel
from atlas.domain.tools import RestrictedContext, ToolCall, ToolDescriptor, ToolResult, ToolStatus
from atlas.ports.policy import DefaultPolicy, PolicyPort


class CountingHandler:
    """记录调用次数的 handler；可注入异常与延迟。"""

    def __init__(
        self, result: dict | None = None, exc: Exception | None = None, delay: float = 0.0
    ):
        self.calls = 0
        self._result = result if result is not None else {"ok": True}
        self._exc = exc
        self._delay = delay

    async def __call__(self, args: dict, context: RestrictedContext) -> dict:
        self.calls += 1
        if self._exc is not None:
            raise self._exc
        if self._delay:
            await asyncio.sleep(self._delay)
        return self._result


def _descriptor(name: str, effect: ActionEffect, risk: RiskLevel, **overrides) -> ToolDescriptor:
    base: dict[str, Any] = dict(
        name=name,
        version="1.0.0",
        description=name,
        input_schema={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        effect=effect,
        risk=risk,
    )
    base.update(overrides)
    return ToolDescriptor(**base)


def _context(**overrides) -> RestrictedContext:
    base: dict[str, Any] = dict(
        owner_id="u",
        task_id="t",
        step_id="s",
        data_level=DataLevel.PUBLIC,
        scopes=frozenset({"read"}),
    )
    base.update(overrides)
    return RestrictedContext(**base)


def _call(tool: str = "t.read", **overrides) -> ToolCall:
    base: dict[str, Any] = dict(
        tool=tool,
        tool_version="1.0.0",
        args={"text": "x"},
        owner_id="u",
        task_id="t",
        step_id="s",
    )
    base.update(overrides)
    return ToolCall(**base)


def _err(result: ToolResult) -> dict[str, Any]:
    """断言 error 存在并返回（测试断言用）。"""

    assert result.error is not None
    return result.error


def _gateway(registry: InMemoryToolRegistry, policy: PolicyPort | None = None) -> ToolGateway:
    return ToolGateway(registry, policy or DefaultPolicy())


def test_invoke_success_with_evidence_and_usage() -> None:
    registry = build_sample_registry()
    gateway = _gateway(registry)
    result = asyncio.run(
        gateway.invoke(
            _call(tool="sample.echo"),
            _context(scopes=frozenset({"read"})),
        )
    )
    assert result.status is ToolStatus.SUCCEEDED
    assert result.payload == {"echo": "x", "length": 1}
    assert result.evidence[0].kind == "tool_output"
    assert result.evidence[0].locator == "tool://sample.echo"
    assert len(result.evidence[0].digest) == 64
    assert result.usage.duration_ms is not None and result.usage.duration_ms >= 0
    assert result.external_receipt is None  # 只读样例无出站（如实标记）
    assert result.error is None


def test_unknown_tool_rejected_zero_downstream() -> None:
    handler = CountingHandler()
    registry = InMemoryToolRegistry()
    gateway = _gateway(registry)
    result = asyncio.run(gateway.invoke(_call(tool="t.nope"), _context()))
    assert result.status is ToolStatus.REJECTED
    assert _err(result)["code"] == "UNKNOWN_TOOL"
    assert handler.calls == 0


def test_version_mismatch_rejected() -> None:
    registry = build_sample_registry()
    handler = CountingHandler()
    registry.register(_descriptor("t.x", ActionEffect.READ_PROJECT, RiskLevel.L1), handler)
    gateway = _gateway(registry)
    result = asyncio.run(gateway.invoke(_call(tool="t.x", tool_version="9.9.9"), _context()))
    assert result.status is ToolStatus.REJECTED
    assert _err(result)["code"] == "VERSION_MISMATCH"
    assert handler.calls == 0


def test_skill_allow_list_enforced() -> None:
    registry = build_sample_registry()
    handler = CountingHandler()
    registry.register(_descriptor("t.x", ActionEffect.READ_PROJECT, RiskLevel.L1), handler)
    gateway = _gateway(registry)
    context = _context(skill_slug="demo", skill_allowed_tools=frozenset({"sample.now"}))
    result = asyncio.run(gateway.invoke(_call(tool="t.x"), context))
    assert result.status is ToolStatus.REJECTED
    assert _err(result)["code"] == "SKILL_NOT_ALLOWED"
    assert handler.calls == 0


def test_scope_missing_rejected() -> None:
    handler = CountingHandler()
    registry = InMemoryToolRegistry()
    registry.register(
        _descriptor(
            "t.x", ActionEffect.WRITE_WORKSPACE, RiskLevel.L2, required_scopes=frozenset({"write"})
        ),
        handler,
    )
    gateway = _gateway(registry)
    result = asyncio.run(gateway.invoke(_call(tool="t.x"), _context(scopes=frozenset({"read"}))))
    assert result.status is ToolStatus.REJECTED
    assert _err(result)["code"] == "SCOPE_MISSING"
    assert handler.calls == 0


def test_args_schema_invalid_rejected() -> None:
    handler = CountingHandler()
    registry = build_sample_registry()
    registry.register(_descriptor("t.x", ActionEffect.READ_PROJECT, RiskLevel.L1), handler)
    gateway = _gateway(registry)
    result = asyncio.run(gateway.invoke(_call(tool="t.x", args={}), _context()))
    assert result.status is ToolStatus.REJECTED
    assert _err(result)["code"] == "ARGS_SCHEMA_INVALID"
    assert handler.calls == 0


def test_policy_denied_l5_zero_downstream() -> None:
    handler = CountingHandler()
    registry = InMemoryToolRegistry()
    registry.register(_descriptor("t.secret", ActionEffect.HOST_SECRET, RiskLevel.L5), handler)
    gateway = _gateway(registry)
    result = asyncio.run(gateway.invoke(_call(tool="t.secret"), _context()))
    assert result.status is ToolStatus.REJECTED
    assert _err(result)["code"] == "POLICY_DENIED"
    assert "HARD_DENY_L5" in _err(result)["reasons"]
    assert handler.calls == 0


def test_approval_required_l3_zero_downstream() -> None:
    handler = CountingHandler()
    registry = InMemoryToolRegistry()
    registry.register(
        _descriptor("t.download", ActionEffect.DOWNLOAD_DEPENDENCY, RiskLevel.L3), handler
    )
    gateway = _gateway(registry)
    result = asyncio.run(gateway.invoke(_call(tool="t.download"), _context()))
    assert result.status is ToolStatus.REJECTED
    assert _err(result)["code"] == "APPROVAL_REQUIRED"
    assert handler.calls == 0  # 未触达下游；审批消费在图编排层（W05）


def test_secret_data_level_entry_reject() -> None:
    handler = CountingHandler()
    registry = build_sample_registry()
    registry.register(_descriptor("t.x", ActionEffect.READ_PROJECT, RiskLevel.L1), handler)
    gateway = _gateway(registry)
    result = asyncio.run(gateway.invoke(_call(tool="t.x"), _context(data_level=DataLevel.SECRET)))
    assert result.status is ToolStatus.REJECTED
    assert "HARD_DENY_SECRET_DATA" in _err(result)["reasons"]
    assert handler.calls == 0


def test_timeout_cancels_handler() -> None:
    handler = CountingHandler(delay=0.5)
    registry = InMemoryToolRegistry()
    registry.register(
        _descriptor("t.slow", ActionEffect.READ_PROJECT, RiskLevel.L1, timeout_seconds=0.05),
        handler,
    )
    gateway = _gateway(registry)
    result = asyncio.run(gateway.invoke(_call(tool="t.slow"), _context()))
    assert result.status is ToolStatus.TIMEOUT
    assert _err(result)["code"] == "TIMEOUT"
    assert result.usage.duration_ms is not None


def test_unknown_effect_needs_review() -> None:
    handler = CountingHandler(exc=ToolUnknownEffectError("写效果未知", retry_after=30.0))
    registry = InMemoryToolRegistry()
    registry.register(_descriptor("t.risky", ActionEffect.WRITE_WORKSPACE, RiskLevel.L2), handler)
    gateway = _gateway(registry)
    result = asyncio.run(gateway.invoke(_call(tool="t.risky"), _context()))
    assert result.status is ToolStatus.NEEDS_REVIEW
    assert _err(result)["retry_after"] == 30.0
    assert handler.calls == 1


def test_handler_exception_failed() -> None:
    handler = CountingHandler(exc=ValueError("内部错误"))
    registry = InMemoryToolRegistry()
    registry.register(_descriptor("t.x", ActionEffect.READ_PROJECT, RiskLevel.L1), handler)
    gateway = _gateway(registry)
    result = asyncio.run(gateway.invoke(_call(tool="t.x"), _context()))
    assert result.status is ToolStatus.FAILED
    assert _err(result)["code"] == "TOOL_FAILED"
    assert "Traceback" not in _err(result)["message"]  # 不泄露栈


def test_policy_port_injected() -> None:
    """策略端口可注入（测试替身）：ALLOW 直通。"""

    class AlwaysAllow(PolicyPort):
        async def evaluate(self, proposal, context):
            from atlas.domain.policy import PolicyOutcome

            return PolicyOutcome(PolicyDecision.ALLOW, proposal.risk, ["TEST"])

    handler = CountingHandler(result={"done": True})
    registry = InMemoryToolRegistry()
    registry.register(_descriptor("t.x", ActionEffect.READ_PROJECT, RiskLevel.L1), handler)
    gateway = _gateway(registry, AlwaysAllow())
    result = asyncio.run(gateway.invoke(_call(tool="t.x"), _context()))
    assert result.status is ToolStatus.SUCCEEDED
    assert handler.calls == 1
