"""W20 集成测试：对话联网搜索同意接线（task.created public_search → Worker 注入搜索源）。

对照验收口径：
- 对话页勾选「允许本次对话联网搜索」→ 任务带 web.public.read scope →
  task.created 事件记录 public_search=true；Worker 分派 w20-chat 时校验该事件
  并注入搜索源，搜索查询 = 本轮用户消息原文；
- 未勾选（无 scope）→ public_search 不记录；搜索源不注入，模型不获证据；
- 两条路径任务均正常完成（搜索缺席不阻断回答）。

真实 PostgreSQL + 真实租约/检查点；模型侧以契约替身注入（chat_gateway_factory），
搜索侧 monkeypatch AgentSearchSource.search（空结果 → 不触发抓取，无外网依赖）。
"""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from apps.worker.worker import AtlasWorker, WorkerConfig
from atlas.adapters.research.agent_search import AgentSearchSource
from atlas.domain.model_gateway import ModelResult, StreamChunk
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD, TEST_DB_URL

pytestmark = pytest.mark.integration

GOAL = "帮我整理一下今天的新闻"
ANSWER = "好的，这是整理好的新闻。"


class FakeStreamGateway:
    """流式契约替身：记录请求；单轮完整回答。"""

    def __init__(self):
        self.requests = []

    async def stream(self, request):
        self.requests.append(request)
        yield StreamChunk(
            request_id=request.request_id,
            provider="spark-fake",
            model_id="emerald",
            delta=ANSWER,
        )
        yield StreamChunk(
            request_id=request.request_id,
            provider="spark-fake",
            model_id="emerald",
            finish_reason="stop",
        )


def _login(client: TestClient) -> str:
    response = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": "web"},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def _create_task(client: TestClient, csrf: str, **overrides) -> str:
    body = {"kind": "chat", "goal": GOAL, "privacy": "private"}
    body.update(overrides)
    response = client.post(
        "/api/v1/tasks",
        json=body,
        headers={"X-CSRF-Token": csrf, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert response.status_code == 202
    return response.json()["id"]


def _make_worker(gateway) -> AtlasWorker:
    engine = create_engine(TEST_DB_URL)
    factory = sessionmaker(engine)

    async def fake_factory(db, owner_id):
        return gateway, frozenset({"myllmapi.naturedao.tech"})

    return AtlasWorker(
        factory=factory,
        database_url=TEST_DB_URL,
        config=WorkerConfig(worker_id="w20-chat-search-test"),
        chat_gateway_factory=fake_factory,
        # 启用搜索注入分支（search 已 monkeypatch，端点/令牌文件不会被真实使用）
        agent_search_url="http://127.0.0.1:9",
        agent_search_token_file="unused-token-file",
    )


def _task_status(engine: Engine, task_id: str) -> str:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT status FROM app.tasks WHERE id = :id"), {"id": task_id}
        ).scalar()


def _created_payload(engine: Engine, task_id: str) -> dict:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT payload FROM app.task_events "
                "WHERE task_id = :id AND type = 'task.created' ORDER BY seq LIMIT 1"
            ),
            {"id": task_id},
        ).scalar()
    return json.loads(row) if isinstance(row, str) else (row or {})


