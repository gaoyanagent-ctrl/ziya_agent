"""调研子图（M08 / W08；LangGraph 编排 ResearchService 阶段）。

节点划分：
- search：搜索阶段；无结果 → RESEARCH_NO_RESULTS（不生成成功结论）
- collect_and_report：抓取 → 证据构建 → 去重 → 报告；重载荷（整页 HTML、
  截图字节、digest→正文映射）留在节点执行上下文，不入检查点状态，
  状态仅承载 JSON 可序列化视图（与主图状态纪律一致）
- finish：终态归一

失败纪律：全部来源失败 → RESEARCH_ALL_SOURCES_FAILED，不生成成功结论；
报告确定性校验失败 → REPORT_VALIDATION_FAILED。

诚实标记：子图已注册图版本 w08-research；主图 kind=research 分派与
Worker 消费随图编排工单落地（见问题清单），未经 Worker 真实联调。
"""

from __future__ import annotations

import enum
from dataclasses import fields, is_dataclass
from datetime import datetime
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from atlas.application.research import ResearchService
from atlas.domain.research import ResearchError
from atlas.graphs import registry
from atlas.ports.research import SearchResult

RESEARCH_GRAPH_VERSION = "w08-research"


class ResearchGraphState(TypedDict, total=False):
    """调研子图状态：所有字段 JSON 可序列化（检查点持久化纪律）。"""

    query: str
    limit: int
    results: list[dict]
    outcome: str  # searched / ok / no_results / all_sources_failed / validation_failed / error
    errors: list[dict]
    report: dict | None
    evidences: list[dict]
    failures: list[dict]
    duplicates: list[str]
    browser_actions: list[str]
    screenshots: int
    simulated: bool


def _json_view(value: Any) -> Any:
    """递归转换 dataclass / datetime / 枚举为 JSON 可序列化视图。"""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, enum.Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _json_view(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, list | tuple):
        return [_json_view(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_view(item) for key, item in value.items()}
    return value


def build_research_graph(
    service: ResearchService,
    *,
    query_rewriter: Any = None,
    checkpointer: Any = None,
    graph_version: str = RESEARCH_GRAPH_VERSION,
):
    """构建编译后的调研子图。checkpointer 由 Worker 注入（挂接待落地，如实标记）。

    query_rewriter（W20 增补）：可选 (str) → awaitable list[str] 的 LLM 查询改写
    回调；未注入或改写失败时用原始查询（调研管道保持单查询语义，取首条）。"""

    async def search(state: ResearchGraphState) -> dict:
        query = state.get("query", "")
        limit = state.get("limit", 8)
        if query_rewriter is not None and query:
            # W20 增补：口语化目标关键词化（口语长句在关键词引擎上易匹配字典站）
            try:
                rewritten = await query_rewriter(query)
            except Exception:  # noqa: BLE001 —— 改写失败降级原始查询，不阻断调研
                rewritten = []
            if rewritten:
                query = str(rewritten[0])
        try:
            results = await service.search_phase(query, limit=limit)
        except ResearchError as exc:
            # W18：搜索源不可用（如 API 未授权）诚实失败，不生成成功结论
            return {
                "results": [],
                "outcome": "error",
                "errors": [{"code": exc.code, "message": exc.message, "status": exc.status}],
            }
        if not results:
            return {
                "results": [],
                "outcome": "no_results",
                "errors": [
                    {
                        "code": "RESEARCH_NO_RESULTS",
                        "message": "搜索未返回任何来源",
                        "status": 502,
                    }
                ],
            }
        return {
            "results": [_json_view(item) for item in results],
            "outcome": "searched",
            "errors": [],
        }

    def route_after_search(state: ResearchGraphState) -> str:
        # W18：error（如搜索源不可用）与 no_results 一样直达 finish，
        # 诚实失败不被后续抓取阶段覆盖
        if state.get("outcome") in ("no_results", "error"):
            return "finish"
        return "collect_and_report"

    async def collect_and_report(state: ResearchGraphState) -> dict:
        results = [SearchResult(**item) for item in state.get("results", [])]
        try:
            http_items, browser_items, failures = await service.fetch_phase(results)
            if not http_items and not browser_items:
                # 全部来源失败：不生成成功结论（与 ResearchService.run 口径一致）
                return {
                    "outcome": "all_sources_failed",
                    "errors": [
                        {
                            "code": "RESEARCH_ALL_SOURCES_FAILED",
                            "message": "全部来源失败，不生成成功结论",
                            "status": 502,
                        }
                    ],
                    "failures": [_json_view(item) for item in failures],
                    "evidences": [],
                    "report": None,
                }
            (
                evidences,
                bodies,
                quarantined,
                actions,
                screenshots,
            ) = await service.build_evidences(http_items, browser_items)
            evidences, duplicates = service.dedupe_phase(evidences)
            report = service.report_phase(
                state.get("query", ""), evidences, failures, quarantined, duplicates, bodies
            )
        except ResearchError as exc:
            outcome = "validation_failed" if exc.code == "REPORT_VALIDATION_FAILED" else "error"
            return {
                "outcome": outcome,
                "errors": [{"code": exc.code, "message": exc.message, "status": exc.status}],
            }
        return {
            "outcome": "ok",
            "errors": [],
            "report": _json_view(report),
            "evidences": [_json_view(item) for item in evidences],
            "failures": [_json_view(item) for item in failures],
            "duplicates": list(duplicates),
            "browser_actions": list(actions),
            "screenshots": screenshots,
            "simulated": service.simulated,
        }

    async def finish(state: ResearchGraphState) -> dict:
        return {}

    builder = StateGraph(ResearchGraphState)
    builder.add_node("search", search)
    builder.add_node("collect_and_report", collect_and_report)
    builder.add_node("finish", finish)
    builder.set_entry_point("search")
    builder.add_conditional_edges(
        "search",
        route_after_search,
        {"collect_and_report": "collect_and_report", "finish": "finish"},
    )
    builder.add_edge("collect_and_report", "finish")
    builder.add_edge("finish", END)
    return builder.compile(checkpointer=checkpointer)


def register_default() -> None:
    registry.register(RESEARCH_GRAPH_VERSION, build_research_graph)


register_default()
