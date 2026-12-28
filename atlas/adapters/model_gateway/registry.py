"""供应商注册表（W04）：从服务端受信配置加载；密钥只以文件路径出现。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from atlas.domain.model_gateway import PriceSpec, ProviderKind, ProviderSpec


def load_registry(path: str | Path) -> list[ProviderSpec]:
    """加载供应商注册表（JSON）；结构样例见 deploy/model-providers.json。"""

    data: Any = json.loads(Path(path).read_text(encoding="utf-8"))
    providers = data.get("providers") if isinstance(data, dict) else None
    if not isinstance(providers, list):
        raise ValueError("供应商注册表缺少 providers 列表")
    specs: list[ProviderSpec] = []
    for item in providers:
        if not isinstance(item, dict) or "id" not in item or "base_url" not in item:
            raise ValueError("供应商注册表条目缺少 id/base_url 必填字段")
        price_raw = item.get("price")
        price = (
            PriceSpec(
                input_price=price_raw.get("input"),
                output_price=price_raw.get("output"),
                currency=price_raw.get("currency"),
                version=price_raw.get("version"),
            )
            if isinstance(price_raw, dict)
            else None
        )
        specs.append(
            ProviderSpec(
                provider_id=str(item["id"]),
                kind=ProviderKind(str(item.get("kind", "cloud"))),
                base_url=str(item["base_url"]),
                models=tuple(str(m) for m in item.get("models", ())),
                api_key_file=str(item.get("api_key_file", "")),
                quality_score=float(item.get("quality_score", 0.0)),
                available=bool(item.get("available", True)),
                price=price,
                simulated=bool(item.get("simulated", False)),
                notes=str(item.get("notes", "")),
            )
        )
    return specs


class InMemoryRegistry:
    """内存注册表：测试与脚本使用。"""

    def __init__(self, specs: list[ProviderSpec]):
        self._specs = list(specs)

    def providers(self) -> list[ProviderSpec]:
        return list(self._specs)

    def get(self, provider_id: str) -> ProviderSpec | None:
        return next((s for s in self._specs if s.provider_id == provider_id), None)
