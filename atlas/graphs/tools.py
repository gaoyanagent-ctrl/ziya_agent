"""确定性假工具注册表（M03 / W03）。

工单要求「先接确定性假工具，再接真实适配器」：本模块工具全部无副作用、
结果由参数与尝试次数确定性决定，供 AT03 验收与故障注入使用。
真实工具（浏览器、编译、外发等）随 W04/W07 接入，并必须经过策略引擎（W05）。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any


class ToolError(Exception):
    """工具执行失败：code 机器可读；retryable 表示临时性错误。"""

    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class TransientToolError(ToolError):
    """临时性只读错误：可退避重试（§3.2 第 5 条）。"""

    def __init__(self, code: str, message: str, *, retry_after: float | None = None):
        super().__init__(code, message, retryable=True)
        self.retry_after = retry_after


class UnknownEffectError(ToolError):
    """写操作已发出但结果未知：不得重试，进入核查（NEEDS_REVIEW）。"""

    def __init__(self, code: str, message: str):
        super().__init__(code, message, retryable=False)


@dataclass(frozen=True)
class FakeTool:
    name: str
    read_only: bool
    heavy: bool = False  # 重任务：占用 heavy 槽位
    requires_approval: bool = False  # 需审批：走审批中断链路（W05 策略）
    effect: str = ""  # 对应策略引擎 ActionEffect（审批路径使用）


TOOLS: dict[str, FakeTool] = {
    t.name: t
    for t in [
        FakeTool("fake.read", read_only=True),
        FakeTool("fake.echo", read_only=True),
        FakeTool(
            "fake.write_workspace",
            read_only=False,
            requires_approval=True,
            effect="write_workspace",
        ),
        # L3 效果（modify_branch）触发审批且无需重新认证：AT03 中断/恢复链路用
        FakeTool(
            "fake.approved_write",
            read_only=False,
            requires_approval=True,
            effect="modify_branch",
        ),
        FakeTool("fake.heavy_build", read_only=False, heavy=True),
        FakeTool("fake.flaky_read", read_only=True),
        FakeTool("fake.unknown_write", read_only=False),
    ]
}


def tool_names() -> frozenset[str]:
    return frozenset(TOOLS)


def _digest(args: dict[str, Any]) -> str:
    raw = json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


async def run_tool(tool: FakeTool, args: dict[str, Any], attempt: int) -> dict[str, Any]:
    """执行假工具。attempt 为第几次尝试（1 起），用于确定性的失败注入。

    约定：args 中 "fail_times"（int）表示前 N 次尝试抛临时错误（仅只读工具有效）；
    "unknown_effect"（true）表示抛 UnknownEffectError（仅写工具有效）。
    """
    fail_times = int(args.get("fail_times") or 0)
    if tool.name == "fake.flaky_read" and attempt <= fail_times:
        raise TransientToolError(
            "TOOL_TRANSIENT", f"临时错误（第 {attempt} 次尝试）", retry_after=None
        )
    if tool.name == "fake.unknown_write" and args.get("unknown_effect"):
        raise UnknownEffectError("TOOL_UNKNOWN_EFFECT", "写操作已发出但结果未知")
    if not tool.read_only and fail_times and attempt <= fail_times:
        # 写工具不套用重试策略；此处仅用于故障注入未知效果之外的失败
        raise ToolError("TOOL_FAILED", f"写工具失败（第 {attempt} 次尝试）")
    return {
        "tool": tool.name,
        "attempt": attempt,
        "result_digest": _digest(args),
        "note": "确定性假工具结果（W03）；真实回执随 W07 接入",
    }
