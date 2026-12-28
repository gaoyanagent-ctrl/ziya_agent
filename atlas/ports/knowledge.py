"""知识端口（M06 / W09 同期冻结）：search / get_block / get_document /
create_inbox_note（§M06）。另有记忆仓储端口（应用层编排消费）。

实现要求：适配器将结果映射为 doc_id、rev、block、title、excerpt、citation、
processing_allowed；权限元数据缺失时 processing_allowed 保守取 False。
create_inbox_note 默认 rag=false、inbox=true；首版不自动更新或删除原文
（端口不提供原文更新/删除能力）。
"""

from __future__ import annotations

from typing import Protocol

from atlas.domain.knowledge import (
    BlockContent,
    DocumentMeta,
    InboxNoteReceipt,
    KnowledgeHit,
    MemoryRecord,
    NoteDraft,
)


class KnowledgeSourcePort(Protocol):
    """拾页（或合成资料集）知识源端口。"""

    kind: str  # 知识源种类（shiye-mcp / fixture），审计用

    def search(self, *, project_id: str, query: str, limit: int = 20) -> list[KnowledgeHit]:
        """先按项目和权限过滤，再做关键词检索；最多取 20 条。

        返回结果含 processing_allowed 权限元数据（缺失 → False）。
        """
        ...

    def get_block(self, citation: str) -> BlockContent | None:
        """按引用回读段落当前内容与版本；引用不存在 → None。"""
        ...

    def get_document(self, doc_id: str) -> DocumentMeta | None:
        """文档元数据（标题与当前版本）；不存在 → None。"""
        ...

    def create_inbox_note(self, draft: NoteDraft) -> InboxNoteReceipt:
        """客户确认后创建收件箱条目：默认 rag=false、inbox=true，
        返回文档 ID 和版本。禁止自动更新或删除原文。"""
        ...


class MemoryRepositoryPort(Protocol):
    """记忆仓储端口（app.memories）。"""

    async def add(self, record: MemoryRecord) -> MemoryRecord: ...

    async def get(self, memory_id: str) -> MemoryRecord | None: ...

    async def list_for_project(
        self, project_id: str, *, state: str | None = None, limit: int = 20
    ) -> list[MemoryRecord]: ...

    async def update(self, record: MemoryRecord) -> MemoryRecord: ...

    async def delete(self, memory_id: str) -> bool: ...
