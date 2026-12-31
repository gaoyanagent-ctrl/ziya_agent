"""图运行时回调（M03 / W03）。

图节点不直接触库：副作用（事件、槽位、审批、外发）全部经 Worker 注入的
回调完成，回调内部执行 fencing 校验与事务纪律。测试可注入替身。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

# check_control 返回值约定
CONTROL_OK = ""
CONTROL_PAUSE = "pause"
CONTROL_CANCEL = "cancel"
CONTROL_CANCEL_UNKNOWN = "cancel_unknown"


@dataclass
class GraphRuntime:
    """Worker 注入的运行时能力集合。"""

    #: 栅栏式步骤进度提交（事件 + 检查点引用，同一事务）
    emit_step: Callable[[dict[str, Any]], Awaitable[None]]
    #: 步骤边界控制检查：返回 ""/pause/cancel/cancel_unknown
    check_control: Callable[[], Awaitable[str]] = field(
        default=lambda: _always(CONTROL_OK)  # type: ignore[arg-type]
    )
    now: Callable[[], datetime] = field(default=lambda: datetime.now())
    #: heavy 槽位申请（先申请后启动）；None 表示不启用槽位
    slot_acquire: Callable[[str], Awaitable[bool]] | None = None
    slot_release: Callable[[str], Awaitable[bool]] | None = None
    #: 审批请求（幂等、稳定键；内部完成 WAITING_APPROVAL 转换）
    request_approval: Callable[..., Awaitable[dict[str, Any]]] | None = None
    #: 审批记录查询（恢复时服务端生成恢复消息的依据）
    get_approval: Callable[[str], Awaitable[dict[str, Any] | None]] = field(
        default=lambda _aid: _always(None)  # type: ignore[arg-type]
    )
    #: 批准后外部执行（操作账本 ledger-first，至多一次）
    #: 批准后外部执行：接收审批 id 与完整提案上下文（操作账本 ledger-first）
    execute_approved: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None
    #: 退避睡眠（测试注入快速替身）
    sleep: Callable[[float], Awaitable[None]] = field(default=asyncio.sleep)
    #: 对话网关（W17 chat 图专用；None → 图诚实失败 MODEL_GATEWAY_UNAVAILABLE）
    chat_gateway: Any = None
    #: chat 出站获准目标域名（供应商域并集；空集 = 网关默认拒绝）
    chat_allowed_targets: frozenset[str] = frozenset()
    #: W20 对话图联网搜索源：Worker 校验同意（task.created public_search）后注入；
    #: None = 本轮不搜索（搜索节点直通）
    chat_search_source: Any = None
    #: W20 对话图搜索结果正文抓取器（HttpFetchAdapter 契约；None = 仅用搜索摘要）
    chat_search_fetch: Any = None


async def _always(value: Any) -> Any:
    return value
