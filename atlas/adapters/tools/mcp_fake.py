"""MCP 假服务（W07 交付物）：进程内模拟已配置服务的工具列表与变化审核。

真实 MCP 连接（拾页知识库）随 W06 专用令牌验证（如实标记）；本模块提供的是
审核门行为：仅从已配置且 allowed 的服务中选择；当前工具列表与已审核基线的
差异（新增/移除）在未审核前，差异工具不可调用（MCP_REVIEW_REQUIRED）。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from atlas.domain.tools import McpServiceSpec, McpToolChange, diff_mcp_tools


def load_mcp_services(path: str | Path) -> list[McpServiceSpec]:
    """从受信配置加载 MCP 服务（JSON；密钥只以文件路径出现）。"""

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    services = data.get("services") if isinstance(data, dict) else None
    if not isinstance(services, list):
        raise ValueError("MCP 配置缺少 services 列表")
    specs: list[McpServiceSpec] = []
    for item in services:
        if not isinstance(item, dict) or "id" not in item or "endpoint" not in item:
            raise ValueError("MCP 配置条目缺少 id/endpoint 必填字段")
        specs.append(
            McpServiceSpec(
                service_id=str(item["id"]),
                transport=str(item.get("transport", "streamable-http")),
                endpoint=str(item["endpoint"]),
                allowed=bool(item.get("allowed", True)),
                baseline_tools=tuple(str(t) for t in item.get("baseline_tools", ())),
                notes=str(item.get("notes", "")),
            )
        )
    return specs


class McpFakeService:
    """MCP 假服务：列表快照 + 基线差异 + 审核门。"""

    def __init__(
        self,
        specs: Sequence[McpServiceSpec],
        live_tools: dict[str, tuple[str, ...]] | None = None,
    ):
        self._specs = {spec.service_id: spec for spec in specs}
        self._live: dict[str, tuple[str, ...]] = dict(
            live_tools or {spec.service_id: spec.baseline_tools for spec in specs}
        )
        self._reviewed: dict[str, tuple[str, ...]] = {
            spec.service_id: spec.baseline_tools for spec in specs
        }

    def specs(self) -> list[McpServiceSpec]:
        return list(self._specs.values())

    def get(self, service_id: str) -> McpServiceSpec | None:
        return self._specs.get(service_id)

    def current_tools(self, service_id: str) -> Sequence[str]:
        spec = self._specs.get(service_id)
        if spec is None or not spec.allowed:
            return ()
        return self._live.get(service_id, ())

    def set_live_tools(self, service_id: str, tools: tuple[str, ...]) -> None:
        """测试/演示用：模拟远端工具列表变化。"""

        self._live[service_id] = tools

    def change(self, service_id: str) -> McpToolChange | None:
        """当前列表与已审核基线的差异；无变化返回 None。"""

        spec = self._specs.get(service_id)
        if spec is None:
            return None
        return diff_mcp_tools(
            service_id, self._reviewed[service_id], self._live.get(service_id, ())
        )

    def list_tools(self, service_id: str) -> tuple[str, ...]:
        """可用工具列表：仅已配置且 allowed 的服务；变化未审核前只暴露基线内工具。"""

        spec = self._specs.get(service_id)
        if spec is None or not spec.allowed:
            return ()
        change = self.change(service_id)
        live = set(self._live.get(service_id, ()))
        if change is not None and change.requires_review:
            # 审核门：新增工具不可用；被移除工具不再可用；基线内保留工具可用
            return tuple(t for t in self._reviewed[service_id] if t in live)
        return tuple(self._live.get(service_id, ()))

    def approve_change(self, service_id: str) -> None:
        """审核动作：基线更新为当前列表（调用方须留审计：谁、何时、差异内容）。"""

        if service_id in self._specs:
            self._reviewed[service_id] = tuple(self._live.get(service_id, ()))
