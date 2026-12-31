"""W20 增补单元测试：查询改写解析与降级（最佳实践：严格校验 + 原始查询兜底）。"""

from __future__ import annotations

import asyncio

import pytest

from atlas.domain.model_gateway import ModelResult
from atlas.graphs.query_rewrite import (
    MAX_QUERIES,
    clean_query,
    parse_queries,
    rewrite_search_queries,
)

pytestmark = pytest.mark.unit


class FakeGateway:
    """网关替身：generate 返回预设文本或抛异常；记录请求。"""

    def __init__(self, text: str | Exception = "[]"):
        self.text = text
        self.requests = []

    async def generate(self, request):
        self.requests.append(request)
        if isinstance(self.text, Exception):
            raise self.text
        return ModelResult(
            request_id=request.request_id,
            provider="spark-fake",
            model_id="emerald",
            text=self.text,
            finish_reason="stop",
        )


class TestParseQueries:
    def test_json数组正常解析(self):
        assert parse_queries('["今天 科技新闻", "科技要闻"]') == ["今天 科技新闻", "科技要闻"]

    def test_markdown围栏剥离(self):
        fenced = '```json\n["a b"]```'
        assert parse_queries(fenced) == ["a b"]

    def test散文拒绝_防semantic_drift(self):
        assert parse_queries("今天科技新闻看起来不错，我建议你关注……") == []

    def test非数组JSON拒绝(self):
        assert parse_queries('{"queries": ["a"]}') == []

    def test去重去空与非字符串过滤(self):
        assert parse_queries('["x", "x", "", 1, null, "y"]') == ["x", "y"]

    def test条数上限(self):
        many = '["' + '", "'.join("q" + str(i) for i in range(10)) + '"]'
        assert len(parse_queries(many)) == MAX_QUERIES

    def test长度上限(self):
        assert parse_queries('["' + "长" * 100 + '"]') == ["长" * 40]

    def test单行化(self):
        assert parse_queries('["a\\n b  c"]') == ["a b c"]


class TestCleanQuery:
    def test空白折叠与截断(self):
        assert clean_query("  a\n\t b  ") == "a b"
        assert clean_query("字" * 50) == "字" * 40


class TestRewriteSearchQueries:
    def test网关缺失降级原始查询(self):
        assert asyncio.run(rewrite_search_queries(None, "帮我看看新闻")) == ["帮我看看新闻"]

    def test网关无generate能力降级(self):
        class NoGenerate:
            pass

        assert asyncio.run(rewrite_search_queries(NoGenerate(), "新闻")) == ["新闻"]

    def test调用异常降级原始查询(self):
        gateway = FakeGateway(text=ConnectionError("down"))
        assert asyncio.run(rewrite_search_queries(gateway, "帮我看看新闻")) == ["帮我看看新闻"]

    def test输出非法降级原始查询(self):
        gateway = FakeGateway(text="这不是 JSON")
        assert asyncio.run(rewrite_search_queries(gateway, "新闻查询")) == ["新闻查询"]

    def test正常改写返回列表(self):
        gateway = FakeGateway(text='["今天 科技新闻"]')
        queries = asyncio.run(rewrite_search_queries(gateway, "帮我看看今天有什么科技新闻"))
        assert queries == ["今天 科技新闻"]
        request = gateway.requests[0]
        assert request.purpose == "chat-query-rewrite"
        assert request.context.recent == (
            {"role": "user", "content": "帮我看看今天有什么科技新闻"},
        )
        assert "改写" in request.context.goal

    def test空查询返回空列表(self):
        gateway = FakeGateway(text='["a"]')
        assert asyncio.run(rewrite_search_queries(gateway, "   ")) == []
        assert gateway.requests == []  # 不发起无意义调用

    def test隐私映射(self):
        gateway = FakeGateway(text='["a"]')
        asyncio.run(rewrite_search_queries(gateway, "查询", privacy="public"))
        assert gateway.requests[0].privacy.value == "public"
        asyncio.run(rewrite_search_queries(gateway, "查询", privacy="private"))
        assert gateway.requests[1].privacy.value == "personal"
