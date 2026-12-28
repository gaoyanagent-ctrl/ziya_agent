"""知识服务（W06 应用层）：检索管线、段落回读、笔记确认、记忆生命周期。

检索管线（§M06 冻结）：先按项目和权限过滤，再做关键词检索；最多取 20 条，
按文档版本和段落去重，首轮最多 6 段（model_context 唯一出口——受限段落
绝不进入模型上下文）。生成答案前回读引用和版本：版本不一致时重新获取
或注明变化；无证据时说明无法确认。

笔记：草稿展示来源、标题、正文和标签；客户确认后才创建收件箱条目
（rag=false、inbox=true），返回文档 ID 和版本；同一草稿重复确认幂等
（只创建一条）。首版不自动更新或删除原文（服务不提供原文更新/删除）。

记忆：候选带项目、来源、置信依据、有效期；用户确认后可召回；更正采用
supersedes_id；撤销后立即排除并清除派生缓存；删除时给出保留范围说明
（检查点、备份到期与原始资料的独立保留范围）。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

from atlas.domain.knowledge import (
    FIRST_ROUND_MAX_BLOCKS,
    MAX_SEARCH_HITS,
    BlockReadback,
    InboxNoteReceipt,
    InvalidMemoryTransitionError,
    KnowledgeError,
    KnowledgeHit,
    MemoryRecord,
    MemoryRetentionScope,
    MemoryState,
    NoteDraft,
    SearchOutcome,
    parse_citation,
    valid_memory_transition,
)
from atlas.ports.knowledge import KnowledgeSourcePort, MemoryRepositoryPort


class KnowledgeService:
    def __init__(
        self,
        source: KnowledgeSourcePort,
        memories: MemoryRepositoryPort,
        *,
        clock: Callable[[], datetime] | None = None,
        draft_store: dict[str, NoteDraft] | None = None,
        confirmed_store: dict[str, InboxNoteReceipt] | None = None,
    ):
        self._source = source
        self._memories = memories
        self._clock = clock or (lambda: datetime.now(UTC))
        # 草稿/确认回执存储：API 部署经 app.state 共享（单进程）；单元测试默认进程内
        self._drafts: dict[str, NoteDraft] = draft_store if draft_store is not None else {}
        self._confirmed_notes: dict[str, InboxNoteReceipt] = (
            confirmed_store if confirmed_store is not None else {}
        )
        self._derived_cache: dict[str, list[KnowledgeHit]] = {}
        self._draft_seq = 0

    # -- 检索管线 ------------------------------------------------------------

    async def search(self, *, project_id: str, query: str) -> SearchOutcome:
        """先项目和权限过滤（源负责项目范围），再关键词检索；去重 + 20 条上限。

        派生缓存按 (project, query) 键控；撤销/更正记忆后必须清除（_clear_caches）。
        """

        keyword = query.strip()
        if not keyword:
            raise KnowledgeError("KNOWLEDGE_QUERY_EMPTY", "查询词不能为空")
        cache_key = f"{project_id}:{keyword}"
        hits = self._derived_cache.get(cache_key)
        if hits is None:
            raw = self._source.search(project_id=project_id, query=keyword, limit=MAX_SEARCH_HITS)
            seen: set[tuple[str, str, int]] = set()
            hits = []
            for hit in raw[:MAX_SEARCH_HITS]:
                key = (hit.doc_id, hit.rev, hit.block)
                if key in seen:
                    continue  # 按文档版本和段落去重
                seen.add(key)
                hits.append(hit)
            self._derived_cache[cache_key] = hits
        allowed = [hit for hit in hits if hit.processing_allowed]
        restricted = [hit for hit in hits if not hit.processing_allowed]
        recalled = await self.recallable_memories(project_id)
        return SearchOutcome(
            allowed_hits=allowed,
            restricted=restricted,
            recalled_memories=recalled,
            query=keyword,
            project_id=project_id,
        )

    async def recallable_memories(self, project_id: str) -> list[MemoryRecord]:
        """可召回记忆 = 已确认且未过期（撤销/过期/未确认一律排除）。"""

        now = self._clock()
        records = await self._memories.list_for_project(project_id, state="confirmed", limit=100)
        return [record for record in records if record.is_recallable(now)]

    async def get_memory(self, memory_id: str) -> MemoryRecord | None:
        return await self._memories.get(memory_id)

    async def list_memories(
        self, project_id: str, *, state: str | None = None, limit: int = 20
    ) -> list[MemoryRecord]:
        return await self._memories.list_for_project(project_id, state=state, limit=limit)

    def model_context(self, outcome: SearchOutcome) -> str:
        """首轮模型上下文（唯一出口）：仅允许段落 ≤6 段 + 可召回记忆。"""

        return outcome.model_context()

    # -- 段落回读 ------------------------------------------------------------

    async def read_back(self, citation: str) -> BlockReadback:
        """生成答案前回读引用和版本；无证据时说明无法确认，版本不一致注明变化。"""

        doc_id, rev, _block = parse_citation(citation)  # CitationError → 路由映射 400
        content = self._source.get_block(citation)
        if content is None:
            raise KnowledgeError(
                "KNOWLEDGE_BLOCK_NOT_FOUND", f"无法确认：引用 {citation} 无对应证据"
            )
        if content.rev != rev:
            return BlockReadback(
                citation=citation,
                current_rev=content.rev,
                version_matched=False,
                content=content.content,
                note=f"版本已变化：v{rev} → v{content.rev}（已重新获取最新内容）",
            )
        return BlockReadback(
            citation=content.citation,
            current_rev=content.rev,
            version_matched=True,
            content=content.content,
        )

    # -- 笔记草稿与确认 ------------------------------------------------------

    def create_draft(
        self, *, source: str, title: str, body: str, tags: tuple[str, ...] = ()
    ) -> NoteDraft:
        """草稿展示来源、标题、正文和标签；确认前零写入。"""

        if not title.strip() or not body.strip():
            raise KnowledgeError("NOTE_DRAFT_INVALID", "笔记标题与正文不能为空")
        self._draft_seq += 1
        draft = NoteDraft(
            draft_id=f"draft-{self._draft_seq:03d}",
            source=source,
            title=title,
            body=body,
            tags=tags,
        )
        self._drafts[draft.draft_id] = draft
        return draft

    async def confirm_note(self, draft_id: str) -> InboxNoteReceipt:
        """客户确认后创建收件箱条目（rag=false、inbox=true）；重复确认幂等。"""

        existing = self._confirmed_notes.get(draft_id)
        if existing is not None:
            return existing  # 幂等：只创建一条
        draft = self._drafts.get(draft_id)
        if draft is None:
            raise KnowledgeError("NOTE_DRAFT_NOT_FOUND", f"草稿不存在：{draft_id}")
        receipt = self._source.create_inbox_note(draft)
        self._confirmed_notes[draft_id] = receipt
        return receipt

    # -- 记忆生命周期 --------------------------------------------------------

    async def propose_memory(
        self,
        *,
        project_id: str,
        owner_id: str,
        content: str,
        source_ref: str,
        confidence_basis: str,
        expires_at: datetime | None = None,
    ) -> MemoryRecord:
        if not content.strip():
            raise KnowledgeError("MEMORY_CONTENT_EMPTY", "记忆内容不能为空")
        record = MemoryRecord(
            memory_id=str(uuid4()),
            project_id=project_id,
            owner_id=owner_id,
            content=content,
            source_ref=source_ref,
            confidence_basis=confidence_basis,
            expires_at=expires_at,
        )
        return await self._memories.add(record)

    async def confirm_memory(self, memory_id: str) -> MemoryRecord:
        record = await self._get_or_404(memory_id)
        self._transition(record, MemoryState.CONFIRMED)
        return await self._memories.update(record)

    async def correct_memory(
        self,
        memory_id: str,
        *,
        content: str,
        source_ref: str | None = None,
        confidence_basis: str | None = None,
        expires_at: datetime | None = None,
    ) -> MemoryRecord:
        """更正采用 supersedes_id：旧记忆置 SUPERSEDED，新记忆承载更正内容。"""

        old = await self._get_or_404(memory_id)
        if old.state is MemoryState.REVOKED:
            raise InvalidMemoryTransitionError(f"已撤销的记忆不可更正：{memory_id}")
        if not content.strip():
            raise KnowledgeError("MEMORY_CONTENT_EMPTY", "更正内容不能为空")
        replacement = MemoryRecord(
            memory_id=str(uuid4()),
            project_id=old.project_id,
            owner_id=old.owner_id,
            content=content,
            source_ref=source_ref if source_ref is not None else old.source_ref,
            confidence_basis=confidence_basis
            if confidence_basis is not None
            else old.confidence_basis,
            state=MemoryState.CONFIRMED,  # 更正是用户显式确认动作
            supersedes_id=old.memory_id,
            expires_at=expires_at if expires_at is not None else old.expires_at,
        )
        created = await self._memories.add(replacement)
        self._transition(old, MemoryState.SUPERSEDED)
        await self._memories.update(old)
        self._clear_caches()  # 更正后派生缓存清除
        return created

    async def revoke_memory(self, memory_id: str) -> MemoryRecord:
        """撤销：立即排除（状态迁移）并清除派生缓存（撤销内容不再召回）。"""

        record = await self._get_or_404(memory_id)
        self._transition(record, MemoryState.REVOKED)
        updated = await self._memories.update(record)
        self._clear_caches()
        return updated

    async def delete_memory(self, memory_id: str) -> MemoryRetentionScope:
        """删除：物理删除记忆行，同时给出保留范围说明。"""

        record = await self._get_or_404(memory_id)
        await self._memories.delete(record.memory_id)
        self._clear_caches()
        return MemoryRetentionScope(
            checkpoints="对话/任务检查点独立保留（LangGraph 检查点 schema），不因记忆删除而回滚",
            backup_expiry="数据库备份按备份策略到期清理（W13 定基线）；"
            "删除前的备份中记忆随备份到期消失",
            original_material="原始资料（拾页文档）独立保留：记忆删除不影响原始资料；"
            "首版不自动更新或删除原文",
        )

    async def _get_or_404(self, memory_id: str) -> MemoryRecord:
        record = await self._memories.get(memory_id)
        if record is None:
            raise KnowledgeError("MEMORY_NOT_FOUND", f"记忆不存在：{memory_id}", status=404)
        return record

    def _transition(self, record: MemoryRecord, target: MemoryState) -> None:
        if not valid_memory_transition(record.state, target):
            raise InvalidMemoryTransitionError(f"非法记忆状态迁移：{record.state} → {target}")
        record.state = target
        record.version += 1
        record.updated_at = self._clock()

    def _clear_caches(self) -> None:
        self._derived_cache.clear()


__all__ = ["KnowledgeService", "FIRST_ROUND_MAX_BLOCKS"]
