"""模型网关端口（M04 / W04）：ModelPort、供应商适配器、用量汇与注册表。

设计依据 Atlas-02 §M04；决策见 ADR-0007。端口为 Protocol；应用层只依赖本模块。
W05 冻结要求：所有模型出站必须经 PolicyPort 评估（atlas.ports.policy）。
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Protocol

from atlas.domain.model_gateway import (
    CapabilityProbeRecord,
    ModelCapability,
    ModelRequest,
    ModelResult,
    ProviderSpec,
    RoutingLogRecord,
    StreamChunk,
)


class ModelPort(Protocol):
    """模型网关端口：generate 与 stream（Atlas-02 §M04）。"""

    async def generate(self, request: ModelRequest) -> ModelResult: ...

    def stream(self, request: ModelRequest) -> AsyncIterator[StreamChunk]: ...


@dataclass(frozen=True)
class ProviderGeneration:
    """适配器层原始生成结果（协议细节尚未映射为领域契约）。"""

    text: str | None
    tool_calls: tuple[dict, ...]  # [{"id", "name", "args"}]
    raw_usage: dict | None
    finish_reason: str
    model_id: str


@dataclass(frozen=True)
class ProviderStreamEvent:
    """适配器层流式事件：delta / 工具调用片段 / 末块 usage。"""

    delta: str = ""
    tool_call: dict | None = None
    raw_usage: dict | None = None
    finish_reason: str = ""
    model_id: str = ""


class ProviderAdapter(Protocol):
    """供应商 HTTP 适配器（OpenAI 兼容 wire 协议；模拟器与真实服务共用适配代码）。

    extra_instructions 用于格式修正重试（最多一次，Atlas-02 §M04）。
    """

    @property
    def provider_id(self) -> str: ...

    async def probe(
        self, capabilities: Sequence[ModelCapability]
    ) -> list[CapabilityProbeRecord]: ...

    async def generate(
        self,
        *,
        model_id: str,
        messages: Sequence[dict],
        tools: Sequence[dict] | None,
        json_mode: bool,
        timeout_seconds: float,
        max_tokens: int | None,
        extra_instructions: str = "",
    ) -> ProviderGeneration: ...

    def stream(
        self,
        *,
        model_id: str,
        messages: Sequence[dict],
        tools: Sequence[dict] | None,
        json_mode: bool,
        timeout_seconds: float,
        max_tokens: int | None,
    ) -> AsyncIterator[ProviderStreamEvent]: ...


class UsageSink(Protocol):
    """用量/路由日志汇：按请求落盘（W04 为 JSONL；数据库表随可观测性工单）。"""

    async def record(self, record: RoutingLogRecord) -> None: ...


class ProviderRegistry(Protocol):
    """供应商注册表：模型地址来自服务端受信配置（Atlas-02 §M04）。"""

    def providers(self) -> list[ProviderSpec]: ...

    def get(self, provider_id: str) -> ProviderSpec | None: ...
