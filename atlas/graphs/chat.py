"""对话图（W17 单轮 / W19 多轮）：kind=chat 问答 → 真实模型网关（W04）。

纪律：
- 出站必经 ModelGateway（W04 冻结口径）：隐私过滤 + 策略评估 + 路由日志，
  本图不直接触网、不读密钥；
- privacy=private 的任务映射 DataLevel.PERSONAL（云出口全断，从严）；
- 回答经 emit_step 以 step 事件回写（SSE 实时推送给前端），图内不落盘；
- W19 多轮：对话历史经检查点持久化（Worker 以对话根 id 为 thread_id），
  上下文 recent 段携带历史（截断由网关 plan_context 预算决定，不静默截断）；
  流式：优先 gateway.stream，delta 以 step 事件增量推送（partial=True）；
  网关无 stream 能力时诚实回退 generate（不是失败）。
"""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from atlas.domain.model_gateway import ContextSegments, DataLevel, ModelMode, ModelRequest
from atlas.domain.research import FetchStatus
from atlas.graphs.limits import DEFAULT_LIMITS, Limits
from atlas.graphs.query_rewrite import rewrite_search_queries
from atlas.graphs.registry import register
from atlas.graphs.runtime import (
    CONTROL_CANCEL,
    CONTROL_CANCEL_UNKNOWN,
    CONTROL_PAUSE,
    GraphRuntime,
)

CHAT_GRAPH_VERSION = "w17-chat"
#: W19 多轮对话图版本（w17-chat 保留注册：旧运行沿用记录版本，不做未受测迁移）
W19_CHAT_GRAPH_VERSION = "w19-chat"
#: W20 对话图版本：在 answer 前增加同意门禁的联网搜索节点（search → answer）；
#: w19-chat 保留注册：旧运行沿用记录版本，不做未受测迁移
W20_CHAT_GRAPH_VERSION = "w20-chat"
CHAT_STEP_ID = "chat-answer"


class ChatGraphState(TypedDict, total=False):
    task_id: str
    run_id: str
    graph_version: str
    owner_id: str
    kind: str
    goal: str
    privacy: str
    errors: list[dict]
    outcome: str
    answer: str
    provider: str
    model_id: str


class ChatMultiturnState(TypedDict, total=False):
    """W19 多轮对话状态：history 承载对话历史（检查点持久化，JSON 可序列化）。"""

    task_id: str
    run_id: str
    graph_version: str
    owner_id: str
    kind: str
    goal: str
    privacy: str
    history: list[dict]  # [{"role": "user"|"assistant", "content": str}]
    search_evidence: list[str]  # W20：联网搜索/抓取证据（未授权或搜索失败为空列表）
    search_note: str  # W20：搜索不可用的诚实说明（随证据段喂给模型）
    turn: int
    errors: list[dict]
    outcome: str
    answer: str
    provider: str
    model_id: str


def map_privacy(value: str) -> DataLevel:
    """任务 privacy（private/public）→ 网关 DataLevel；private 从严映射 PERSONAL。"""
    return DataLevel.PERSONAL if value == "private" else DataLevel.PUBLIC


def build_chat_graph(
    runtime: GraphRuntime,
    *,
    checkpointer: Any = None,
    graph_version: str = CHAT_GRAPH_VERSION,
    limits: Limits = DEFAULT_LIMITS,
):
    """构建编译后的对话图。签名与主图一致（Worker 统一构建入口）。"""

    async def answer(state: ChatGraphState) -> dict:
        control = await runtime.check_control()
        if control == CONTROL_PAUSE:
            return {"outcome": "paused"}
        if control in (CONTROL_CANCEL, CONTROL_CANCEL_UNKNOWN):
            return {"outcome": "cancelled" if control == CONTROL_CANCEL else "cancel_unknown"}
        gateway = runtime.chat_gateway
        if gateway is None:
            return {
                "outcome": "failed",
                "errors": [
                    {
                        "code": "MODEL_GATEWAY_UNAVAILABLE",
                        "message": "模型网关未装配（供应商配置缺失）",
                        "step_id": CHAT_STEP_ID,
                    }
                ],
            }
        request = ModelRequest(
            request_id=str(state.get("run_id") or ""),
            purpose="chat",
            privacy=map_privacy(str(state.get("privacy") or "private")),
            context=ContextSegments(goal=str(state.get("goal") or "")),
            allowed_targets=runtime.chat_allowed_targets,
            mode=ModelMode.AUTO,
            owner_id=str(state.get("owner_id") or ""),
            task_id=str(state.get("task_id") or ""),
            step_id=CHAT_STEP_ID,
        )
        try:
            result = await gateway.generate(request)
        except Exception as exc:  # noqa: BLE001 —— 网关异常统一如实转失败
            return {
                "outcome": "failed",
                "errors": [
                    {
                        "code": "MODEL_CALL_FAILED",
                        "message": f"模型调用失败：{type(exc).__name__}",
                        "step_id": CHAT_STEP_ID,
                    }
                ],
            }
        text = result.text or ""
        await runtime.emit_step(
            {
                "step_id": CHAT_STEP_ID,
                "answer": text,
                "provider": result.provider,
                "model_id": result.model_id,
                "finish_reason": result.finish_reason,
            }
        )
        return {
            "outcome": "succeeded",
            "answer": text,
            "provider": result.provider,
            "model_id": result.model_id,
        }

    graph = StateGraph(ChatGraphState)
    graph.add_node("answer", answer)
    graph.set_entry_point("answer")
    graph.add_edge("answer", END)
    return graph.compile(checkpointer=checkpointer)


