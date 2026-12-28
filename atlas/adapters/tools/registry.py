"""工具注册表（W07 SDK 核心）：注册校验强制 + 描述符/handler 管理。

非法注册（重名/缺 schema/未知风险/非法超时）在 register() 即抛
ToolRegistrationError——AT07「安装同名工具、缺 schema 工具被拒」的落点。
"""

from __future__ import annotations

from atlas.adapters.tools.errors import ToolRegistrationError
from atlas.domain.tools import ToolDescriptor, validate_descriptor
from atlas.ports.tools import ToolHandler


class InMemoryToolRegistry:
    """进程内注册表：W07 样例与测试使用；跨进程注册表随部署工单。"""

    def __init__(self) -> None:
        self._descriptors: dict[str, ToolDescriptor] = {}
        self._handlers: dict[str, ToolHandler] = {}

    def register(self, descriptor: ToolDescriptor, handler: ToolHandler) -> None:
        violations = validate_descriptor(descriptor, existing_names=frozenset(self._descriptors))
        if violations:
            raise ToolRegistrationError(violations, descriptor.name)
        self._descriptors[descriptor.name] = descriptor
        self._handlers[descriptor.name] = handler

    def get(self, name: str, version: str | None = None) -> ToolDescriptor | None:
        """按名称取描述符；指定版本时版本不符返回 None（调用方区分 UNKNOWN_TOOL/
        VERSION_MISMATCH 用 descriptor_of）。"""

        descriptor = self._descriptors.get(name)
        if descriptor is None:
            return None
        if version is not None and descriptor.version != version:
            return None
        return descriptor

    def descriptor_of(self, name: str) -> ToolDescriptor | None:
        return self._descriptors.get(name)

    def handler_of(self, name: str) -> ToolHandler | None:
        return self._handlers.get(name)

    def names(self) -> frozenset[str]:
        return frozenset(self._descriptors)

    def descriptors(self) -> list[ToolDescriptor]:
        return list(self._descriptors.values())
