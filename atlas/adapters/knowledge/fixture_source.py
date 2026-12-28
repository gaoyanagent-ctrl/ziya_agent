"""合成资料集知识源（W06）：AT06 联调与单元/集成测试的可丢弃资料实现。

实现 KnowledgeSourcePort：关键词检索（先项目/权限过滤由服务层裁决，本源只映射
权限元数据）、段落回读、文档元数据、收件箱写入（默认 rag=false、inbox=true）。
支持 bump_version 模拟「修改文档版本」场景；create_inbox_note 记录写入次数，
供「只创建一条 inbox=true、rag=false 的笔记」断言。
"""

from __future__ import annotations

from atlas.adapters.knowledge.fixtures import FixtureMaterial, load_materials
from atlas.domain.knowledge import (
    BlockContent,
    DocumentMeta,
    InboxNoteReceipt,
    KnowledgeHit,
    NoteDraft,
    normalize_rev,
    parse_citation,
)


class FixtureKnowledgeSource:
    kind = "fixture"

    def __init__(self, materials: dict[str, FixtureMaterial] | None = None):
        self._materials = materials or load_materials()
        self.created_notes: list[NoteDraft] = []
        self._note_seq = 0

    @staticmethod
    def _allowed(material: FixtureMaterial) -> bool:
        return material.processing == "allowed"

    def search(self, *, project_id: str, query: str, limit: int = 20) -> list[KnowledgeHit]:
        keyword = query.strip()
        if not keyword:
            return []
        hits: list[KnowledgeHit] = []
        for material in self._materials.values():
            for number, content in sorted(material.blocks.items()):
                if keyword in content or keyword in material.title:
                    hits.append(
                        KnowledgeHit(
                            doc_id=material.doc_id,
                            rev=material.rev,
                            block=number,
                            title=material.title,
                            excerpt=content,
                            processing_allowed=self._allowed(material),
                        )
                    )
        return hits[:limit]

    def get_block(self, citation: str) -> BlockContent | None:
        doc_id, rev, block = parse_citation(citation)
        material = self._materials.get(doc_id)
        if material is None or block not in material.blocks:
            return None
        return BlockContent(
            doc_id=doc_id, rev=material.rev, block=block, content=material.blocks[block]
        )

    def get_document(self, doc_id: str) -> DocumentMeta | None:
        material = self._materials.get(doc_id)
        if material is None:
            return None
        return DocumentMeta(doc_id=doc_id, title=material.title, current_rev=material.rev)

    def create_inbox_note(self, draft: NoteDraft) -> InboxNoteReceipt:
        self._note_seq += 1
        self.created_notes.append(draft)
        return InboxNoteReceipt(doc_id=f"note-{self._note_seq:03d}", rev="v1")

    def bump_version(
        self, doc_id: str, new_rev: str, updates: dict[int, str] | None = None
    ) -> None:
        """模拟修改文档版本：推进 rev，可替换指定段落正文。"""

        material = self._materials.get(doc_id)
        if material is None:
            raise KeyError(f"资料不存在：{doc_id}")
        material.rev = normalize_rev(new_rev)
        if updates:
            material.blocks.update(updates)