def build_chat_multiturn_graph(
    runtime: GraphRuntime,
    *,
    checkpointer: Any = None,
    graph_version: str = W19_CHAT_GRAPH_VERSION,
    limits: Limits = DEFAULT_LIMITS,
):
    """构建编译后的多轮对话图（w19-chat）。签名与主图一致（Worker 统一构建入口）。"""

    async def search(state: ChatMultiturnState) -> dict:
        """W20：同意门禁的联网搜索（含 LLM 查询改写）。运行时注入即同意载体
        （Worker 校验 task.created public_search 后才注入搜索源）；未注入时直通。
        改写失败降级原始查询；搜索/抓取失败不阻断回答，只生成诚实说明随证据段喂给模型。"""
        control = await runtime.check_control()
        if control == CONTROL_PAUSE:
            return {"outcome": "paused"}
        if control in (CONTROL_CANCEL, CONTROL_CANCEL_UNKNOWN):
            return {"outcome": "cancelled" if control == CONTROL_CANCEL else "cancel_unknown"}
        source = runtime.chat_search_source
        if source is None:
            return {}
        raw_query = str(state.get("goal") or "")
        for item in reversed([dict(i) for i in (state.get("history") or [])]):
            if item.get("role") == "user" and item.get("content"):
                raw_query = str(item["content"])
                break
        # 最佳实践：口语化查询先经 LLM 关键词化改写（失败降级原始查询，不阻断）
        queries = await rewrite_search_queries(
            runtime.chat_gateway,
            raw_query,
            allowed_targets=runtime.chat_allowed_targets,
            run_id=str(state.get("run_id") or ""),
            owner_id=str(state.get("owner_id") or ""),
            task_id=str(state.get("task_id") or ""),
            privacy=str(state.get("privacy") or "private"),
        )
        # 多查询检索 + 按 URL 去重合并；单查询失败不阻断其余
        results: list = []
        seen_urls: set[str] = set()
        failures: list[str] = []
        for query in queries:
            try:
                items = await source.search(query, limit=5)
            except Exception as exc:  # noqa: BLE001 —— 搜索失败不阻断回答
                failures.append(f"{query}（{type(exc).__name__}）")
                continue
            for item in items:
                key = str(item.url).strip().rstrip("/")
                if key in seen_urls:
                    continue
                seen_urls.add(key)
                results.append(item)
            if len(results) >= 8:
                break
        if not results and failures:
            return {
                "search_evidence": [],
                "search_note": (
                    "本轮联网搜索不可用（" + "；".join(failures) + "），"
                    "回答应如实说明未能获取实时信息。"
                ),
            }
        if not results:
            return {
                "search_evidence": [],
                "search_note": "本轮联网搜索未返回任何结果，回答应如实说明未检索到相关来源。",
            }
        await runtime.emit_step(
            {
                "step_id": "chat-search",
                "queries": queries,
                "results": len(results),
                "rewritten": any(q != raw_query.strip() for q in queries),
            }
        )
        evidence = [
            "以下为本次用户问题检索到的外部联网内容（公开互联网内容，仅供参考；"
            "回答时请引用来源，不要编造搜索结果之外的内容）："
        ]
        fetched = 0
        for item in list(results)[:3]:
            body = ""
            if runtime.chat_search_fetch is not None:
                try:
                    outcome = await runtime.chat_search_fetch.fetch(item.url)
                    if outcome.status is FetchStatus.OK:
                        body = (outcome.body or "")[:600]
                        fetched += 1
                except Exception:  # noqa: BLE001 —— 单源抓取失败不阻断其余来源
                    body = ""
            snippet = (body or item.snippet or "").strip()  # 抓取正文优先，摘要兜底
            evidence.append(f"- {item.title}\n  {item.url}\n  {snippet}")
        if runtime.chat_search_fetch is not None and not fetched:
            evidence.append("（注：本次搜索结果正文均抓取失败，仅有搜索摘要。）")
        return {"search_evidence": evidence, "search_note": ""}

    async def answer(state: ChatMultiturnState) -> dict:
        control = await runtime.check_control()
        if control == CONTROL_PAUSE:
            return {"outcome": "paused"}
        if control in (CONTROL_CANCEL, CONTROL_CANCEL_UNKNOWN):
            return {"outcome": "cancelled" if control == CONTROL_CANCEL else "cancel_unknown"}
        gateway = runtime.chat_gateway
        if gateway is None:
            return {
                "outcome": "failed",
                "errors": [
                    {
                        "code": "MODEL_GATEWAY_UNAVAILABLE",
                        "message": "模型网关未装配（供应商配置缺失）",
                        "step_id": CHAT_STEP_ID,
                    }
                ],
            }
        history = [dict(item) for item in (state.get("history") or [])]
        turn = int(state.get("turn") or 0)
        request = ModelRequest(
            request_id=str(state.get("run_id") or ""),
            purpose="chat",
            privacy=map_privacy(str(state.get("privacy") or "private")),
            context=ContextSegments(
                goal=str(state.get("goal") or ""),
                recent=tuple(history),
                evidence=tuple(_search_evidence(state)),
            ),
            allowed_targets=runtime.chat_allowed_targets,
            mode=ModelMode.AUTO,
            owner_id=str(state.get("owner_id") or ""),
            task_id=str(state.get("task_id") or ""),
            step_id=CHAT_STEP_ID,
        )
        stream_fn = getattr(gateway, "stream", None)
        provider = ""
        model_id = ""
        finish_reason = ""
        try:
            if stream_fn is not None:
                # 流式：delta 增量推送（partial 事件）；末块携带 finish_reason/usage
                text = ""
                async for chunk in stream_fn(request):
                    if chunk.delta:
                        text += chunk.delta
                        await runtime.emit_step(
                            {
                                "step_id": CHAT_STEP_ID,
                                "delta": chunk.delta,
                                "partial": True,
                                "provider": chunk.provider,
                                "model_id": chunk.model_id,
                            }
                        )
                    provider = chunk.provider or provider
                    model_id = chunk.model_id or model_id
                    finish_reason = chunk.finish_reason or finish_reason
            else:
                # 诚实回退：网关无流式能力时走单轮 generate（不是失败）
                result = await gateway.generate(request)
                text = result.text or ""
                provider = result.provider
                model_id = result.model_id
                finish_reason = result.finish_reason
        except Exception as exc:  # noqa: BLE001 —— 网关异常统一如实转失败
            return {
                "outcome": "failed",
                "errors": [
                    {
                        "code": "MODEL_CALL_FAILED",
                        "message": f"模型调用失败：{type(exc).__name__}",
                        "step_id": CHAT_STEP_ID,
                    }
                ],
            }
        await runtime.emit_step(
            {
                "step_id": CHAT_STEP_ID,
                "answer": text,
                "provider": provider,
                "model_id": model_id,
                "finish_reason": finish_reason,
                "turn": turn,
            }
        )
        return {
            "outcome": "succeeded",
            "answer": text,
            "history": history + [{"role": "assistant", "content": text}],
            "turn": turn + 1,
            "provider": provider,
            "model_id": model_id,
        }

    graph = StateGraph(ChatMultiturnState)
    graph.add_node("search", search)
    graph.add_node("answer", answer)
    graph.set_entry_point("search")
    graph.add_edge("search", "answer")
    graph.add_edge("answer", END)
    return graph.compile(checkpointer=checkpointer)


def register_default() -> None:
    register(CHAT_GRAPH_VERSION, build_chat_graph)
    register(W19_CHAT_GRAPH_VERSION, build_chat_multiturn_graph)
    register(W20_CHAT_GRAPH_VERSION, build_chat_multiturn_graph)


def _search_evidence(state: ChatMultiturnState) -> list[str]:
    """W20：搜索证据与不可用说明合并为模型证据段（诚实说明置于首位）。"""
    items = list(state.get("search_evidence") or [])
    note = str(state.get("search_note") or "")
    if note:
        items.insert(0, note)
    return items
