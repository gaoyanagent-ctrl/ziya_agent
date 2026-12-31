"""Real task creation and dispatch. Only send the fixed public query on explicit opt-in."""

import asyncio
import os

import pytest
from sqlalchemy.orm import sessionmaker

from apps.worker.worker import AtlasWorker, WorkerConfig
from atlas.adapters.research.agent_search import AgentSearchSource
from tests.integration.conftest import TEST_DB_URL
from tests.integration.test_at18_research import _create_task, _login, _step_events

pytestmark = pytest.mark.integration


def worker(engine, token_file):
    return AtlasWorker(
        factory=sessionmaker(engine),
        database_url=TEST_DB_URL,
        config=WorkerConfig(worker_id="search-test"),
        # 默认本地模拟端点；LIVE_SEARCH_URL 可指向真实搜索服务（如 https://search.naturedao.tech）
        agent_search_url=os.getenv("LIVE_SEARCH_URL", "http://127.0.0.1:18780"),
        agent_search_token_file=token_file,
    )


@pytest.mark.parametrize(
    "privacy, scopes, expected",
    [
        ("private", ["web.public.read"], False),
        ("public", [], False),
        ("public", ["web.public.read"], True),
    ],
)
def test_consent(client, seeded_admin, engine, monkeypatch, privacy, scopes, expected):
    sent = []

    async def capture(self, query, *, limit):
        sent.append(query)
        return []

    monkeypatch.setattr(AgentSearchSource, "search", capture)
    _create_task(client, _login(client), privacy=privacy, requested_scopes=scopes)
    outcome = asyncio.run(worker(engine, "unused").run_once())
    assert bool(sent) == expected
    assert outcome == ("failed:RESEARCH_NO_RESULTS" if expected else "failed:SEARCH_UNAVAILABLE")


@pytest.mark.skipif(not os.getenv("LIVE_SEARCH_KEY"), reason="opt-in public search smoke test")
def test_live_search(client, seeded_admin, engine):
    task_id = _create_task(
        client,
        _login(client),
        goal="北京 故宫 博物院",
        privacy="public",
        requested_scopes=["web.public.read"],
    )
    outcome = asyncio.run(worker(engine, os.environ["LIVE_SEARCH_KEY"]).run_once())
    assert outcome == "succeeded"
    reports = [e for e in _step_events(engine, task_id) if e.get("step_id") == "research-report"]
    assert reports and reports[-1]["answer"] and reports[-1]["simulated"] is False
