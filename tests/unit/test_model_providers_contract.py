"""供应商契约测试（W04 交付物）。

同一契约套件针对 HTTP 模拟器运行（CI 必过）；真实 Spark 契约测试由
ATLAS_SPARK_CONTRACT=1 门控——验收时本地运行一次并如实标记「真实通过」，
CI 环境无密钥，跳过（不冒充真实验证）。
"""

from __future__ import annotations

import asyncio
import os

import pytest

from atlas.adapters.model_gateway.simulator import SimulatedBackend, build_simulated_adapter
from atlas.domain.model_gateway import GatewayError, GatewayErrorCode

CONTRACT_MODEL = "contract-sim-1"


def sim_adapter(backend: SimulatedBackend | None = None):
    backend = backend or SimulatedBackend(default_text="契约测试回复")
    adapter, bound = build_simulated_adapter(
        provider_id="contract-sim",
        base_url="https://contract-sim.example.invalid",
        model_id=CONTRACT_MODEL,
        backend=backend,
    )
    return adapter, bound


class TestProviderContract:
    """供应商契约：生成 / 流式 / 工具调用 / 错误映射。"""

    def test_generate_returns_text_and_usage(self):
        adapter, backend = sim_adapter()

        async def scenario():
            generation = await adapter.generate(
                model_id=CONTRACT_MODEL,
                messages=[{"role": "user", "content": "你好"}],
                tools=None,
                json_mode=False,
                timeout_seconds=10.0,
                max_tokens=None,
            )
            assert generation.text == "契约测试回复"
            assert generation.raw_usage is not None
            assert generation.finish_reason == "stop"
            assert len(backend.requests) == 1  # 出口被记录（可审计）

        asyncio.run(scenario())

    def test_stream_yields_deltas_and_final_usage(self):
        adapter, _ = sim_adapter()

        async def scenario():
            events = [
                event
                async for event in adapter.stream(
                    model_id=CONTRACT_MODEL,
                    messages=[{"role": "user", "content": "你好"}],
                    tools=None,
                    json_mode=False,
                    timeout_seconds=10.0,
                    max_tokens=None,
                )
            ]
            assert events, "流式应产生事件"
            text = "".join(event.delta for event in events)
            assert text == "契约测试回复"
            final = events[-1]
            assert final.finish_reason == "stop"
            assert final.raw_usage is not None

        asyncio.run(scenario())

    def test_tool_calls_contract(self):
        adapter, _ = sim_adapter()

        async def scenario():
            generation = await adapter.generate(
                model_id=CONTRACT_MODEL,
                messages=[{"role": "user", "content": "调用工具"}],
                tools=[
                    {"name": "get_weather", "description": "天气", "parameters": {"type": "object"}}
                ],
                json_mode=False,
                timeout_seconds=10.0,
                max_tokens=None,
            )
            assert len(generation.tool_calls) == 1
            assert generation.tool_calls[0]["name"] == "get_weather"
            assert isinstance(generation.tool_calls[0]["args"], dict)

        asyncio.run(scenario())

    def test_error_mapping_429_retryable(self):
        backend = SimulatedBackend()
        backend.inject("rate_limit")
        adapter, _ = sim_adapter(backend)

        async def scenario():
            with pytest.raises(GatewayError) as exc_info:
                await adapter.generate(
                    model_id=CONTRACT_MODEL,
                    messages=[{"role": "user", "content": "hi"}],
                    tools=None,
                    json_mode=False,
                    timeout_seconds=10.0,
                    max_tokens=None,
                )
            assert exc_info.value.code is GatewayErrorCode.RATE_LIMITED
            assert exc_info.value.retryable is True

        asyncio.run(scenario())

    def test_error_mapping_500_retryable(self):
        backend = SimulatedBackend()
        backend.inject("server_error")
        adapter, _ = sim_adapter(backend)

        async def scenario():
            with pytest.raises(GatewayError) as exc_info:
                await adapter.generate(
                    model_id=CONTRACT_MODEL,
                    messages=[{"role": "user", "content": "hi"}],
                    tools=None,
                    json_mode=False,
                    timeout_seconds=10.0,
                    max_tokens=None,
                )
            assert exc_info.value.retryable is True

        asyncio.run(scenario())

    def test_error_mapping_401_not_retryable(self):
        backend = SimulatedBackend()
        backend.inject("auth_error")
        adapter, _ = sim_adapter(backend)

        async def scenario():
            with pytest.raises(GatewayError) as exc_info:
                await adapter.generate(
                    model_id=CONTRACT_MODEL,
                    messages=[{"role": "user", "content": "hi"}],
                    tools=None,
                    json_mode=False,
                    timeout_seconds=10.0,
                    max_tokens=None,
                )
            assert exc_info.value.retryable is False  # 鉴权错误重试无意义

        asyncio.run(scenario())


# --------------------------------------------------------------------------
# 真实 Spark 契约（验收时本地运行；CI 跳过并如实标记）
# --------------------------------------------------------------------------

REAL_CONTRACT = os.environ.get("ATLAS_SPARK_CONTRACT") == "1"
KEY_FILE = os.environ.get("ATLAS_SPARK_KEY_FILE", "~/.codex/emerald.key")
BASE_URL = os.environ.get("ATLAS_SPARK_BASE_URL", "https://myllmapi.naturedao.tech")
MODEL_ALIAS = os.environ.get("ATLAS_SPARK_MODEL", "emerald")


@pytest.mark.skipif(
    not REAL_CONTRACT,
    reason="真实 Spark 契约测试需 ATLAS_SPARK_CONTRACT=1（验收运行时执行，CI 无密钥跳过）",
)
def test_real_spark_one_verifiable_call():
    """真实供应商完成一次可核查调用（AT04 通过条件）：回复非空 + usage 可核查。"""

    from atlas.adapters.model_gateway.factory import read_api_key
    from atlas.adapters.model_gateway.openai_compat import OpenAICompatibleAdapter

    key = read_api_key(KEY_FILE)
    assert key, f"Spark 密钥文件缺失：{KEY_FILE}"
    adapter = OpenAICompatibleAdapter(
        provider_id="spark", base_url=BASE_URL, api_key=key, probe_model=MODEL_ALIAS
    )

    async def scenario():
        generation = await adapter.generate(
            model_id=MODEL_ALIAS,
            messages=[{"role": "user", "content": "请只回复四个字：契约测试"}],
            tools=None,
            json_mode=False,
            timeout_seconds=60.0,
            # 推理模型：思维链消耗 token，预算放宽避免 content 为 null（environment.md）
            max_tokens=2048,
        )
        assert generation.text is not None and generation.text.strip(), "真实模型应返回非空回复"
        assert generation.raw_usage is not None, "usage 应可核查"
        assert generation.raw_usage.get("prompt_tokens") is not None
        assert generation.model_id

    asyncio.run(scenario())
