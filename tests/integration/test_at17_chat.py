"""AT17 集成测试（W17）：对话任务真实联调（Worker → 对话图 → 模型网关契约）。

对照验收口径：
- 对话任务不再永远排队：Worker 领取 → w17-chat 图 → 网关契约调用 → SUCCEEDED；
- 回答以 step 事件回写（SSE 可推送），事件含 answer/provider/model；
- kind 分派：chat → w17-chat；其余 kind 仍走主图 w03-1（不误伤）；
- 网关缺失时诚实失败（MODEL_GATEWAY_UNAVAILABLE），不虚构回答；
- 网关异常 → 任务失败 MODEL_CALL_FAILED，错误细节不泄漏。

真实 PostgreSQL（迁移 0011）+ 真实租约/检查点；模型侧以契约替身注入
（chat_gateway_factory），真实 Spark 调用经部署冒烟单独验证（费用门控）。
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from apps.worker.worker import AtlasWorker, WorkerConfig
from atlas.domain.model_gateway import ModelResult
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD, TEST_DB_URL

pytestmark = pytest.mark.integration


class FakeGateway:
    def __init__(self, *, text: str = "你好，我是 ziya。", error: Exception | None = None):
        self.text = text
        self.error = error

    async def generate(self, request):
        if self.error is not None:
            raise self.error
        return ModelResult(
            request_id=request.request_id,
            provider="spark-fake",
            model_id="emerald",
            text=self.text,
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
    body = {"kind": "chat", "goal": "你好", "privacy": "private"}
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

    worker = AtlasWorker(
        factory=factory,
        database_url=TEST_DB_URL,
        config=WorkerConfig(worker_id="at17-test"),
        chat_gateway_factory=fake_factory,
    )
    return worker


def _task_row(engine: Engine, task_id: str):
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT status FROM app.tasks WHERE id = :id"), {"id": task_id}
        ).scalar()
    return row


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


class TestAt17Chat:
    def test_对话任务不再排队而是真实执行(self, client, seeded_admin, truncate_tables):
        engine = create_engine(TEST_DB_URL)
        csrf = _login(client)
        task_id = _create_task(client, csrf)
        worker = _make_worker(FakeGateway())
        outcome = pytest.importorskip("asyncio").run(worker.run_once())
        assert outcome == "succeeded"
        assert _task_row(engine, task_id) == "SUCCEEDED"
        events = _step_events(engine, task_id)
        assert events, "应有 step 事件回写回答"
        answer_event = next(event for event in events if event.get("answer"))
        assert answer_event["answer"] == "你好，我是 ziya。"
        assert answer_event["provider"] == "spark-fake"
        engine.dispose()

    def test_kind分派_chat用w17其余仍主图(self, client, seeded_admin, truncate_tables):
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
        chat_id = _create_task(client, csrf, goal="聊天分派")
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
            import asyncio

            async def claim():
                claim_chat = await execution.claim_next(
                    "at17-dispatch", kind_graph_versions={"chat": "w17-chat"}
                )
                assert claim_chat is not None and claim_chat.task.id == chat_id
                with engine.connect() as conn:
                    version = conn.execute(
                        text("SELECT graph_version FROM app.runs WHERE task_id = :id"),
                        {"id": chat_id},
                    ).scalar()
                assert version == "w17-chat"
                claim_research = await execution.claim_next(
                    "at17-dispatch", kind_graph_versions={"chat": "w17-chat"}
                )
                assert claim_research is not None and claim_research.task.id == research_id
                with engine.connect() as conn:
                    version = conn.execute(
                        text("SELECT graph_version FROM app.runs WHERE task_id = :id"),
                        {"id": research_id},
                    ).scalar()
                assert version == "w03-1"

            asyncio.run(claim())
        finally:
            db.close()
            engine.dispose()

    def test_网关缺失诚实失败(self, client, seeded_admin, truncate_tables):
        engine = create_engine(TEST_DB_URL)
        csrf = _login(client)
        task_id = _create_task(client, csrf, goal="没有网关")

        async def none_factory(db, owner_id):
            return None, frozenset()

        w = AtlasWorker(
            factory=sessionmaker(engine),
            database_url=TEST_DB_URL,
            config=WorkerConfig(worker_id="at17-nogw"),
            chat_gateway_factory=none_factory,
        )
        import asyncio

        outcome = asyncio.run(w.run_once())
        assert outcome == "failed:MODEL_GATEWAY_UNAVAILABLE"
        assert _task_row(engine, task_id) == "FAILED"
        engine.dispose()

    def test_网关异常失败且不泄漏(self, client, seeded_admin, truncate_tables):
        engine = create_engine(TEST_DB_URL)
        csrf = _login(client)
        task_id = _create_task(client, csrf, goal="网关炸了")
        worker = _make_worker(FakeGateway(error=RuntimeError("sk-secret-xyz")))
        import asyncio

        outcome = asyncio.run(worker.run_once())
        assert outcome == "failed:MODEL_CALL_FAILED"
        assert _task_row(engine, task_id) == "FAILED"
        with engine.connect() as conn:
            payload = conn.execute(
                text(
                    "SELECT payload FROM app.task_events "
                    "WHERE task_id = :id ORDER BY seq DESC LIMIT 5"
                ),
                {"id": task_id},
            ).scalar()
        assert "sk-secret-xyz" not in str(payload)
        engine.dispose()
