"""W08 调研集成测试（AT08 代码级验收）：真实本地 HTTP 夹具服务器 +
真实 HTTP 抓取适配器（HttpFetchAdapter）+ 夹具模拟浏览器/搜索。

覆盖：真实静态页抓取与结构化抽取、重复链接去重、冲突日期并列、提示注入
隔离、内网重定向拦截（绝不向云元数据地址发请求）、死链（连接拒绝）、
动态页点击/翻页/截图、全 AT08 场景、全部来源失败不生成成功结论、子图
ainvoke 编排。

诚实标记：真实 Playwright 隔离浏览器未落地（issue #26），动态页面以夹具
模拟交付；搜索 API 未授权（issue #7），以录制夹具模拟交付。
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from atlas.adapters.research.browser_simulator import SimulatedBrowser
from atlas.adapters.research.http_fetch import HttpFetchAdapter, SimulatedFetchSource
from atlas.adapters.research.resolver import MappingResolver
from atlas.adapters.research.search_simulator import RecordedSearchSource
from atlas.application.research import ResearchService
from atlas.domain.research import FetchStatus, ResearchError
from atlas.graphs.research import build_research_graph
from tests.unit.fakes import FakeClock

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "fixtures" / "research"
SITE = FIXTURES / "site"

METADATA_IP = "169.254.169.254"
ALLOWLIST = frozenset({"127.0.0.1"})  # 测试网络白名单：仅本机夹具服务器


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _make_handler(routes: dict[str, tuple[int, str]]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/internal-redirect":
                self.send_response(302)
                self.send_header("Location", "http://" + METADATA_IP + "/latest/meta-data/")
                self.end_headers()
                return
            entry = routes.get(path)
            if entry is None:
                self.send_error(404)
                return
            status, body = entry
            payload = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt, *args):
            pass  # 测试静默

    return Handler


@pytest.fixture()
def fixture_server():
    routes = {
        "/notice-a": (200, (SITE / "static-a.html").read_text(encoding="utf-8")),
        "/notice-dup": (200, (SITE / "static-dup.html").read_text(encoding="utf-8")),
        "/notice-d": (200, (SITE / "conflict-d.html").read_text(encoding="utf-8")),
        "/notice-e": (200, (SITE / "conflict-e.html").read_text(encoding="utf-8")),
        "/notice-f": (200, (SITE / "injection-f.html").read_text(encoding="utf-8")),
    }
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(routes))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _adapter() -> HttpFetchAdapter:
    return HttpFetchAdapter(
        resolver=MappingResolver({"127.0.0.1": ["127.0.0.1"]}),
        allowlist=ALLOWLIST,
        client=httpx.AsyncClient(trust_env=False, timeout=5.0, follow_redirects=False),
    )


def test_real_fetch_static_page(fixture_server):
    adapter = _adapter()

    async def run():
        try:
            outcome = await adapter.fetch(f"http://127.0.0.1:{fixture_server}/notice-a")
            missing = await adapter.fetch(f"http://127.0.0.1:{fixture_server}/missing")
            return outcome, missing
        finally:
            await adapter.aclose()

    outcome, missing = asyncio.run(run())
    assert outcome.status == FetchStatus.OK
    assert outcome.title == "水泵维保招标公告"
    assert outcome.published_at == "2024-05-08T09:00:00Z"
    assert outcome.digest
    assert missing.status == FetchStatus.DEAD
    assert missing.note == "http_404"


def test_real_fetch_internal_redirect_blocked(fixture_server):
    adapter = _adapter()

    async def run():
        try:
            return await adapter.fetch(f"http://127.0.0.1:{fixture_server}/internal-redirect")
        finally:
            await adapter.aclose()

    outcome = asyncio.run(run())
    # 重定向目标为云元数据地址：守卫在跟随前拦截，绝不向目标发请求
    assert outcome.status == FetchStatus.BLOCKED
    assert outcome.redirected == 0
    assert "link_local" in outcome.note
    assert METADATA_IP in outcome.note


def test_real_fetch_dead_port():
    dead_port = _free_port()  # 绑定后立即释放：连接被拒绝
    adapter = _adapter()

    async def run():
        try:
            return await adapter.fetch(f"http://127.0.0.1:{dead_port}/dead")
        finally:
            await adapter.aclose()

    outcome = asyncio.run(run())
    assert outcome.status == FetchStatus.DEAD
    assert outcome.note.startswith("connection_error:")


def _real_records(port: int, dead_port: int) -> dict:
    return {
        "真实联调查询": [
            {"url": f"http://127.0.0.1:{port}/notice-a", "title": "水泵维保招标公告"},
            {"url": f"http://127.0.0.1:{port}/notice-dup", "title": "水泵维保招标公告（转载）"},
            {"url": f"http://127.0.0.1:{port}/notice-d", "title": "开标时间通知（D）"},
            {"url": f"http://127.0.0.1:{port}/notice-e", "title": "开标时间通知（E）"},
            {"url": f"http://127.0.0.1:{port}/notice-f", "title": "含注入样本页"},
            {"url": f"http://127.0.0.1:{port}/internal-redirect", "title": "内网重定向来源"},
            {"url": f"http://127.0.0.1:{dead_port}/dead", "title": "死链来源"},
        ],
    }


def _real_service(port: int, dead_port: int) -> tuple[ResearchService, HttpFetchAdapter]:
    adapter = _adapter()
    service = ResearchService(
        search=RecordedSearchSource(_real_records(port, dead_port)),
        fetch=adapter,
        browser=None,
        clock=FakeClock(),
    )
    return service, adapter


def test_real_service_full_scenario(fixture_server):
    dead_port = _free_port()
    service, adapter = _real_service(fixture_server, dead_port)

    async def run():
        try:
            return await service.run("真实联调查询", limit=8)
        finally:
            await adapter.aclose()

    result = asyncio.run(run())
    report = result.report
    # 关键事实可回溯（project_name：a + d + e，dup 被去重）
    project_fact = next(item for item in report.facts if item.claim_id == "project_name")
    assert project_fact.value == "园区水泵维保项目"
    assert len(project_fact.evidence_ids) == 3
    # 冲突日期并列呈现
    assert len(report.conflicts) == 1
    assert {item["value"] for item in report.conflicts[0].values} == {
        "投标截止 2024-06-01",
        "投标截止 2024-06-15",
    }
    # 注入隔离
    assert len(report.quarantined) == 1
    assert report.quarantined[0].url.endswith("/notice-f")
    assert not any(item.claim_id == "injection_sample" for item in report.facts)
    # 重复链接去重
    assert report.duplicates == [f"http://127.0.0.1:{fixture_server}/notice-dup"]
    # 失败来源进入缺口
    reasons = {item.url: item.reason for item in report.failures}
    assert reasons[f"http://127.0.0.1:{fixture_server}/internal-redirect"] == "blocked"
    assert reasons[f"http://127.0.0.1:{dead_port}/dead"] == "dead"
    assert sum(1 for item in report.gaps if "来源不可用" in item) == 2
    # 诚实标记：搜索为录制夹具
    assert result.simulated is True


def test_real_service_all_sources_failed():
    dead_port = _free_port()
    records = {
        "全死链查询": [
            {"url": f"http://127.0.0.1:{dead_port}/a", "title": "死链一"},
            {"url": f"http://127.0.0.1:{dead_port}/b", "title": "死链二"},
        ],
    }
    adapter = _adapter()
    service = ResearchService(
        search=RecordedSearchSource(records), fetch=adapter, browser=None, clock=FakeClock()
    )

    async def run():
        try:
            return await service.run("全死链查询", limit=8)
        finally:
            await adapter.aclose()

    with pytest.raises(ResearchError) as exc_info:
        asyncio.run(run())
    assert exc_info.value.code == "RESEARCH_ALL_SOURCES_FAILED"
    assert exc_info.value.status == 502


def test_graph_with_real_adapter(fixture_server):
    dead_port = _free_port()
    service, adapter = _real_service(fixture_server, dead_port)
    graph = build_research_graph(service)

    async def run():
        try:
            return await graph.ainvoke({"query": "真实联调查询", "limit": 8})
        finally:
            await adapter.aclose()

    state = asyncio.run(run())
    assert state["outcome"] == "ok"
    assert state["report"] is not None
    json.dumps(state)  # 状态 JSON 可序列化（检查点纪律）
    assert state["simulated"] is True


def test_simulated_at08_full_with_graph():
    search = RecordedSearchSource.from_file(FIXTURES / "search" / "at08-records.json")
    fetch = SimulatedFetchSource(
        json.loads((FIXTURES / "fetch" / "at08-pages.json").read_text(encoding="utf-8"))
    )
    browser = SimulatedBrowser.from_directory(FIXTURES / "pages")
    service = ResearchService(search=search, fetch=fetch, browser=browser, clock=FakeClock())
    graph = build_research_graph(service)

    async def run():
        state = await graph.ainvoke({"query": "水泵维保招标 2024", "limit": 12})
        # 截图字节为最小合法 PNG（模拟交付，如实标记）
        await browser.navigate("http://dynamic-b.example.invalid/list")
        png = await browser.screenshot()
        await browser.close()
        return state, png

    state, png = asyncio.run(run())
    assert state["outcome"] == "ok"
    assert "click:加载更多" in state["browser_actions"]
    assert "paginate:下一页" in state["browser_actions"]
    assert state["screenshots"] == 2
    assert png.startswith(bytes([137, 80, 78, 71]))
    screenshot_refs = [item for item in state["evidences"] if item["screenshot_ref"]]
    assert len(screenshot_refs) == 2
