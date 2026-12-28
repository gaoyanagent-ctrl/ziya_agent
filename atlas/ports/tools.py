"""工具与技能端口（M07 / W07）：ToolPort、技能存储与版本库、MCP 服务注册表。

设计依据 Atlas-02 §M07；决策见 ADR-0008。端口为 Protocol；应用层只依赖本模块。
W05 冻结要求（ADR-0005 后果第 1 条）：工具调用必须产出 ActionProposal 并经
PolicyPort 评估（atlas.ports.policy），实现位于应用层 ToolGateway。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from atlas.domain.tools import (
    McpServiceSpec,
    RestrictedContext,
    SkillContent,
    SkillManifest,
    SkillPin,
    ToolCall,
    ToolDescriptor,
    ToolResult,
)


class ToolPort(Protocol):
    """工具调用端口：接收已批准的 ToolCall 与受限上下文，返回完整输出契约。"""

    async def invoke(self, call: ToolCall, context: RestrictedContext) -> ToolResult: ...


class ToolHandler(Protocol):
    """工具实现（SDK 注册的处理函数）：小结果内联返回，大结果写 data_ref。"""

    async def __call__(self, args: dict, context: RestrictedContext) -> dict: ...


class ToolRegistryPort(Protocol):
    """工具注册表：注册校验（重名/缺 schema/未知风险拒绝）与查询。"""

    def register(self, descriptor: ToolDescriptor, handler: ToolHandler) -> None: ...

    def get(self, name: str, version: str | None = None) -> ToolDescriptor | None: ...

    def handler_of(self, name: str) -> ToolHandler | None:
        """取注册的处理函数；网关执行分发用（W07 扩展，注册校验强制不变）。"""
        ...

    def names(self) -> frozenset[str]: ...

    def descriptors(self) -> list[ToolDescriptor]: ...


class SkillStorePort(Protocol):
    """技能文件存储：skills/<slug>/SKILL.md + manifest.json（内容摘要与 Git 提交记录）。"""

    def list_slugs(self) -> list[str]: ...

    def load(self, slug: str) -> SkillContent | None: ...


class SkillVersionRepositoryPort(Protocol):
    """技能版本库（数据库）：slug + version 唯一；新任务仅加载已审核版本。"""

    async def upsert(self, manifest: SkillManifest) -> None: ...

    async def get_reviewed(self, slug: str) -> SkillManifest | None: ...

    async def get_version(self, slug: str, version: str) -> SkillManifest | None: ...

    async def list_history(self, slug: str) -> list[SkillManifest]: ...

    async def pin_for_task(self, task_id: str, pin: SkillPin) -> None:
        """任务启动时登记固定版本（运行中任务仍用旧摘要的持久化依据）。"""
        ...

    async def get_pin(self, task_id: str) -> SkillPin | None: ...


class McpServiceRegistryPort(Protocol):
    """MCP 服务注册表：仅从已配置且允许的服务中选择；列表/参数变化需审核。"""

    def specs(self) -> list[McpServiceSpec]: ...

    def get(self, service_id: str) -> McpServiceSpec | None: ...

    def current_tools(self, service_id: str) -> Sequence[str]: ...


class SkillResolverPort(Protocol):
    """技能解析端口（版本固定）：固定版本优先，缺失诚实失败；新任务仅已审核版本。"""

    async def resolve(self, slug: str, pin: SkillPin | None = None) -> SkillContent: ...
