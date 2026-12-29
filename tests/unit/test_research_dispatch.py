"""W18：调研子图分派单元测试（搜索诚实失败 + 报告摘要）。"""

from __future__ import annotations

import asyncio

import pytest

from apps.worker.worker import _research_summary
from atlas.adapters.clock import SystemClock
from atlas.adapters.research.search_simulator import UnavailableSearchSource
from atlas.application.research import ResearchService
from atlas.domain.research import ResearchError
from atlas.graphs.research import build_research_graph


class TestUnavailableSearchSource:
    def test_搜索未授权诚实报错_不以常识冒充(self):
        source = UnavailableSearchSource()
        assert source.simulated is False  # 诚实标记：绝不伪装为真实搜索
        with pytest.raises(ResearchError) as exc_info:
            asyncio.run(source.search("任意查询"))
        assert exc_info.value.code == "SEARCH_UNAVAILABLE"
        assert exc_info.value.status == 503
        assert "issue #7" in exc_info.value.message

    def test_调研图_search节点对不可用搜索源诚实失败(self):
        service = ResearchService(search=UnavailableSearchSource(), fetch=None, clock=SystemClock())
        graph = build_research_graph(service)
        state = asyncio.run(graph.ainvoke({"query": "园区水泵维保", "limit": 8}))
        assert state["outcome"] == "error"
        assert state["errors"][0]["code"] == "SEARCH_UNAVAILABLE"
        assert state["errors"][0]["status"] == 503
        assert state.get("report") is None  # 不生成成功结论


class TestResearchSummary:
    def _final(self) -> dict:
        return {
            "outcome": "ok",
            "simulated": True,
            "report": {
                "query": "园区水泵维保项目调研",
                "facts": [
                    {"claim_id": "c1", "value": "预算 80 万元", "evidence_ids": ["e1"]},
                    {"claim_id": "c2", "value": "工期 90 天", "evidence_ids": []},
                ],
                "conflicts": [
                    {
                        "claim_id": "c3",
                        "values": [{"value": "2026-03 开工"}, {"value": "2026-04 开工"}],
                    }
                ],
                "gaps": ["缺少投标资质要求"],
            },
            "evidences": [{"evidence_id": "e1", "url": "https://example.gov.cn/notice/1"}],
        }

    def test_摘要含事实_依据链接_冲突缺口与诚实标记(self):
        summary = _research_summary(self._final())
        assert "调研报告：园区水泵维保项目调研" in summary
        assert "预算 80 万元（依据：https://example.gov.cn/notice/1）" in summary
        assert "- 工期 90 天" in summary  # 无依据事实不虚构链接
        assert "2026-03 开工／2026-04 开工" in summary  # 冲突并列呈现
        assert "- 缺少投标资质要求" in summary
        assert "诚实标记" in summary and "录制夹具" in summary

    def test_真实管线无模拟标记(self):
        final = self._final()
        final["simulated"] = False
        summary = _research_summary(final)
        assert "诚实标记" not in summary

    def test_空报告不崩溃(self):
        summary = _research_summary({"outcome": "ok", "report": {}, "evidences": []})
        assert summary.startswith("调研报告：")
