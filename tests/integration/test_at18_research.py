"""AT18 集成测试（W18）：调研任务分派真实联调（Worker → 调研子图 → 调研服务）。

对照验收口径：
- kind 分派：research → w08-research 调研子图（chat 仍 w17-chat，不误伤）；
- 调研任务真实执行：Worker 领取 → 子图编排 → 报告摘要经 step 事件回写 → SUCCEEDED；
- 诚实纪律：搜索源未配置 → SEARCH_UNAVAILABLE 诚实失败、任务 FAILED，
  绝不以模型常识虚构调研结论；
- 录制夹具管线如实标记 simulated=True（诚实标记随摘要呈现）。

真实 PostgreSQL + 真实租约/检查点；搜索/抓取侧以契约替身注入
（research_service_factory）；真实搜索 API 待 issue #7 授权后另行验证（费用门控）。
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
from atlas.adapters.clock import SystemClock
from atlas.adapters.research.http_fetch import SimulatedFetchSource
from atlas.adapters.research.search_simulator import RecordedSearchSource
from atlas.application.research import ResearchService
from atlas.graphs.research import RESEARCH_GRAPH_VERSION
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD, TEST_DB_URL

pytestmark = pytest.mark.integration

QUERY = "园区水泵维保项目调研"
NOTICE_URL = "https://example.gov.cn/notice/w18"
NOTICE_BODY = (
    "<html><head><title>水泵维保招标公告</title></head><body>"
    '<ul><li data-claim="project_name">园区水泵维保项目</li>'
    '<li data-claim="budget">预算 500 万元</li></ul>'
    "<p>本公告为测试夹具页面，仅用于调研管线验收，不构成真实采购信息。</p>"
    "</body></html>"
)


def _login(client: TestClient) -> str:
    response = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": "web"},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def _create_task(client: TestClient, csrf: str, **overrides) -> str:
    body = {"kind": "research", "goal": QUERY, "privacy": "private"}
    body.update(overrides)
    response = client.post(
        "/api/v1/tasks",
        json=body,
        headers={"X-CSRF-Token": csrf, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert response.status_code == 202
    return response.json()["id"]


def _recorded_service() -> ResearchService:
    """录制夹具 + 模拟抓取（诚实标记 simulated=True 的先行管线）。"""
    search = RecordedSearchSource({QUERY: [{"url": NOTICE_URL, "title": "水泵维保招标公告"}]})
    fetch = SimulatedFetchSource({NOTICE_URL: {"body": NOTICE_BODY, "title": "水泵维保招标公告"}})
    return ResearchService(search=search, fetch=fetch, clock=SystemClock())


def _make_worker(
    service: ResearchService | None = None, recordings: str | None = None
) -> AtlasWorker:
    kwargs: dict = {
        "factory": sessionmaker(create_engine(TEST_DB_URL)),
        "database_url": TEST_DB_URL,
        "config": WorkerConfig(worker_id="at18-test"),
    }
    if service is not None:

        async def factory(db):
            return service

        kwargs["research_service_factory"] = factory
    if recordings is not None:
        kwargs["research_recordings_path"] = recordings
    return AtlasWorker(**kwargs)


def _task_status(engine: Engine, task_id: str) -> str:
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


class TestAt18Research:
    def test_调研任务真实执行且报告摘要回写(self, client, seeded_admin, truncate_tables):
        engine = create_engine(TEST_DB_URL)
        csrf = _login(client)
        task_id = _create_task(client, csrf)
        worker = _make_worker(service=_recorded_service())
        outcome = asyncio.run(worker.run_once())
        assert outcome == "succeeded"
        assert _task_status(engine, task_id) == "SUCCEEDED"
        events = _step_events(engine, task_id)
        report_events = [e for e in events if e.get("step_id") == "research-report"]
        assert report_events, "应有调研报告 step 事件回写"
        answer = report_events[-1]["answer"]
        assert "预算 500 万元" in answer  # 事实来自抓取证据
        assert "诚实标记" in answer and "录制夹具" in answer  # 模拟管线如实标记
        assert report_events[-1]["simulated"] is True
        engine.dispose()

    def test_kind分派_research用w08_chat不受影响(self, client, seeded_admin, truncate_tables):
        from atlas.adapters.repositories import (
            SqlOperationRepository,
            SqlRunRepository,
            SqlTaskEventRepository,
            SqlTaskRepository,
        )
        from atlas.application.execution import ExecutionService

        engine = create_engine(TEST_DB_URL)
        csrf = _login(client)
        chat_id = _create_task(client, csrf, kind="chat", goal="聊天分派")
        research_id = _create_task(client, csrf, goal=QUERY)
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
                versions = {"chat": "w17-chat", "research": RESEARCH_GRAPH_VERSION}
                claim_chat = await execution.claim_next(
                    "at18-dispatch", kind_graph_versions=versions
                )
                assert claim_chat is not None and claim_chat.task.id == chat_id
                claim_research = await execution.claim_next(
                    "at18-dispatch", kind_graph_versions=versions
                )
                assert claim_research is not None and claim_research.task.id == research_id
                with engine.connect() as conn:
                    rows = dict(
                        conn.execute(
                            text("SELECT task_id::text, graph_version FROM app.runs"),
                        ).all()
                    )
                assert rows[chat_id] == "w17-chat"
                assert rows[research_id] == RESEARCH_GRAPH_VERSION

            asyncio.run(claim())
        finally:
            db.close()
            engine.dispose()

    def test_搜索源未配置诚实失败(self, client, seeded_admin, truncate_tables):
        engine = create_engine(TEST_DB_URL)
        csrf = _login(client)
        task_id = _create_task(client, csrf)
        worker = _make_worker()  # 无工厂、无录制夹具 → 诚实失败
        outcome = asyncio.run(worker.run_once())
        assert outcome == "failed:SEARCH_UNAVAILABLE"
        assert _task_status(engine, task_id) == "FAILED"
        engine.dispose()
