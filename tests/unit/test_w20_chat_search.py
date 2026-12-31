"""W20 单元测试：对话图联网搜索节点（同意注入门禁 + 证据段 + 诚实回退）。"""

from __future__ import annotations

import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from atlas.domain.model_gateway import StreamChunk
from atlas.domain.research import FetchStatus
from atlas.graphs.chat import W20_CHAT_GRAPH_VERSION, build_chat_multiturn_graph
from atlas.graphs.runtime import CONTROL_OK, GraphRuntime
from atlas.ports.research import FetchOutcome, SearchResult

pytestmark = pytest.mark.unit


class RecordingRuntime(GraphRuntime):
    def __init__(self, gateway):
        # dataclass 字段默认值会成为实例属性遮蔽子类方法，这里显式接线
        super().__init__(emit_step=self.emit_step, check_control=self.check_control)
        self.chat_gateway = gateway
        self.events: list[dict] = []

    async def check_control(self) -> str:
        return CONTROL_OK

    async def emit_step(self, event: dict) -> None:  # type: ignore[override]
        self.events.append(event)


class RecordingGateway:
    """记录请求并返回固定回答的流式网关替身。"""

    def __init__(self, text: str = "这是回答。"):
        self.text = text
        self.requests = []

    async def stream(self, request):
        self.requests.append(request)
        yield StreamChunk(
            request_id=request.request_id,
            provider="spark-fake",
            model_id="emerald",
            delta=self.text,
        )
        yield StreamChunk(
            request_id=request.request_id,
            provider="spark-fake",
            model_id="emerald",
            finish_reason="stop",
        )


class FakeSearchSource:
    """搜索源替身：记录查询；可配置抛异常。"""

    def __init__(
        self, results: list[SearchResult] | None = None, *, error: Exception | None = None
    ):
        self.results = results if results is not None else []
        self.error = error
        self.queries: list[str] = []

    async def search(self, query: str, *, limit: int = 8) -> list[SearchResult]:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return self.results[:limit]


class FakeFetch:
    """抓取器替身：按 URL 映射返回结果；未映射的 URL 返回 DEAD。"""

    def __init__(self, bodies: dict[str, str] | None = None):
        self.bodies = bodies or {}
        self.urls: list[str] = []

    async def fetch(self, url: str) -> FetchOutcome:
        self.urls.append(url)
        if url in self.bodies:
            return FetchOutcome(url=url, status=FetchStatus.OK, body=self.bodies[url])
        return FetchOutcome(url=url, status=FetchStatus.DEAD)


def _state(goal: str, history: list[dict] | None = None) -> dict:
    return {
        "task_id": "t1",
        "run_id": "r1",
        "graph_version": W20_CHAT_GRAPH_VERSION,
        "owner_id": "o1",
        "kind": "chat",
        "goal": goal,
        "privacy": "private",
        "history": history or [],
        "turn": 0,
        "errors": [],
    }


class TestW20ChatSearch:
    def test_未注入搜索源时直通且不产生证据(self):
        gateway = RecordingGateway()
        runtime = RecordingRuntime(gateway)
        graph = build_chat_multiturn_graph(
            runtime, checkpointer=InMemorySaver(), graph_version=W20_CHAT_GRAPH_VERSION
        )

        result = asyncio.run(graph.ainvoke(_state("你好"), {"configurable": {"thread_id": "c1"}}))

        assert result["outcome"] == "succeeded"
        assert result.get("search_evidence", []) == []
        # 未注入时模型请求证据段为空（不编造实时信息）
        assert gateway.requests[0].context.evidence == ()

    def test_注入搜索源后证据段携带标题链接与正文(self):
        gateway = RecordingGateway()
        runtime = RecordingRuntime(gateway)
        source = FakeSearchSource(
            [
                SearchResult(
                    url="https://example.com/news",
                    title="今日新闻",
                    snippet="摘要一",
                    simulated=False,
                ),
                # 无摘要 → 证据回退到抓取正文
                SearchResult(url="https://example.com/sports", title="体育要闻", simulated=False),
            ]
        )
        fetch = FakeFetch({"https://example.com/sports": "这是体育正文内容。"})
        runtime.chat_search_source = source
        runtime.chat_search_fetch = fetch
        graph = build_chat_multiturn_graph(
            runtime, checkpointer=InMemorySaver(), graph_version=W20_CHAT_GRAPH_VERSION
        )

        history = [{"role": "user", "content": "帮我整理一下今天的新闻"}]
        result = asyncio.run(
            graph.ainvoke(
                _state("帮我整理一下今天的新闻", history),
                {"configurable": {"thread_id": "c2"}},
            )
        )

        assert result["outcome"] == "succeeded"
        # 查询 = 历史末条用户消息
        assert source.queries == ["帮我整理一下今天的新闻"]
        evidence = gateway.requests[0].context.evidence
        joined = "\n".join(evidence)
        assert "今日新闻" in joined
        assert "https://example.com/news" in joined
        assert "摘要一" in joined  # 有摘要时摘要优先
        assert "体育要闻" in joined
        assert "这是体育正文内容。" in joined  # 无摘要时抓取正文兜底进入证据

    def test_搜索失败时诚实说明且不阻断回答(self):
        gateway = RecordingGateway()
        runtime = RecordingRuntime(gateway)
        runtime.chat_search_source = FakeSearchSource(error=ConnectionError("boom"))
        graph = build_chat_multiturn_graph(
            runtime, checkpointer=InMemorySaver(), graph_version=W20_CHAT_GRAPH_VERSION
        )

        result = asyncio.run(
            graph.ainvoke(_state("今天天气"), {"configurable": {"thread_id": "c3"}})
        )

        assert result["outcome"] == "succeeded"
        evidence = gateway.requests[0].context.evidence
        assert evidence and "联网搜索不可用" in evidence[0]
