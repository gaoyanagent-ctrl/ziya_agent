"""图版本注册表（M03 / W03；Atlas-02 §3.2 第 6 条）。

检查点保留图版本；升级时旧任务沿用旧图或完成受测迁移。
Worker 按 run.graph_version 查找构建器；未注册版本 → 任务失败
（GRAPH_VERSION_UNSUPPORTED），不做未受测的静默迁移。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

_BUILDERS: dict[str, Callable[..., Any]] = {}


def register(graph_version: str, builder: Callable[..., Any]) -> None:
    _BUILDERS[graph_version] = builder


def get_builder(graph_version: str) -> Callable[..., Any] | None:
    return _BUILDERS.get(graph_version)


def known_versions() -> tuple[str, ...]:
    return tuple(sorted(_BUILDERS))
