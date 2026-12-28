"""AT06 集成测试（W06 / M06）：知识与记忆真实联调。

对照 Atlas-03 AT06：建立一篇允许处理、一篇禁止处理的材料。查询同一关键词、
修改文档版本、批准保存测试摘要，再撤销一条记忆并重新查询。
通过条件：受限段落未进入任何模型，允许引用可定位，旧版本有提示。
只创建一条 inbox=true、rag=false 的笔记，撤销内容不再召回。

服务层：合成资料集（fixtures/knowledge/）+ 真实 PostgreSQL（SqlMemoryRepository）。
API 层：TestClient 全栈（鉴权/CSRF/幂等/版本纪律/诚实拒绝）。
会话纪律（issue #21 教训）：仓储写后提交（W07 模式）；测试会话一律
with factory() as db 保证关闭，杜绝 idle-in-transaction 持锁。
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from atlas.adapters.knowledge.fixture_source import FixtureKnowledgeSource
from atlas.adapters.knowledge.repository import SqlMemoryRepository
from atlas.application.knowledge import KnowledgeService
from atlas.domain.knowledge import MemoryRecord, MemoryState

pytestmark = pytest.mark.integration

ADMIN_PASSWORD = "atlas-integration-test-password"  # 仅测试使用，非真实凭据


def _factory(engine: Engine):
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def _admin_id(engine: Engine) -> str:
    with engine.connect() as conn:
        row = conn.execute(text("SELECT id FROM app.users WHERE login = 'admin'")).first()
    assert row is not None
    return str(row[0])


def _seed_project(engine: Engine, owner_id: str, name: str) -> str:
    project_id = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app.projects (id, owner_id, name, privacy) "
                "VALUES (:id, :owner, :name, 'private')"
            ),
            {"id": project_id, "owner": owner_id, "name": name},
        )
    return project_id


@contextmanager
def _w06_env(
    engine: Engine, name: str = "w06-项目"
) -> Iterator[tuple[KnowledgeService, FixtureKnowledgeSource, str, str]]:
    """服务层测试环境：合成资料源 + 真实 PostgreSQL 记忆仓储（会话保证关闭）。"""

    with _factory(engine)() as db:
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, name)
        source = FixtureKnowledgeSource()
        service = KnowledgeService(source=source, memories=SqlMemoryRepository(db))
        yield service, source, owner_id, project_id


# -- 服务层：AT06 场景（真实 PostgreSQL） ------------------------------------


def test_at06_allowed_forbidden_same_keyword(engine: Engine, seeded_admin: dict) -> None:
    """同一关键词查询：允许材料命中可定位，禁止材料受限且正文不进模型。"""

    with _w06_env(engine) as (service, source, _owner, project_id):
        outcome = asyncio.run(service.search(project_id=project_id, query="水泵"))
        # 允许材料（atlas-w06-allowed）命中同一关键词且引用可定位
        allowed = [hit for hit in outcome.allowed_hits if hit.doc_id == "atlas-w06-allowed"]
        assert allowed, "允许材料应命中同一关键词"
        for hit in allowed:
            block = source.get_block(hit.citation)
            assert block is not None and block.content == hit.excerpt
        # 禁止材料与权限缺失材料进入受限列表
        restricted_docs = {hit.doc_id for hit in outcome.restricted}
        assert "atlas-w06-forbidden" in restricted_docs
        assert "atlas-w06-unmarked" in restricted_docs
        # 受限段落未进入任何模型
        context = service.model_context(outcome)
        assert "保密报价" not in context and "2400" not in context and "预算上限" not in context
        assert "kb://personal/atlas-w06-allowed/" in context


def test_at06_version_change_prompt(engine: Engine, seeded_admin: dict) -> None:
    """修改文档版本：回读提示版本变化并重新获取最新内容。"""

    with _w06_env(engine) as (service, source, _owner, _project):
        citation = "kb://personal/atlas-w06-allowed/v1/b1"
        first = asyncio.run(service.read_back(citation))
        assert first.version_matched is True
        source.bump_version(
            "atlas-w06-allowed", "v2", updates={1: "水泵更换记录（修订）：验收合格。"}
        )
        second = asyncio.run(service.read_back(citation))
        assert second.version_matched is False
        assert "v1 → v2" in second.note  # 旧版本有提示
        assert "修订" in second.content  # 重新获取最新内容


def test_at06_note_approval_single_inbox_note(engine: Engine, seeded_admin: dict) -> None:
    """批准保存测试摘要：只创建一条 inbox=true、rag=false 的笔记。"""

    with _w06_env(engine) as (service, source, _owner, _project):
        draft = service.create_draft(
            source="AT06 测试摘要", title="W06 联调测试摘要", body="可丢弃测试资料", tags=("at06",)
        )
        assert source.created_notes == []  # 草稿零写入
        receipt = asyncio.run(service.confirm_note(draft.draft_id))
        assert receipt.inbox is True and receipt.rag is False
        assert receipt.doc_id and receipt.rev  # 返回文档 ID 和版本
        again = asyncio.run(service.confirm_note(draft.draft_id))
        assert again == receipt
        assert len(source.created_notes) == 1  # 只创建一条


def test_at06_revoke_memory_and_requery(engine: Engine, seeded_admin: dict) -> None:
    """撤销一条记忆并重新查询：撤销内容不再召回，派生缓存清除。"""

    with _w06_env(engine) as (service, _source, owner_id, project_id):
        record = asyncio.run(
            service.propose_memory(
                project_id=project_id,
                owner_id=owner_id,
                content="水泵保密记忆（AT06 撤销验证）",
                source_ref="kb://personal/atlas-w06-allowed/v1/b1",
                confidence_basis="用户陈述",
            )
        )
        asyncio.run(service.confirm_memory(record.memory_id))
        before = asyncio.run(service.search(project_id=project_id, query="水泵"))
        assert any(mem.memory_id == record.memory_id for mem in before.recalled_memories)
        asyncio.run(service.revoke_memory(record.memory_id))
        after = asyncio.run(service.search(project_id=project_id, query="水泵"))
        assert all(mem.memory_id != record.memory_id for mem in after.recalled_memories)
        assert "水泵保密记忆" not in service.model_context(after)


def test_at06_correction_supersedes_chain(engine: Engine, seeded_admin: dict) -> None:
    """更正采用 supersedes_id：旧记忆 SUPERSEDED，新记忆可召回。"""

    with _w06_env(engine) as (service, _source, owner_id, project_id):
        old = asyncio.run(
            service.propose_memory(
                project_id=project_id,
                owner_id=owner_id,
                content="旧结论",
                source_ref="s",
                confidence_basis="c",
            )
        )
        asyncio.run(service.confirm_memory(old.memory_id))
        new = asyncio.run(service.correct_memory(old.memory_id, content="更正后的结论"))
        fetched_old = asyncio.run(service.get_memory(old.memory_id))
        assert fetched_old is not None and fetched_old.state is MemoryState.SUPERSEDED
        assert new.supersedes_id == old.memory_id
        recalled = asyncio.run(service.recallable_memories(project_id))
        assert [mem.memory_id for mem in recalled] == [new.memory_id]


def test_at06_memory_persistence_roundtrip(engine: Engine, seeded_admin: dict) -> None:
    """SqlMemoryRepository 真实 PostgreSQL 往返 + 清理。"""

    with _factory(engine)() as db:
        repo = SqlMemoryRepository(db)
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, name="w06-持久化")
        memory_id = str(uuid.uuid4())
        record = asyncio.run(
            repo.add(
                MemoryRecord(
                    memory_id=memory_id,
                    project_id=project_id,
                    owner_id=owner_id,
                    content="持久化验证",
                    source_ref="s",
                    confidence_basis="c",
                )
            )
        )
        assert record.state is MemoryState.PROPOSED
        fetched = asyncio.run(repo.get(memory_id))
        assert fetched is not None and fetched.content == "持久化验证"
        listed = asyncio.run(repo.list_for_project(project_id))
        assert any(item.memory_id == memory_id for item in listed)
        deleted = asyncio.run(repo.delete(memory_id))
        assert deleted is True
        assert asyncio.run(repo.get(memory_id)) is None


# -- API 层：鉴权/CSRF/幂等/版本纪律/诚实拒绝 --------------------------------


def _login_csrf(
    client: TestClient, device: str = "w06", login: str = "admin", password: str = ADMIN_PASSWORD
) -> str:
    response = client.post(
        "/api/v1/sessions", json={"login": login, "password": password, "device": device}
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def test_at06_api_auth_and_honest_rejection(client: TestClient, engine: Engine) -> None:
    """未登录 401；知识源未配置 → 503 KB_SOURCE_UNAVAILABLE；越权项目 404。"""

    anonymous = TestClient(client.app)
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, name="w06-api")
    resp = anonymous.post(
        "/api/v1/knowledge/search", json={"project_id": project_id, "query": "水泵"}
    )
    assert resp.status_code == 401
    csrf = _login_csrf(client)
    resp = client.post(
        "/api/v1/knowledge/search",
        json={"project_id": project_id, "query": "水泵"},
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 503
    assert resp.json()["code"] == "KB_SOURCE_UNAVAILABLE"
    resp = client.post(
        "/api/v1/knowledge/search",
        json={"project_id": str(uuid.uuid4()), "query": "水泵"},
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 404


def test_at06_api_memories_crud(client: TestClient, engine: Engine) -> None:
    """记忆 API：列表/确认/撤销/删除（If-Match 版本、CSRF、保留范围说明）。"""

    csrf = _login_csrf(client, device="w06-crud")
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, name="w06-crud")
    with _factory(engine)() as db:
        service = KnowledgeService(
            source=FixtureKnowledgeSource(), memories=SqlMemoryRepository(db)
        )
        record = asyncio.run(
            service.propose_memory(
                project_id=project_id,
                owner_id=owner_id,
                content="API 验证记忆",
                source_ref="s",
                confidence_basis="c",
            )
        )
        memory_id = record.memory_id
    resp = client.get(f"/api/v1/memories?project_id={project_id}", headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 200
    assert any(item["memory_id"] == memory_id for item in resp.json()["items"])
    # 确认（If-Match=1）→ 新版本 2
    resp = client.patch(
        f"/api/v1/memories/{memory_id}",
        json={"action": "confirm"},
        headers={"X-CSRF-Token": csrf, "If-Match": "1"},
    )
    assert resp.status_code == 200
    assert resp.json()["memory"]["version"] == 2
    # 过期版本 → 409
    resp = client.patch(
        f"/api/v1/memories/{memory_id}",
        json={"action": "revoke"},
        headers={"X-CSRF-Token": csrf, "If-Match": "1"},
    )
    assert resp.status_code == 409
    # 撤销（If-Match=2）→ 提示立即排除
    resp = client.patch(
        f"/api/v1/memories/{memory_id}",
        json={"action": "revoke"},
        headers={"X-CSRF-Token": csrf, "If-Match": "2"},
    )
    assert resp.status_code == 200
    assert "撤销生效" in resp.json()["note"]
    # 无 CSRF → 403
    resp = client.delete(f"/api/v1/memories/{memory_id}", headers={"If-Match": "3"})
    assert resp.status_code == 403
    # 删除（If-Match=3）→ 保留范围说明
    resp = client.delete(
        f"/api/v1/memories/{memory_id}",
        headers={"X-CSRF-Token": csrf, "If-Match": "3"},
    )
    assert resp.status_code == 200
    retention = resp.json()["retention"]
    assert (
        retention["checkpoints"] and retention["backup_expiry"] and retention["original_material"]
    )


def test_at06_api_note_confirm_idempotency(client: TestClient, engine: Engine) -> None:
    """笔记确认：草稿零写入；缺 Idempotency-Key → 400；源不可用 → 503 且无幂等记录。"""

    csrf = _login_csrf(client, device="w06-notes")
    draft_resp = client.post(
        "/api/v1/knowledge/notes",
        json={"source": "AT06", "title": "测试摘要", "body": "可丢弃", "tags": []},
        headers={"X-CSRF-Token": csrf},
    )
    assert draft_resp.status_code == 200
    assert draft_resp.json()["written"] is False
    draft_id = draft_resp.json()["draft_id"]
    resp = client.post(
        "/api/v1/knowledge/notes/confirm",
        json={"draft_id": draft_id},
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    resp = client.post(
        "/api/v1/knowledge/notes/confirm",
        json={"draft_id": draft_id},
        headers={"X-CSRF-Token": csrf, "Idempotency-Key": "w06-key-1"},
    )
    assert resp.status_code == 503
    with engine.connect() as conn:
        count = conn.execute(
            text(
                "SELECT COUNT(*) FROM app.idempotency_keys "
                "WHERE route = 'POST /knowledge/notes/confirm'"
            )
        ).scalar_one()
    assert count == 0  # 失败不留幂等记录


def test_at06_api_source_lookup(
    client: TestClient, engine: Engine, admin_password_hash: str
) -> None:
    """引用详情（鉴权）：本人来源 200，他人来源 404（不泄露存在性）。"""

    csrf = _login_csrf(client, device="w06-src")
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, name="w06-src")
    source_id = str(uuid.uuid4())
    other_user_id = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app.sources "
                "(id, owner_id, project_id, locator, rev, block, excerpt_ref) "
                "VALUES (:id, :owner, :project, "
                "'kb://personal/atlas-w06-allowed/v1/b1', '1', 1, 'ref')"
            ),
            {"id": source_id, "owner": owner_id, "project": project_id},
        )
        conn.execute(
            text(
                "INSERT INTO app.users (id, login, password_hash, is_admin) "
                "VALUES (:id, :login, :hash, false)"
            ),
            {"id": other_user_id, "login": "w06-other", "hash": admin_password_hash},
        )
    resp = client.get(f"/api/v1/sources/{source_id}", headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 200
    assert resp.json()["locator"] == "kb://personal/atlas-w06-allowed/v1/b1"
    other = TestClient(client.app)
    other_csrf = _login_csrf(other, device="w06-src-other", login="w06-other")
    resp = other.get(f"/api/v1/sources/{source_id}", headers={"X-CSRF-Token": other_csrf})
    assert resp.status_code == 404
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM app.sources WHERE id = :id"), {"id": source_id})
        conn.execute(text("DELETE FROM app.users WHERE id = :id"), {"id": other_user_id})
