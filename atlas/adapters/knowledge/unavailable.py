"""不可用知识源（W06）：拾页端点/令牌未配置时的诚实回退。

与 W09 UnavailableSandboxExecutor 同一纪律：绝不以合成资料冒充真实知识源，
一律诚实拒绝（KB_SOURCE_UNAVAILABLE），由调用方与用户如实呈现。
"""

from __future__ import annotations

from atlas.domain.knowledge import (
    BlockContent,
    DocumentMeta,
    InboxNoteReceipt,
    KnowledgeError,
    KnowledgeHit,
    NoteDraft,
)


class UnavailableKnowledgeSource:
    kind = "unavailable"

    @staticmethod
    def _reject() -> KnowledgeError:
        return KnowledgeError(
            "KB_SOURCE_UNAVAILABLE",
            "知识源未配置（拾页端点或令牌文件缺失），诚实拒绝；不以合成资料冒充真实数据",
            status=503,
        )

    def search(self, *, project_id: str, query: str, limit: int = 20) -> list[KnowledgeHit]:
        raise self._reject()

    def get_block(self, citation: str) -> BlockContent | None:
        raise self._reject()

    def get_document(self, doc_id: str) -> DocumentMeta | None:
        raise self._reject()

    def create_inbox_note(self, draft: NoteDraft) -> InboxNoteReceipt:
        raise self._reject()