class TestW20ChatSearchConsent:
    def test_勾选授权后记录同意并以最新消息原文搜索(
        self, client, seeded_admin, truncate_tables, monkeypatch
    ):
        queries: list[str] = []

        async def capture(self, query, *, limit):
            queries.append(query)
            return []  # 空结果：不触发抓取，无外网依赖

        monkeypatch.setattr(AgentSearchSource, "search", capture)
        engine = create_engine(TEST_DB_URL)
        task_id = _create_task(client, _login(client), requested_scopes=["web.public.read"])
        assert _created_payload(engine, task_id).get("public_search") is True

        gateway = FakeStreamGateway()
        worker = _make_worker(gateway)
        assert asyncio.run(worker.run_once()) == "succeeded"
        assert _task_status(engine, task_id) == "SUCCEEDED"

        # 同意生效：搜索被调用，查询 = 用户消息原文
        assert queries == [GOAL]
        # 模型证据段携带联网内容标头（搜索源已注入）
        evidence = gateway.requests[0].context.evidence
        assert any("联网" in item for item in evidence)

    def test_未勾选时不记录同意且不搜索(self, client, seeded_admin, truncate_tables, monkeypatch):
        queries: list[str] = []

        async def capture(self, query, *, limit):
            queries.append(query)
            return []

        monkeypatch.setattr(AgentSearchSource, "search", capture)
        engine = create_engine(TEST_DB_URL)
        task_id = _create_task(client, _login(client))
        assert _created_payload(engine, task_id).get("public_search") is not True

        gateway = FakeStreamGateway()
        worker = _make_worker(gateway)
        assert asyncio.run(worker.run_once()) == "succeeded"
        assert _task_status(engine, task_id) == "SUCCEEDED"

        # 未同意：搜索源不注入，搜索不发生，模型证据段为空
        assert queries == []
        assert gateway.requests[0].context.evidence == ()


RESEARCH_GOAL = "帮我看看北京故宫博物院的参观信息"
RESEARCH_QUERIES = '["北京 故宫博物院 参观", "故宫 开放时间"]'


class FakeRewriteGateway:
    """调研改写网关替身：generate 返回关键词查询 JSON。"""

    def __init__(self, queries_json: str = RESEARCH_QUERIES):
        self.queries_json = queries_json

    async def generate(self, request):
        return ModelResult(
            request_id=request.request_id,
            provider="spark-fake",
            model_id="emerald",
            text=self.queries_json,
            finish_reason="stop",
        )


def _make_research_worker(gateway, *, rewrite: bool) -> AtlasWorker:
    engine = create_engine(TEST_DB_URL)
    factory = sessionmaker(engine)

    async def fake_factory(db, owner_id):
        return gateway, frozenset()

    return AtlasWorker(
        factory=factory,
        database_url=TEST_DB_URL,
        config=WorkerConfig(worker_id="w20-research-rewrite-test", research_query_rewrite=rewrite),
        chat_gateway_factory=fake_factory,
        agent_search_url="http://127.0.0.1:9",
        agent_search_token_file="unused-token-file",
    )


class TestW20ResearchQueryRewrite:
    def test_调研查询改写开关开启时关键词化搜索(
        self, client, seeded_admin, truncate_tables, monkeypatch
    ):
        queries: list[str] = []

        async def capture(self, query, *, limit):
            queries.append(query)
            return []  # 空结果：不触发抓取，无外网依赖

        monkeypatch.setattr(AgentSearchSource, "search", capture)
        engine = create_engine(TEST_DB_URL)
        task_id = _create_task(
            client,
            _login(client),
            kind="research",
            goal=RESEARCH_GOAL,
            privacy="public",
            requested_scopes=["web.public.read"],
        )

        outcome = asyncio.run(_make_research_worker(FakeRewriteGateway(), rewrite=True).run_once())
        # 空结果 → 诚实失败（不生成成功结论），但搜索查询已被关键词化
        assert outcome == "failed:RESEARCH_NO_RESULTS"
        assert queries == ["北京 故宫博物院 参观"]  # 改写首条；调研管道单查询语义
        assert RESEARCH_GOAL not in queries

    def test_调研查询改写开关关闭时保持原始查询(
        self, client, seeded_admin, truncate_tables, monkeypatch
    ):
        queries: list[str] = []

        async def capture(self, query, *, limit):
            queries.append(query)
            return []

        monkeypatch.setattr(AgentSearchSource, "search", capture)
        engine = create_engine(TEST_DB_URL)
        _create_task(
            client,
            _login(client),
            kind="research",
            goal=RESEARCH_GOAL,
            privacy="public",
            requested_scopes=["web.public.read"],
        )

        outcome = asyncio.run(_make_research_worker(FakeRewriteGateway(), rewrite=False).run_once())
        assert outcome == "failed:RESEARCH_NO_RESULTS"
        assert queries == [RESEARCH_GOAL]  # 开关关闭：原始查询直达搜索
