"""模型网关组装工厂（W04）：注册表 + 适配器 + 用量汇。

组合根（apps/*、脚本）调用本模块；应用层只依赖端口。密钥从注册表指定的
文件路径读取；读取失败返回空密钥——调用将以 401 → PROVIDER_UNAVAILABLE
如实暴露，不在配置或日志中携带明文。
"""

from __future__ import annotations

import os
from pathlib import Path

from atlas.adapters.model_gateway.openai_compat import OpenAICompatibleAdapter
from atlas.adapters.model_gateway.registry import InMemoryRegistry, load_registry
from atlas.adapters.model_gateway.simulator import SimulatedBackend, build_simulated_adapter
from atlas.adapters.model_gateway.usage_sink import FileJsonlUsageSink
from atlas.domain.model_gateway import ProviderSpec


def read_api_key(key_file: str) -> str:
    """读取密钥文件（支持 ~ 展开）；不存在返回空串（不抛异常、不记录明文）。"""

    if not key_file:
        return ""
    path = Path(os.path.expanduser(key_file))
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def build_adapter(
    spec: ProviderSpec, backend: SimulatedBackend | None = None
) -> OpenAICompatibleAdapter:
    """按注册项构造适配器：模拟器注入 MockTransport，真实供应商走默认传输。"""

    model_id = spec.models[0] if spec.models else ""
    if spec.simulated:
        adapter, _ = build_simulated_adapter(
            provider_id=spec.provider_id,
            base_url=spec.base_url,
            model_id=model_id or "sim-model",
            backend=backend,
        )
        return adapter
    return OpenAICompatibleAdapter(
        provider_id=spec.provider_id,
        base_url=spec.base_url,
        api_key=read_api_key(spec.api_key_file),
        probe_model=model_id,
    )


def build_gateway_stack(
    config_path: str | Path | None, routing_log_path: str | Path
) -> tuple[InMemoryRegistry, dict[str, OpenAICompatibleAdapter], FileJsonlUsageSink]:
    """脚本/验收用一站式组装：(注册表, {provider_id: 适配器}, 用量汇)。"""

    specs = load_registry(config_path) if config_path else []
    adapters = {spec.provider_id: build_adapter(spec) for spec in specs}
    sink = FileJsonlUsageSink(routing_log_path)
    return InMemoryRegistry(specs), adapters, sink
