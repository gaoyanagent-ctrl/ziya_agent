"""知识与记忆单元测试（W06 / M06）：引用解析、检索管线、模型上下文纪律、
笔记确认幂等、记忆生命周期（确认/更正/撤销/删除/有效期）。

对照 §M06 冻结口径与 AT06 通过条件：受限段落未进入任何模型、允许引用可定位、
旧版本有提示、只创建一条 inbox=true rag=false 笔记、撤销内容不再召回。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from atlas.adapters.knowledge.fixture_source import FixtureKnowledgeSource
from atlas.adapters.knowledge.shiye_mcp import KnowledgeSourceError, read_token
from atlas.adapters.knowledge.unavailable import UnavailableKnowledgeSource
from atlas.application.knowledge import KnowledgeService
from atlas.domain.knowledge import (
    FIRST_ROUND_MAX_BLOCKS,
    MAX_SEARCH_HITS,
    CitationError,
    InboxNoteReceipt,
    InvalidMemoryTransitionError,
    KnowledgeError,
    KnowledgeHit,
    MemoryRecord,
    MemoryState,
    NoteDraft,
    format_citation,
    parse_citation,
    valid_memory_transition,
)


class InMemoryMemoryRepository:
    """记忆仓储替身（单元测试）：dict 存储 + 版本号语义。"""

    def __init__(self) -> None:
        self.store: dict[str, MemoryRecord] = {}

    async def add(self, record: MemoryRecord) -> MemoryRecord:
        self.store[record.memory_id] = record
        return record

    async def get(self, memory_id: str) -> MemoryRecord | None:
        return self.store.get(memory_id)

    async def list_for_project(
        self, project_id: str, *, state: str | None = None, limit: int = 20
    ) -> list[MemoryRecord]:
        records = [r for r in self.store.values() if r.project_id == project_id]
        if state:
            records = [r for r in records if str(r.state) == state]
        return sorted(records, key=lambda r: r.memory_id)[:limit]

    async def update(self, record: MemoryRecord) -> MemoryRecord:
        self.store[record.memory_id] = record
        return record

    async def delete(self, memory_id: str) -> bool:
        return self.store.pop(memory_id, None) is not None


def _service() -> tuple[KnowledgeService, FixtureKnowledgeSource, InMemoryMemoryRepository]:
    source = FixtureKnowledgeSource()
    repo = InMemoryMemoryRepository()
    return KnowledgeService(source=source, memories=repo), source, repo


# -- 引用解析 ----------------------------------------------------------------


def test_citation_format_and_parse_roundtrip() -> None:
    citation = format_citation("doc-1", "v3", 7)
    assert citation == "kb://personal/doc-1/v3/b7"
    # 内部版本号一律裸格式（v 前缀由引用格式固定携带）
    assert parse_citation(citation) == ("doc-1", "3", 7)
    assert format_citation("doc-1", "3", 7) == citation  # 裸版本号同样正确


def test_citation_invalid_rejected() -> None:
    for bad in [
        "",
        "http://example.com",
        "kb://other/doc/v1/b1",
        "kb://personal/doc/v1",
        "kb://personal//v1/b1",
    ]:
        with pytest.raises(CitationError):
            parse_citation(bad)
    with pytest.raises(CitationError):
        format_citation("", "v1", 0)
    with pytest.raises(CitationError):
        format_citation("doc", "v1", -1)


# -- 检索管线 ----------------------------------------------------------------


def test_same_keyword_allowed_and_forbidden_split() -> None:
    service, source, _repo = _service()
    outcome = asyncio.run(service.search(project_id="p1", query="水泵"))
    allowed_docs = {hit.doc_id for hit in outcome.allowed_hits}
    restricted_docs = {hit.doc_id for hit in outcome.restricted}
    assert "atlas-w06-allowed" in allowed_docs
    assert "atlas-w06-forbidden" in restricted_docs  # 禁止处理 → 受限
    assert "atlas-w06-unmarked" in restricted_docs  # 权限缺失 → 保守受限
    assert not allowed_docs & restricted_docs
    # 受限命中不含正文（excerpt 遮蔽在路由层；服务层保留原文供有权展示裁决）
    assert all(hit.processing_allowed for hit in outcome.allowed_hits)


def test_model_context_excludes_forbidden_and_caps_blocks() -> None:
    service, _source, _repo = _service()
    outcome = asyncio.run(service.search(project_id="p1", query="水泵"))
    context = service.model_context(outcome)
    # 受限段落内容绝不进入模型上下文
    assert "保密报价" not in context
    assert "2400 元" not in context
    assert "预算上限" not in context
    # 允许段落可进入且带引用
    assert "kb://personal/atlas-w06-allowed/" in context
    assert "水泵更换记录" in context
    # 首轮最多 6 段
    allowed_count = len([hit for hit in outcome.allowed_hits if hit.processing_allowed])
    context_blocks = context.count("kb://personal/")
    assert context_blocks == min(allowed_count, FIRST_ROUND_MAX_BLOCKS)


def test_search_dedupes_and_caps_hits() -> None:
    class NoisySource(FixtureKnowledgeSource):
        def search(self, *, project_id: str, query: str, limit: int = 20) -> list[KnowledgeHit]:
            base = super().search(project_id=project_id, query=query, limit=limit)
            # 重复命中（同文档版本段落）+ 超限噪声
            return (
                base * 3
                + [
                    KnowledgeHit(
                        doc_id=f"noise-{i}",
                        rev="v1",
                        block=1,
                        title="t",
                        excerpt="水泵",
                        processing_allowed=True,
                    )
                    for i in range(30)
                ]
            )[: MAX_SEARCH_HITS + 40]

    source = NoisySource()
    service = KnowledgeService(source=source, memories=InMemoryMemoryRepository())
    outcome = asyncio.run(service.search(project_id="p1", query="水泵"))
    total = len(outcome.allowed_hits) + len(outcome.restricted)
    assert total <= MAX_SEARCH_HITS
    keys = [(hit.doc_id, hit.rev, hit.block) for hit in outcome.allowed_hits + outcome.restricted]
    assert len(keys) == len(set(keys))  # 按文档版本和段落去重


def test_empty_query_rejected() -> None:
    service, _source, _repo = _service()
    with pytest.raises(KnowledgeError) as exc_info:
        asyncio.run(service.search(project_id="p1", query="   "))
    assert exc_info.value.code == "KNOWLEDGE_QUERY_EMPTY"


# -- 段落回读 ----------------------------------------------------------------


def test_read_back_version_match_and_change() -> None:
    service, source, _repo = _service()
    citation = "kb://personal/atlas-w06-allowed/v1/b1"
    readback = asyncio.run(service.read_back(citation))
    assert readback.version_matched is True
    assert "水泵更换记录" in readback.content
    # 修改文档版本 → 回读注明变化并重新获取最新内容
    source.bump_version(
        "atlas-w06-allowed", "v2", updates={1: "水泵更换记录（修订版）：验收合格。"}
    )
    readback_v2 = asyncio.run(service.read_back(citation))
    assert readback_v2.version_matched is False
    assert "v1 → v2" in readback_v2.note
    assert "修订版" in readback_v2.content


def test_read_back_missing_evidence_honest() -> None:
    service, _source, _repo = _service()
    with pytest.raises(KnowledgeError) as exc_info:
        asyncio.run(service.read_back("kb://personal/no-such-doc/v1/b1"))
    assert exc_info.value.code == "KNOWLEDGE_BLOCK_NOT_FOUND"
    assert "无法确认" in exc_info.value.message


# -- 笔记草稿与确认 ----------------------------------------------------------


def test_note_draft_then_confirm_creates_exactly_one_inbox_note() -> None:
    service, source, _repo = _service()
    draft = service.create_draft(
        source="AT06 测试摘要", title="测试摘要", body="可丢弃测试资料", tags=("w06",)
    )
    assert source.created_notes == []  # 草稿阶段零写入
    receipt = asyncio.run(service.confirm_note(draft.draft_id))
    assert receipt.rag is False and receipt.inbox is True
    assert receipt.doc_id and receipt.rev
    # 重复确认幂等：只创建一条
    receipt_again = asyncio.run(service.confirm_note(draft.draft_id))
    assert receipt_again == receipt
    assert len(source.created_notes) == 1


def test_note_confirm_unknown_draft_rejected() -> None:
    service, _source, _repo = _service()
    with pytest.raises(KnowledgeError) as exc_info:
        asyncio.run(service.confirm_note("draft-999"))
    assert exc_info.value.code == "NOTE_DRAFT_NOT_FOUND"


def test_note_draft_empty_rejected() -> None:
    service, _source, _repo = _service()
    with pytest.raises(KnowledgeError):
        service.create_draft(source="s", title="  ", body="正文")


# -- 记忆生命周期 ------------------------------------------------------------


def test_memory_propose_confirm_recall() -> None:
    service, _source, repo = _service()
    record = asyncio.run(
        service.propose_memory(
            project_id="p1",
            owner_id="u1",
            content="水泵型号 XW-150",
            source_ref="kb://personal/atlas-w06-allowed/v1/b1",
            confidence_basis="用户陈述",
        )
    )
    assert record.state is MemoryState.PROPOSED
    # 候选不可召回
    assert asyncio.run(service.recallable_memories("p1")) == []
    confirmed = asyncio.run(service.confirm_memory(record.memory_id))
    assert confirmed.state is MemoryState.CONFIRMED
    assert confirmed.version == 2
    recalled = asyncio.run(service.recallable_memories("p1"))
    assert [mem.memory_id for mem in recalled] == [record.memory_id]


def test_memory_expired_not_recalled() -> None:
    service, _source, _repo = _service()
    past = datetime.now(UTC) - timedelta(days=1)
    record = asyncio.run(
        service.propose_memory(
            project_id="p1",
            owner_id="u1",
            content="过期记忆",
            source_ref="s",
            confidence_basis="c",
            expires_at=past,
        )
    )
    asyncio.run(service.confirm_memory(record.memory_id))
    assert asyncio.run(service.recallable_memories("p1")) == []


def test_memory_correction_supersedes() -> None:
    service, _source, repo = _service()
    old = asyncio.run(
        service.propose_memory(
            project_id="p1", owner_id="u1", content="旧结论", source_ref="s", confidence_basis="c"
        )
    )
    asyncio.run(service.confirm_memory(old.memory_id))
    new = asyncio.run(service.correct_memory(old.memory_id, content="更正后的结论"))
    assert new.state is MemoryState.CONFIRMED
    assert new.supersedes_id == old.memory_id
    stored_old = asyncio.run(repo.get(old.memory_id))
    assert stored_old is not None and stored_old.state is MemoryState.SUPERSEDED
    recalled = asyncio.run(service.recallable_memories("p1"))
    assert [mem.memory_id for mem in recalled] == [new.memory_id]


def test_memory_revoke_excludes_and_clears_cache() -> None:
    service, _source, _repo = _service()
    record = asyncio.run(
        service.propose_memory(
            project_id="p1",
            owner_id="u1",
            content="水泵保密信息",
            source_ref="s",
            confidence_basis="c",
        )
    )
    asyncio.run(service.confirm_memory(record.memory_id))
    first = asyncio.run(service.search(project_id="p1", query="水泵"))
    assert any(mem.memory_id == record.memory_id for mem in first.recalled_memories)
    # 派生缓存存在（第二次检索走缓存）
    revoked = asyncio.run(service.revoke_memory(record.memory_id))
    assert revoked.state is MemoryState.REVOKED
    second = asyncio.run(service.search(project_id="p1", query="水泵"))
    assert all(mem.memory_id != record.memory_id for mem in second.recalled_memories)
    # 撤销后不可再变更（终态）
    with pytest.raises(InvalidMemoryTransitionError):
        asyncio.run(service.confirm_memory(record.memory_id))
    with pytest.raises(InvalidMemoryTransitionError):
        asyncio.run(service.correct_memory(record.memory_id, content="x"))


def test_memory_delete_returns_retention_scope() -> None:
    service, _source, repo = _service()
    record = asyncio.run(
        service.propose_memory(
            project_id="p1", owner_id="u1", content="待删除", source_ref="s", confidence_basis="c"
        )
    )
    retention = asyncio.run(service.delete_memory(record.memory_id))
    assert retention.checkpoints and retention.backup_expiry and retention.original_material
    assert asyncio.run(repo.get(record.memory_id)) is None


def test_memory_invalid_transitions() -> None:
    assert valid_memory_transition(MemoryState.PROPOSED, MemoryState.CONFIRMED)
    assert valid_memory_transition(MemoryState.CONFIRMED, MemoryState.REVOKED)
    assert valid_memory_transition(MemoryState.CONFIRMED, MemoryState.SUPERSEDED)
    assert not valid_memory_transition(MemoryState.REVOKED, MemoryState.CONFIRMED)
    assert not valid_memory_transition(MemoryState.SUPERSEDED, MemoryState.CONFIRMED)
    assert not valid_memory_transition(MemoryState.PROPOSED, MemoryState.SUPERSEDED)


def test_memory_not_found() -> None:
    service, _source, _repo = _service()
    with pytest.raises(KnowledgeError) as exc_info:
        asyncio.run(service.confirm_memory("no-such"))
    assert exc_info.value.code == "MEMORY_NOT_FOUND"
    assert exc_info.value.status == 404


# -- 诚实拒绝与适配器映射 ----------------------------------------------------


def test_unavailable_source_honest_rejection() -> None:
    unavailable = UnavailableKnowledgeSource()
    with pytest.raises(KnowledgeError) as exc_info:
        unavailable.search(project_id="p1", query="x")
    assert exc_info.value.code == "KB_SOURCE_UNAVAILABLE"
    assert exc_info.value.status == 503
    with pytest.raises(KnowledgeError):
        unavailable.create_inbox_note(NoteDraft(draft_id="d1", source="s", title="t", body="b"))


def test_shiye_mapping_conservative_processing(tmp_path) -> None:
    from atlas.adapters.knowledge.shiye_mcp import ShiyeMcpSource

    token_file = tmp_path / "kb-token.txt"
    token_file.write_text("Bearer test-token-value-123456\n", encoding="utf-8")

    calls: list[tuple[str, dict]] = []

    def fake_transport(method: str, params: dict, token: str):
        calls.append((method, params))
        assert token == "test-token-value-123456"
        name = params["name"]
        if name == "kb_search":
            payload = {
                "items": [
                    {
                        "doc_id": "d1",
                        "rev": "v2",
                        "block": 3,
                        "title": "T",
                        "excerpt": "E",
                        "processing_allowed": True,
                    },
                    {
                        "doc_id": "d2",
                        "rev": "v1",
                        "block": 1,
                        "title": "T2",
                        "excerpt": "E2",
                    },  # 无权限元数据
                ]
            }
        elif name == "kb_create_note":
            payload = {"doc_id": "note-9", "rev": "v1"}
        elif name == "kb_get_block":
            payload = {"content": "段落内容", "rev": "v2"}
        else:
            payload = {}
        import json

        body = json.dumps({"result": {"content": [{"type": "text", "text": json.dumps(payload)}]}})
        return 200, body, {}

    source = ShiyeMcpSource(
        endpoint="https://example.invalid/mcp", token_file=str(token_file), transport=fake_transport
    )
    hits = source.search(project_id="p1", query="水泵")
    assert hits[0].processing_allowed is True
    assert hits[1].processing_allowed is False  # 权限元数据缺失 → 保守 False
    block = source.get_block("kb://personal/d1/v2/b3")
    assert block is not None and block.content == "段落内容"
    receipt = source.create_inbox_note(NoteDraft(draft_id="d1", source="s", title="t", body="b"))
    assert isinstance(receipt, InboxNoteReceipt)
    create_call = [c for c in calls if c[1].get("name") == "kb_create_note"][0]
    assert create_call[1]["arguments"]["inbox"] is True
    assert create_call[1]["arguments"]["rag"] is False


def test_shiye_http_error_honest(tmp_path) -> None:
    from atlas.adapters.knowledge.shiye_mcp import ShiyeMcpSource

    token_file = tmp_path / "kb-token.txt"
    token_file.write_text("kb_plain_token_value_123\n", encoding="utf-8")

    def failing_transport(method: str, params: dict, token: str):
        return 503, "", {}

    source = ShiyeMcpSource(
        endpoint="https://example.invalid/mcp",
        token_file=str(token_file),
        transport=failing_transport,
    )
    with pytest.raises(KnowledgeSourceError):
        source.search(project_id="p1", query="x")


def test_read_token_variants(tmp_path) -> None:
    bearer_file = tmp_path / "config.toml"
    bearer_file.write_text(
        'http_headers = { Authorization = "Bearer abc123-token" }\n', encoding="utf-8"
    )
    assert read_token(str(bearer_file)) == "abc123-token"
    plain_file = tmp_path / "token.txt"
    plain_file.write_text("kb_plain_token_value\n", encoding="utf-8")
    assert read_token(str(plain_file)) == "kb_plain_token_value"
    missing = tmp_path / "nope.txt"
    with pytest.raises(KnowledgeError) as exc_info:
        read_token(str(missing))
    assert exc_info.value.code == "KB_TOKEN_FILE_MISSING"
