"""只读工具样例（W07 交付物）：echo / now / text_stats。

三个样例全部：READ_PROJECT（L1）基线效果、egress=false、required_scopes={"read"}、
10s 超时——本地只读、无出站、无写。大结果走 data_ref 的联动随 W10（如实标记）。
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable

from atlas.adapters.tools.registry import InMemoryToolRegistry
from atlas.domain.policy import ActionEffect, RiskLevel
from atlas.domain.tools import RestrictedContext, ToolDescriptor


def _read_only_descriptor(
    name: str, version: str, description: str, input_schema: dict
) -> ToolDescriptor:
    return ToolDescriptor(
        name=name,
        version=version,
        description=description,
        input_schema=input_schema,
        effect=ActionEffect.READ_PROJECT,
        risk=RiskLevel.L1,
        timeout_seconds=10.0,
        egress=False,
        required_scopes=frozenset({"read"}),
    )


StringOnlySchema = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}
EmptySchema = {"type": "object", "properties": {}, "additionalProperties": False}


def build_sample_registry(
    clock: Callable[[], object] | None = None,
) -> InMemoryToolRegistry:
    """构造只读样例注册表；clock 可注入（now 工具测试确定性）。"""

    registry = InMemoryToolRegistry()

    async def echo(args: dict, context: RestrictedContext) -> dict:
        text = str(args["text"])
        return {"echo": text, "length": len(text)}

    async def now(args: dict, context: RestrictedContext) -> dict:
        if clock is not None:
            value = clock()
            return {"now": value.isoformat() if hasattr(value, "isoformat") else str(value)}
        from datetime import UTC, datetime

        return {"now": datetime.now(UTC).isoformat()}

    async def text_stats(args: dict, context: RestrictedContext) -> dict:
        text = str(args["text"])
        cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return {
            "characters": len(text),
            "cjk_characters": cjk,
            "lines": text.count("\n") + 1,
            "sha256_prefix": sha[:18],
        }

    registry.register(
        _read_only_descriptor("sample.echo", "1.0.0", "回显文本并返回长度", StringOnlySchema), echo
    )
    registry.register(
        _read_only_descriptor("sample.now", "1.0.0", "当前时间（UTC）", EmptySchema), now
    )
    registry.register(
        _read_only_descriptor(
            "sample.text_stats", "1.0.0", "文本统计（字符/CJK/行数/摘要）", StringOnlySchema
        ),
        text_stats,
    )
    return registry
