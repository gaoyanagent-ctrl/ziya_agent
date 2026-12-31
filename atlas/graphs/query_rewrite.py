"""W20 增补：搜索查询的 LLM 改写（关键词化）。

最佳实践依据（2026-12-31 调研，来源记录于 docs/progress.md）：
- 口语化查询在关键词搜索引擎上因词汇失配/歧义而失败；改写管道
  「分析 → 改写 → 多查询检索 → 按 URL 去重合并」是通用模式
  （redlinesoft《Query Rewriting and Expansion for Agentic Retrieval》）；
- 关键词精确匹配空间里 HyDE/冗长语义扩展反而失效，查询应保持简洁
  关键词形态（Prezi《Query reformulation in agentic search on the open web
  index》：decomposition 提升首相关文档速度，语义扩展在词面匹配下失败）；
- 改写不得偏离用户意图（semantic drift）：提示词约束「不添加未提及事实」，
  输出严格校验（仅接受 JSON 字符串数组），原始查询永远保留为兜底；
- 改写是增强不是门槛：任何失败诚实降级为原始查询，绝不阻断搜索。
"""

from __future__ import annotations

import json
from typing import Any

from atlas.domain.model_gateway import ContextSegments, DataLevel, ModelRequest

#: 单条查询上限（字）与最大查询数：改写保持轻量，控制时延与费用
MAX_QUERY_CHARS = 40
MAX_QUERIES = 3

QUERY_REWRITE_INSTRUCTIONS = (
    "你是搜索查询改写器。用户消息将被发送到关键词搜索引擎；"
    "口语化长句会被分词后匹配到无关结果（如字典站）。"
    "请把用户消息改写为 1～3 条适合关键词搜索引擎的查询：\n"
    "- 提取核心实体、事件、时间限定；去掉「帮我/看看/有什么/呢」等口语填充词\n"
    "- 保持用户原意，不添加用户未提及的具体事实或专有名词\n"
    f"- 每条不超过 {MAX_QUERY_CHARS} 字、单行\n"
    '- 只输出 JSON 字符串数组，例如 ["今天 科技新闻", "科技要闻 要点"]'
)


def clean_query(value: str) -> str:
    """单行化 + 截断：搜索引擎只接受单行短查询。"""
    return " ".join(str(value).split())[:MAX_QUERY_CHARS].strip()


def parse_queries(text: str) -> list[str]:
    """严格解析改写输出：仅接受 JSON 字符串数组（可带 markdown 围栏）。

    防御式清洗：去重、去空、单行化、条数与长度上限。无有效项返回 []
    （调用方兜底原始查询）——绝不把散文当作查询接受（防 semantic drift）。
    """
    fence = "```"
    stripped = str(text or "").strip()
    if not stripped:
        return []
    # 模型常以 markdown 代码围栏包裹 JSON：剥离后再解析
    if stripped.startswith(fence):
        stripped = stripped[len(fence) :]
        if stripped.startswith("json"):
            stripped = stripped[4:]
        if stripped.endswith(fence):
            stripped = stripped[: -len(fence)]
        stripped = stripped.strip()
    try:
        parsed = json.loads(stripped)
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    queries: list[str] = []
    seen: set[str] = set()
    for item in parsed:
        if not isinstance(item, str):
            continue
        cleaned = clean_query(item)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            queries.append(cleaned)
        if len(queries) >= MAX_QUERIES:
            break
    return queries


async def rewrite_search_queries(
    gateway: Any,
    raw_query: str,
    *,
    allowed_targets: frozenset[str] = frozenset(),
    run_id: str = "",
    owner_id: str = "",
    task_id: str = "",
    step_id: str = "",
    privacy: str = "private",
) -> list[str]:
    """把口语化查询改写为关键词查询列表；任何失败降级为 [原始查询]，绝不抛异常。

    复用对话网关（与回答同一策略与出站约束）：改写请求自身经 ModelGateway
    出站策略评估；网关无 generate 能力或调用异常时不阻断搜索。
    """
    raw = str(raw_query or "").strip()
    fallback = [clean_query(raw)] if raw else []
    generate = getattr(gateway, "generate", None)
    if gateway is None or generate is None or not raw:
        return fallback
    request = ModelRequest(
        request_id=run_id,
        purpose="chat-query-rewrite",
        privacy=DataLevel.PERSONAL if privacy == "private" else DataLevel.PUBLIC,
        context=ContextSegments(
            goal=QUERY_REWRITE_INSTRUCTIONS,
            recent=({"role": "user", "content": raw},),
        ),
        allowed_targets=allowed_targets,
        owner_id=owner_id,
        task_id=task_id,
        step_id=step_id,
    )
    try:
        result = await generate(request)
    except Exception:  # noqa: BLE001 —— 改写失败诚实降级，不阻断搜索
        return fallback
    queries = parse_queries(getattr(result, "text", "") or "")
    return queries or fallback
