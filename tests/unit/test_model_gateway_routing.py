"""模型网关路由单元测试（W04 / AT04 单元级）：三模式、重试与修正语义、用量记录、出口零审计。

全部走 HTTP 模拟器（httpx.MockTransport），不产生真实网络出口；
SimulatedBackend.requests 即出口监听记录（AT04 监听商业及搜索出口的单元等价物）。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from atlas.adapters.model_gateway.simulator import SimulatedBackend, build_simulated_adapter
from atlas.adapters.model_gateway.usage_sink import InMemoryUsageSink
from atlas.application.model_gateway import ModelGateway
from atlas.domain.model_gateway import (
    ContextSegments,
    DataLevel,
    GatewayError,
    ModelMode,
    ModelRequest,
    PriceSpec,
    ProviderKind,
    ProviderSpec,
    usage_display,
)
from atlas.ports.policy import DefaultPolicy

PRIVATE_DOMAIN = "private.example.invalid"
CLOUD_DOMAIN = "cloud.example.invalid"


class SleepRecorder:
    def __init__(self) -> None:
        self.sleeps: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.sleeps.append(seconds)


def make_harness(
    *, private_available: bool = True, cloud_available: bool = True, **spec_overrides
) -> SimpleNamespace:
    private_spec = ProviderSpec(
        provider_id="spark-sim",
        kind=ProviderKind.PRIVATE_NET,
        base_url=f"https://{PRIVATE_DOMAIN}",
        models=("emerald-sim",),
        quality_score=8.0,
        available=private_available,
        simulated=True,
        **spec_overrides,
    )
    cloud_spec = ProviderSpec(
        provider_id="cloud-sim",
        kind=ProviderKind.CLOUD,
        base_url=f"https://{CLOUD_DOMAIN}",
        models=("cloud-sim-1",),
        quality_score=6.0,
        available=cloud_available,
        simulated=True,
    )
    private_backend = SimulatedBackend(default_text="私网模拟回复")
    cloud_backend = SimulatedBackend(default_text="云端模拟回复")
    private_adapter, _ = build_simulated_adapter(
        provider_id="spark-sim",
        base_url=private_spec.base_url,
        model_id="emerald-sim",
        backend=private_backend,
    )
    cloud_adapter, _ = build_simulated_adapter(
        provider_id="cloud-sim",
        base_url=cloud_spec.base_url,
        model_id="cloud-sim-1",
        backend=cloud_backend,
    )
    sink = InMemoryUsageSink()
    sleeps = SleepRecorder()

    def make_gateway(**overrides) -> ModelGateway:
        kwargs = dict(
            specs=[private_spec, cloud_spec],
            adapters={"spark-sim": private_adapter, "cloud-sim": cloud_adapter},
            policy=DefaultPolicy(),
            usage_sink=sink,
            sleep=sleeps,
        )
        kwargs.update(overrides)
        return ModelGateway(**kwargs)

    return SimpleNamespace(
        make_gateway=make_gateway,
        private_backend=private_backend,
        cloud_backend=cloud_backend,
        sink=sink,
        sleeps=sleeps,
        private_spec=private_spec,
        cloud_spec=cloud_spec,
    )


def make_request(**overrides) -> ModelRequest:
    base = dict(
        request_id="req-1",
        purpose="单元测试",
        privacy=DataLevel.PUBLIC,
        allowed_targets=frozenset({PRIVATE_DOMAIN, CLOUD_DOMAIN}),
        context=ContextSegments(goal="目标"),
        mode=ModelMode.AUTO,
    )
    base.update(overrides)
    return ModelRequest(**base)


TOOL_SCHEMA = (
    {
        "name": "get_weather",
        "description": "查询城市天气",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
            "additionalProperties": False,
        },
    },
)


# ---------------------------------------------------------------- 私密出口零


def test_private_mode_personal_zero_cloud_egress():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        result = await gateway.generate(
            make_request(mode=ModelMode.PRIVATE, privacy=DataLevel.PERSONAL)
        )
        assert result.provider == "spark-sim"
        # 出口监听：云供应商零请求（AT04「私密内容外发请求为零」的单元等价）
        assert h.cloud_backend.requests == []
        assert len(h.private_backend.requests) == 1
        record = h.sink.records[-1]
        assert record.egress_target == PRIVATE_DOMAIN
        assert record.outcome == "success"

    asyncio.run(scenario())


def test_secret_forbidden_at_entry():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        with pytest.raises(GatewayError) as exc_info:
            await gateway.generate(make_request(privacy=DataLevel.SECRET))
        assert exc_info.value.code.value == "SECRET_FORBIDDEN"
        assert h.private_backend.requests == [] and h.cloud_backend.requests == []
        assert h.sink.records[-1].error_code == "SECRET_FORBIDDEN"

    asyncio.run(scenario())


def test_personal_auto_mode_never_routes_cloud():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        result = await gateway.generate(make_request(privacy=DataLevel.PERSONAL))
        assert result.provider == "spark-sim"
        assert h.cloud_backend.requests == []
        rejection = h.sink.records[-1].rejections
        assert any(
            pid == "cloud-sim" and reason == "CLOUD_NOT_ALLOWED_FOR_LEVEL"
            for pid, reason in rejection
        )

    asyncio.run(scenario())


def test_no_candidate_when_targets_empty():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        with pytest.raises(GatewayError) as exc_info:
            await gateway.generate(make_request(allowed_targets=frozenset()))
        assert exc_info.value.code.value == "NO_CANDIDATE"
        assert h.private_backend.requests == [] and h.cloud_backend.requests == []

    asyncio.run(scenario())


def test_fallback_only_authorized_targets():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        # 仅授权私网目标：云被 TARGET_NOT_AUTHORIZED 拒绝，回退不越界
        result = await gateway.generate(make_request(allowed_targets=frozenset({PRIVATE_DOMAIN})))
        assert result.provider == "spark-sim"
        assert h.cloud_backend.requests == []

    asyncio.run(scenario())


# ---------------------------------------------------------------- 重试与修正语义


def test_rate_limit_retry_with_backoff():
    async def scenario():
        h = make_harness(private_available=False)  # 仅云候选，便于观察 429 重试
        gateway = h.make_gateway()
        h.cloud_backend.inject("rate_limit", times=2)
        result = await gateway.generate(make_request())
        assert result.provider == "cloud-sim"
        assert h.cloud_backend.call_count == 3
        # 指数退避：基数 2 秒（sleep 注入，不真实等待）
        assert h.sleeps.sleeps == [2.0, 4.0]

    asyncio.run(scenario())


def test_rate_limit_stop_by_count():
    async def scenario():
        h = make_harness(private_available=False)
        gateway = h.make_gateway()
        h.cloud_backend.inject("rate_limit", times=3)
        with pytest.raises(GatewayError) as exc_info:
            await gateway.generate(make_request())
        assert exc_info.value.code.value == "RATE_LIMITED"
        assert h.cloud_backend.call_count == 3  # 按次数停止
        assert h.sleeps.sleeps == [2.0, 4.0]

    asyncio.run(scenario())


def test_bad_json_repair_once_then_stop():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        h.private_backend.inject("bad_json", times=2)  # 修正一次后仍失败
        with pytest.raises(GatewayError) as exc_info:
            await gateway.generate(make_request(output_schema={"type": "object"}))
        assert exc_info.value.code.value == "INVALID_OUTPUT_FORMAT"
        assert h.private_backend.call_count == 2  # 初始 + 修正一次，之后停止

    asyncio.run(scenario())


def test_bad_json_repair_success():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        h.private_backend.inject("bad_json", times=1)
        h.private_backend.default_text = '{"answer": 42}'
        result = await gateway.generate(
            make_request(output_schema={"type": "object", "required": ["answer"]})
        )
        assert result.validated_object == {"answer": 42}
        assert h.private_backend.call_count == 2

    asyncio.run(scenario())


def test_degrade_to_next_candidate_with_reason():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        h.private_backend.inject("server_error", times=99)  # 私网持续 5xx → 重试耗尽
        result = await gateway.generate(make_request())
        assert result.provider == "cloud-sim"  # 同等授权集合内降级
        assert result.degrade_reason is not None and "spark-sim" in result.degrade_reason
        assert h.private_backend.call_count == 3  # 重试上限

    asyncio.run(scenario())


# ---------------------------------------------------------------- 策略与审批边界


def test_policy_deny_confidential_public_project():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway(default_project_privacy="public")
        with pytest.raises(GatewayError) as exc_info:
            await gateway.generate(make_request(privacy=DataLevel.CONFIDENTIAL))
        assert exc_info.value.code.value == "POLICY_DENIED"
        assert h.private_backend.requests == [] and h.cloud_backend.requests == []
        record = h.sink.records[-1]
        assert record.policy_decision == "DENY"
        assert record.egress_target is None  # 零出站

    asyncio.run(scenario())


def test_cloud_without_preauth_requires_approval():
    async def scenario():
        h = make_harness(private_available=False)
        gateway = h.make_gateway(preauthorized=frozenset())  # 无预授权
        with pytest.raises(GatewayError) as exc_info:
            await gateway.generate(make_request())
        assert exc_info.value.code.value == "APPROVAL_REQUIRED"
        assert h.cloud_backend.requests == []  # 审批前零出站

    asyncio.run(scenario())


def test_cloud_with_preauth_allowed():
    async def scenario():
        h = make_harness(private_available=False)
        gateway = h.make_gateway()  # 默认预授权来自注册表（cloud_preauth_digests）
        result = await gateway.generate(make_request())
        assert result.provider == "cloud-sim"
        assert h.cloud_backend.call_count == 1

    asyncio.run(scenario())


# ---------------------------------------------------------------- 工具提案


def test_native_tool_proposal():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        h.private_backend.tool_arguments = '{"city": "北京"}'
        result = await gateway.generate(make_request(tool_schema=TOOL_SCHEMA))
        assert len(result.tool_proposals) == 1
        proposal = result.tool_proposals[0]
        assert proposal.native is True
        assert proposal.name == "get_weather"
        assert proposal.args == {"city": "北京"}
        assert proposal.schema_valid is True

    asyncio.run(scenario())


def test_text_action_proposal_schema_validated():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        h.private_backend.tool_call_reply = False
        h.private_backend.default_text = (
            '根据查询需要：{"name": "get_weather", "args": {"city": "上海"}}'
        )
        result = await gateway.generate(make_request(tool_schema=TOOL_SCHEMA))
        assert len(result.tool_proposals) == 1
        proposal = result.tool_proposals[0]
        assert proposal.native is False  # 文本解析的动作提案
        assert proposal.name == "get_weather"
        assert proposal.args == {"city": "上海"}

    asyncio.run(scenario())


def test_tool_schema_invalid_stop_by_count():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        h.private_backend.tool_arguments = "{}"  # 缺必填 city，修正后仍错
        with pytest.raises(GatewayError) as exc_info:
            await gateway.generate(make_request(tool_schema=TOOL_SCHEMA))
        assert exc_info.value.code.value == "TOOL_SCHEMA_INVALID"
        assert h.private_backend.call_count == 2  # 修正最多一次

    asyncio.run(scenario())


# ---------------------------------------------------------------- 用量与路由日志


def test_missing_price_shows_unknown():
    async def scenario():
        h = make_harness()  # 注册项未配置价格
        gateway = h.make_gateway()
        result = await gateway.generate(make_request())
        assert result.usage.cost is None
        assert result.usage.input_tokens == 11  # 模拟器返回的 usage
        assert result.usage.reasoning_tokens == 3
        assert "未知" in usage_display(result.usage)
        record = h.sink.records[-1]
        assert record.usage is not None and record.usage.cost is None

    asyncio.run(scenario())


def test_priced_provider_cost_recorded():
    async def scenario():
        h = make_harness(
            price=PriceSpec(
                input_price=0.002, output_price=0.006, currency="CNY", version="2026-12"
            )
        )
        gateway = h.make_gateway()
        result = await gateway.generate(make_request())
        assert result.usage.cost == round(11 / 1000 * 0.002 + 7 / 1000 * 0.006, 6)
        assert result.usage.price_version == "2026-12"

    asyncio.run(scenario())


def test_routing_log_shape():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        await gateway.generate(make_request(task_id="t-1", step_id="s-1"))
        assert len(h.sink.records) == 1
        record = h.sink.records[0]
        assert record.request_id == "req-1"
        assert record.mode == "auto"
        assert record.privacy == "public"
        assert record.candidates == ("spark-sim", "cloud-sim")  # 评测分排序
        assert record.chosen_provider == "spark-sim"
        assert record.outcome == "success"
        assert record.error_code is None

    asyncio.run(scenario())


# ---------------------------------------------------------------- 流式


def test_stream_chunks_and_final_usage():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway()
        chunks = [chunk async for chunk in gateway.stream(make_request())]
        assert chunks, "流式应产生块"
        text = "".join(chunk.delta for chunk in chunks)
        assert text == "私网模拟回复"
        last = chunks[-1]
        assert last.usage is not None and last.finish_reason == "stop"
        record = h.sink.records[-1]
        assert record.outcome == "success"
        assert record.egress_target == PRIVATE_DOMAIN

    asyncio.run(scenario())


def test_stream_policy_denied_zero_egress():
    async def scenario():
        h = make_harness()
        gateway = h.make_gateway(default_project_privacy="public")

        async def consume():
            async for _ in gateway.stream(make_request(privacy=DataLevel.CONFIDENTIAL)):
                pass

        with pytest.raises(GatewayError) as exc_info:
            await consume()
        assert exc_info.value.code.value == "POLICY_DENIED"
        assert h.private_backend.requests == [] and h.cloud_backend.requests == []

    asyncio.run(scenario())
