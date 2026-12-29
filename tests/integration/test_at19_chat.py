"""AT19 集成测试（W19）：多轮对话真实联调（Worker → w19-chat → 模型网关契约）。

对照验收口径：
- 对话跟进（parent_id 指向根任务）由 Worker 真实执行，第二轮模型请求的
  recent 上下文携带第一轮完整问答（历史经检查点持久化，thread_id=对话根 id）；
- 流式：delta 以 step 事件增量推送（partial=True），最终 answer 事件完整；
- 会话查询端点返回用户/助手消息对（按创建时间排序）；
- conversation_id 校验：不存在 → 404；非 chat 任务 → 400（安全纪律补强）；
- kind 分派：chat → w19-chat；research 仍 w08-research（不误伤）。

真实 PostgreSQL + 真实租约/检查点；模型侧以契约替身注入（chat_gateway_factory），
真实 Spark 流式调用经部署冒烟单独验证（费用门控）。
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
from atlas.domain.model_gateway import StreamChunk
from atlas.graphs.chat import W19_CHAT_GRAPH_VERSION
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD, TEST_DB_URL

pytestmark = pytest.mark.integration

GREETING = "你好，介绍一下你自己"
FOLLOW_UP = "我刚才问了什么？"
ANSWER_1 = "你好，我是 ziya。"
ANSWER_2 = "你刚才让我介绍一下你自己。"


class FakeStreamGateway:
    """流式契约替身：记录请求；两轮各自完整回答（单 delta 块）。"""

    def __init__(self):
        self.requests = []
        self._turn = 0

    async def stream(self, request):
        self.requests.append(request)
        text = ANSWER_1 if self._turn == 0 else ANSWER_2
        self._turn += 1
        yield StreamChunk(
            request_id=request.request_id,
            provider="spark-fake",
            model_id="emerald",
            delta=text,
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
    body = {"kind": "chat", "goal": GREETING, "privacy": "private"}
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
        config=WorkerConfig(worker_id="at19-test"),
        chat_gateway_factory=fake_factory,
    )


def _task_row(engine: Engine, task_id: str):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT status FROM app.tasks WHERE id = :id"), {"id": task_id}
        ).scalar()


def _step_events(engine: Engine, task_id: str) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT payload FROM app.task_events "
                "WHERE task_id = :id AND type = 'step' ORDER BY seq"
            ),
            {"id": task_id},
        ).scalars()
    return [json.loads(row) if isinstance(row, str) else row for row in rows]


class TestAt19ChatMultiturn:
    def test_多轮对话历史经检查点持久化(self, client, seeded_admin, truncate_tables):
        engine = create_engine(TEST_DB_URL)
        csrf = _login(client)
        root_id = _create_task(client, csrf)
        gateway = FakeStreamGateway()
        worker = _make_worker(gateway)

        assert asyncio.run(worker.run_once()) == "succeeded"
        assert _task_row(engine, root_id) == "SUCCEEDED"

        # 跟进消息：conversation_id（契约字段）指向根任务
        follow_id = _create_task(client, csrf, goal=FOLLOW_UP, conversation_id=root_id)
        assert asyncio.run(worker.run_once()) == "succeeded"
        assert _task_row(engine, follow_id) == "SUCCEEDED"

        # 第二轮模型请求携带第一轮完整问答（recent 段）
        assert len(gateway.requests) == 2
        recent = gateway.requests[1].context.recent
        assert recent == (
            {"role": "user", "content": GREETING},
            {"role": "assistant", "content": ANSWER_1},
            {"role": "user", "content": FOLLOW_UP},
        )

        # 流式：delta 事件 + 最终 answer 事件
        first_events = _step_events(engine, root_id)
        assert any(e.get("partial") and e.get("delta") == ANSWER_1 for e in first_events)
        final = next(e for e in first_events if "answer" in e)
        assert final["answer"] == ANSWER_1
        assert final["provider"] == "spark-fake"
        engine.dispose()

    def test_会话查询返回消息对(self, client, seeded_admin, truncate_tables):
        engine = create_engine(TEST_DB_URL)
        csrf = _login(client)
        root_id = _create_task(client, csrf)
        worker = _make_worker(FakeStreamGateway())
        assert asyncio.run(worker.run_once()) == "succeeded"
        follow_id = _create_task(client, csrf, goal=FOLLOW_UP, conversation_id=root_id)
        assert asyncio.run(worker.run_once()) == "succeeded"

        response = client.get("/api/v1/tasks/" + follow_id + "/conversation")
        assert response.status_code == 200
        data = response.json()
        assert data["conversation_id"] == root_id
        roles = [m["role"] for m in data["messages"]]
        assert roles == ["user", "assistant", "user", "assistant"]
        assert data["messages"][0]["content"] == GREETING
        assert data["messages"][1]["content"] == ANSWER_1
        assert data["messages"][2]["content"] == FOLLOW_UP
        assert data["messages"][3]["content"] == ANSWER_2
        engine.dispose()

    def test_kind分派_chat用w19_research不受影响(self, client, seeded_admin, truncate_tables):
        from atlas.adapters.clock import SystemClock
        from atlas.adapters.repositories import (
            SqlOperationRepository,
            SqlRunRepository,
            SqlTaskEventRepository,
            SqlTaskRepository,
        )
        from atlas.application.execution import ExecutionService

        engine = create_engine(TEST_DB_URL)
        csrf = _login(client)
        chat_id = _create_task(client, csrf)
        research_id = _create_task(client, csrf, kind="research", goal="调研分派")
        db = sessionmaker(engine)()
        try:
            execution = ExecutionService(
                tasks=SqlTaskRepository(db),
                runs=SqlRunRepository(db),
                events=SqlTaskEventRepository(db),
                operations=SqlOperationRepository(db),
                clock=SystemClock(),
                db=db,
            )

            async def claim():
                versions = {"chat": W19_CHAT_GRAPH_VERSION, "research": "w08-research"}
                claim_chat = await execution.claim_next(
                    "at19-dispatch", kind_graph_versions=versions
                )
                assert claim_chat is not None and claim_chat.task.id == chat_id
                claim_research = await execution.claim_next(
                    "at19-dispatch", kind_graph_versions=versions
                )
                assert claim_research is not None and claim_research.task.id == research_id
                with engine.connect() as conn:
                    rows = dict(
                        conn.execute(
                            text("SELECT task_id::text, graph_version FROM app.runs"),
                        ).all()
                    )
                assert rows[chat_id] == W19_CHAT_GRAPH_VERSION
                assert rows[research_id] == "w08-research"

            asyncio.run(claim())
        finally:
            db.close()
            engine.dispose()

    def test_conversation_id校验(self, client, seeded_admin, truncate_tables):
        engine = create_engine(TEST_DB_URL)
        csrf = _login(client)
        # 不存在的会话根 → 404
        response = client.post(
            "/api/v1/tasks",
            json={
                "kind": "chat",
                "goal": "跟进",
                "privacy": "private",
                "conversation_id": str(uuid.uuid4()),
            },
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert response.status_code == 404
        assert response.json()["code"] == "PARENT_NOT_FOUND"
        # 非 chat 任务作会话根 → 400
        research_id = _create_task(client, csrf, kind="research", goal="调研任务")
        response = client.post(
            "/api/v1/tasks",
            json={
                "kind": "chat",
                "goal": "跟进",
                "privacy": "private",
                "conversation_id": research_id,
            },
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": str(uuid.uuid4())},
        )
        assert response.status_code == 400
        assert response.json()["code"] == "PARENT_INVALID"
        engine.dispose()
