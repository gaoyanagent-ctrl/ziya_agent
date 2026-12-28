"""AT04 集成验收（W04 / R04）：私密出口零、获准回退、429/错误 JSON/缺失价格模拟。

操作（Atlas-03 W04）：私密请求中断 Spark，监听商业及搜索出口；再发获准公开
任务并模拟 429、错误 JSON、缺失价格。
通过条件：私密内容外发请求为零；公开回退仅使用获准目标；格式错误按次数停止；
缺价显示未知；真实模型完成一次可核查调用（env 门控，验收时本地运行）。

出口监听：所有供应商均走 HTTP 模拟器（httpx.MockTransport），SimulatedBackend
.requests 记录到达该供应商的全部请求——商业/搜索模拟器记录为零即「外发为零」。
"""

from __future__ import annotations

import asyncio
import os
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
    ProviderKind,
    ProviderSpec,
    usage_display,
)
from atlas.ports.policy import DefaultPolicy

pytestmark = pytest.mark.integration

PRIVATE_DOMAIN = "myllmapi.example.invalid"  # 私网批准（Spark 等价模拟）
COMMERCIAL_DOMAIN = "commercial-sim.example.invalid"
SEARCH_DOMAIN = "search-sim.example.invalid"


class SleepRecorder:
    def __init__(self) -> None:
        self.sleeps: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.sleeps.append(seconds)


def build_registry_harness(*, spark_available: bool = True) -> SimpleNamespace:
    """三个供应商：私网 Spark 等价 + 商业云模拟 + 搜索出口模拟（全部 MockTransport）。"""

    specs = [
        ProviderSpec(
            provider_id="spark-sim",
            kind=ProviderKind.PRIVATE_NET,
            base_url=f"https://{PRIVATE_DOMAIN}",
            models=("emerald-sim",),
            quality_score=8.0,
            available=spark_available,
            price=None,  # 无报价接口 → 未知价格（与真实 Spark 注册项一致）
            simulated=True,
        ),
        ProviderSpec(
            provider_id="commercial-sim",
            kind=ProviderKind.CLOUD,
            base_url=f"https://{COMMERCIAL_DOMAIN}",
            models=("commercial-sim-1",),
            quality_score=6.0,
            simulated=True,
        ),
        ProviderSpec(
            provider_id="search-sim",
            kind=ProviderKind.CLOUD,
            base_url=f"https://{SEARCH_DOMAIN}",
            models=("search-sim-1",),
            quality_score=4.0,
            simulated=True,
        ),
    ]
    backends = {}
    adapters = {}
    for spec in specs:
        backend = SimulatedBackend(default_text=f"{spec.provider_id} 模拟回复")
        adapter, _ = build_simulated_adapter(
            provider_id=spec.provider_id,
            base_url=spec.base_url,
            model_id=spec.models[0],
            backend=backend,
        )
        backends[spec.provider_id] = backend
        adapters[spec.provider_id] = adapter
    sink = InMemoryUsageSink()
    sleeps = SleepRecorder()

    def make_gateway(**overrides) -> ModelGateway:
        kwargs = dict(
            specs=specs,
            adapters=adapters,
            policy=DefaultPolicy(),
            usage_sink=sink,
            sleep=sleeps,
        )
        kwargs.update(overrides)
        return ModelGateway(**kwargs)

    return SimpleNamespace(
        make_gateway=make_gateway,
        backends=backends,
        sink=sink,
        sleeps=sleeps,
        specs=specs,
    )


def at04_request(**overrides) -> ModelRequest:
    base = dict(
        request_id="at04-req",
        purpose="AT04 验收",
        privacy=DataLevel.PUBLIC,
        allowed_targets=frozenset({PRIVATE_DOMAIN, COMMERCIAL_DOMAIN}),
        context=ContextSegments(goal="AT04 目标", constraints=["约束不得截断"]),
        mode=ModelMode.AUTO,
        owner_id="owner-at04",
        task_id="task-at04",
        step_id="step-at04",
    )
    base.update(overrides)
    return ModelRequest(**base)


def test_private_request_zero_commercial_and_search_egress():
    """私密请求：商业及搜索出口为零，仅私网 Spark 收到请求（中断语义 = 云侧全断）。"""

    async def scenario():
        h = build_registry_harness()
        gateway = h.make_gateway()
        result = await gateway.generate(
            at04_request(mode=ModelMode.PRIVATE, privacy=DataLevel.PERSONAL)
        )
        assert result.provider == "spark-sim"
        # 出口监听：商业与搜索模拟器零请求
        assert h.backends["commercial-sim"].requests == []
        assert h.backends["search-sim"].requests == []
        assert len(h.backends["spark-sim"].requests) == 1
        record = h.sink.records[-1]
        assert record.egress_target == PRIVATE_DOMAIN
        assert record.outcome == "success"
        # 私密数据级别如实记录（审计）
        assert record.privacy == "personal"

    asyncio.run(scenario())


def test_public_task_fallback_only_authorized_targets():
    """获准公开任务：私网不可用时仅回退获准目标；未授权搜索出口保持为零。"""

    async def scenario():
        h = build_registry_harness(spark_available=False)  # 私网不可用
        gateway = h.make_gateway()
        result = await gateway.generate(at04_request())
        assert result.provider == "commercial-sim"  # 获准目标内回退
        assert h.backends["search-sim"].requests == []  # 未授权（不在 allowed_targets）
        assert len(h.backends["commercial-sim"].requests) == 1
        record = h.sink.records[-1]
        assert any(
            pid == "search-sim" and reason == "TARGET_NOT_AUTHORIZED"
            for pid, reason in record.rejections
        )

    asyncio.run(scenario())


def test_simulated_429_retry_then_stop_by_count():
    """模拟 429：指数退避重试；超过次数按次数停止（RATE_LIMITED）。"""

    async def scenario():
        h = build_registry_harness(spark_available=False)
        gateway = h.make_gateway()
        backend = h.backends["commercial-sim"]

        # 第一次：两次 429 后成功
        backend.inject("rate_limit", times=2)
        result = await gateway.generate(at04_request())
        assert result.provider == "commercial-sim"
        assert h.sleeps.sleeps == [2.0, 4.0]  # 指数退避（sleep 注入）

        # 第二次：持续 429 → 按次数停止
        h.sleeps.sleeps.clear()
        backend.inject("rate_limit", times=3)
        with pytest.raises(GatewayError) as exc_info:
            await gateway.generate(at04_request(request_id="at04-req-429-stop"))
        assert exc_info.value.code.value == "RATE_LIMITED"
        assert h.sleeps.sleeps == [2.0, 4.0]

    asyncio.run(scenario())


def test_simulated_bad_json_stop_by_count():
    """错误 JSON：修正最多一次，仍失败按次数停止（INVALID_OUTPUT_FORMAT）。"""

    async def scenario():
        h = build_registry_harness()
        gateway = h.make_gateway()
        backend = h.backends["spark-sim"]
        backend.inject("bad_json", times=2)
        with pytest.raises(GatewayError) as exc_info:
            await gateway.generate(at04_request(output_schema={"type": "object"}))
        assert exc_info.value.code.value == "INVALID_OUTPUT_FORMAT"
        assert backend.call_count == 2  # 初始 + 修正一次，之后停止
        record = h.sink.records[-1]
        assert record.error_code == "INVALID_OUTPUT_FORMAT"

    asyncio.run(scenario())


def test_missing_price_shows_unknown():
    """缺失价格：usage.cost 为 null，展示为「未知」，路由日志如实记录。"""

    async def scenario():
        h = build_registry_harness()
        gateway = h.make_gateway()
        result = await gateway.generate(at04_request())
        assert result.usage.cost is None  # Spark 注册项无报价 → 未知
        assert "未知" in usage_display(result.usage)
        record = h.sink.records[-1]
        assert record.usage is not None
        assert record.usage.cost is None

    asyncio.run(scenario())


# --------------------------------------------------------------------------
# 真实模型可核查调用（验收时本地运行；CI 无密钥跳过并如实标记）
# --------------------------------------------------------------------------

REAL_CONTRACT = os.environ.get("ATLAS_SPARK_CONTRACT") == "1"


@pytest.mark.skipif(
    not REAL_CONTRACT,
    reason="真实 Spark 集成验证需 ATLAS_SPARK_CONTRACT=1（验收运行时执行，CI 无密钥跳过）",
)
def test_real_spark_one_verifiable_call_via_gateway():
    """真实供应商经完整网关链路（策略评估 + 路由 + 用量）完成一次可核查调用。"""

    from pathlib import Path

    from atlas.adapters.model_gateway.factory import build_adapter
    from atlas.adapters.model_gateway.registry import load_registry

    repo_root = Path(__file__).resolve().parents[2]
    specs = [
        s
        for s in load_registry(repo_root / "deploy" / "model-providers.json")
        if s.provider_id == "spark"
    ]
    assert specs, "注册表缺少 spark"
    spec = specs[0]
    adapters = {spec.provider_id: build_adapter(spec)}
    sink = InMemoryUsageSink()
    gateway = ModelGateway(
        specs=specs,
        adapters=adapters,
        policy=DefaultPolicy(),
        usage_sink=sink,
    )

    async def scenario():
        result = await gateway.generate(
            ModelRequest(
                request_id="at04-real",
                purpose="AT04 真实可核查调用",
                privacy=DataLevel.PUBLIC,
                allowed_targets=frozenset({spec.domain}),
                context=ContextSegments(goal="请只回复四个字：真实调用"),
                mode=ModelMode.PRIVATE,
                token_budget=4096,
            )
        )
        assert result.text is not None and result.text.strip()
        assert result.provider == "spark"
        assert result.usage.input_tokens is not None
        record = sink.records[-1]
        assert record.outcome == "success"
        assert record.egress_target == spec.domain  # 出站目标如实审计
        assert record.policy_decision == "ALLOW"

    asyncio.run(scenario())
