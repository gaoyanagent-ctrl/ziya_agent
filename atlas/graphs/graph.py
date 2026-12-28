"""主图（M03 / W03；Atlas-02 §3.2）。

节点划分（§3.2 第 6 条：审批请求创建、中断、外部执行拆成独立节点）：
- validate：计划校验（无环、工具存在、参数合法）；失败直接 finish
- step：步骤边界控制检查 → 限额 → 循环保护 → 槽位申请 → 执行（只读退避重试）
- approval_request：审批请求创建（稳定键、幂等；中断前写入）
- interrupt_wait：图中断等待审批；恢复消息由服务端生成
- approval_check：恢复后核对审批状态（服务端依据，非客户端传入）
- execute_external：批准后外部执行（操作账本 ledger-first，至多一次）
- finish：终态归一

按 kind 分派（§3.2 第 4 条）：W03 各 kind 共用步骤执行骨架（确定性假工具）；
W04/W07 接真实工具后按 chat/research/knowledge/build/learn 分派子图。
"""

from __future__ import annotations

import time
from typing import Any

from langgraph.graph import END, StateGraph
from langgraph.types import interrupt

from atlas.domain.policy import ApprovalState
from atlas.graphs.limits import (
    DEFAULT_LIMITS,
    Limits,
    backoff_seconds,
    check_limits,
    should_exit_repeated,
    tool_key,
)
from atlas.graphs.plan import validate_plan
from atlas.graphs.runtime import (
    CONTROL_CANCEL,
    CONTROL_CANCEL_UNKNOWN,
    CONTROL_PAUSE,
    GraphRuntime,
)
from atlas.graphs.state import AtlasGraphState
from atlas.graphs.tools import (
    TOOLS,
    FakeTool,
    ToolError,
    TransientToolError,
    UnknownEffectError,
    run_tool,
)


def _err(code: str, message: str, step_id: str = "") -> dict:
    return {"code": code, "message": message, "step_id": step_id}


def build_graph(
    runtime: GraphRuntime,
    *,
    checkpointer: Any = None,
    graph_version: str = "w03-1",
    tools: dict[str, FakeTool] | None = None,
    limits: Limits = DEFAULT_LIMITS,
):
    """构建编译后的主图。checkpointer 由 Worker 注入（PostgresSaver，thread_id=run.id）。"""
    tool_registry = tools if tools is not None else TOOLS
    allowed = frozenset(tool_registry)

    async def validate(state: AtlasGraphState) -> dict:
        plan = state.get("plan") or []
        errors = validate_plan(plan, allowed)
        if errors:
            return {"errors": errors, "outcome": "invalid_plan"}
        updates: dict[str, Any] = {
            "errors": [],
            "cursor": 0,
            "model_calls": 0,
            "tool_steps": 0,
            "repair_rounds": 0,
            "repeated_count": 0,
            "loop_anchor_cursor": 0,
            "last_tool_key": "",
            "step_attempts": {},
            "step_results": [],
            "context_refs": state.get("context_refs") or [],
            "tool_result_refs": [],
            "outcome": "",
            "deferred": "",
            "route_hint": "",
            "remaining_steps": len(plan),
        }
        if not state.get("deadline"):
            updates["deadline"] = time.time() + limits.max_active_seconds
        return updates

    async def step(state: AtlasGraphState) -> dict:
        plan = state.get("plan") or []
        cursor = int(state.get("cursor") or 0)
        if cursor >= len(plan):
            return {"outcome": "succeeded"}
        step_def = plan[cursor]
        step_id = str(step_def.get("step_id", ""))
        # 1) 步骤边界控制检查：暂停时不启动新工具（AT03 通过条件）
        control = await runtime.check_control()
        if control == CONTROL_PAUSE:
            # 暂停 = 图中断（非终局）：检查点保留位置、不启动新工具；
            # 恢复后由服务端生成恢复消息，节点从头重执行
            interrupt(
                {
                    "reason": "pause",
                    "step_id": step_id,
                    "task_id": state.get("task_id", ""),
                }
            )
            return {"route_hint": "step"}  # 理论不达：interrupt 挂起
        if control == CONTROL_CANCEL:
            return {"outcome": "cancelled"}
        if control == CONTROL_CANCEL_UNKNOWN:
            return {"outcome": "cancel_unknown"}
        # 2) 限额检查（§3.2 第 5 条）
        reason = check_limits(state, limits, runtime.now().timestamp())
        if reason:
            return {
                "outcome": "failed",
                "errors": [
                    *(state.get("errors") or []),
                    _err(reason, "执行限额超限", step_id),
                ],
            }
        # 3) 循环保护：连续相同工具参数且没有新增结果时退出并报告
        # 计数口径：同一步骤的退避重试不计入（重试上限由 read_retry_max 控制）；
        # 相同工具键但游标已推进（确有新增结果）时重新计数。
        key = tool_key(step_def)
        attempts_pre = dict(state.get("step_attempts") or {})
        is_retry = int(attempts_pre.get(step_id, 0)) > 0
        prev_key = str(state.get("last_tool_key") or "")
        prev_repeated = int(state.get("repeated_count") or 0)
        anchor_cursor = int(state.get("loop_anchor_cursor") or 0)
        if prev_key == key and not is_retry and cursor > anchor_cursor:
            prev_repeated = 0  # 游标已推进：上一次同键调用确有结果，重新计数
        repeated = prev_repeated if is_retry else (prev_repeated + 1 if prev_key == key else 1)
        if not is_retry and should_exit_repeated(
            {"last_tool_key": prev_key, "repeated_count": prev_repeated}, limits, key
        ):
            return {
                "outcome": "failed",
                "errors": [
                    *(state.get("errors") or []),
                    _err("REPEAT_LOOP", "连续相同工具参数且无新增结果，退出并报告", step_id),
                ],
            }
        updates: dict[str, Any] = {
            "last_tool_key": key,
            "repeated_count": repeated,
            "loop_anchor_cursor": cursor,
        }
        tool = tool_registry[str(step_def.get("tool", ""))]
        # 4) 审批路径：独立节点（请求创建 → 中断 → 外部执行）
        if tool.requires_approval:
            if runtime.request_approval is None:
                return {
                    **updates,
                    "outcome": "failed",
                    "errors": [
                        *(state.get("errors") or []),
                        _err("APPROVAL_UNAVAILABLE", "审批通道未接入", step_id),
                    ],
                }
            return {**updates, "route_hint": "approval_request"}
        # 5) 重任务：先申请后启动；无槽位延迟排队（禁止忙等）
        slot_acquired = False
        if tool.heavy and runtime.slot_acquire is not None:
            slot_acquired = await runtime.slot_acquire("heavy")
            if not slot_acquired:
                # 延迟 = 图中断（与暂停/审批同构）：检查点保留位置，
                # Worker 收尾为延迟排队（RETRY_WAIT + 未来 available_at），恢复后重跑本步骤
                interrupt(
                    {
                        "reason": "defer",
                        "deferred": "no_slot",
                        "step_id": step_id,
                        "task_id": state.get("task_id", ""),
                    }
                )
                return {"route_hint": "step"}  # 理论不达：interrupt 挂起
        # 6) 执行：只读临时错误退避重试；写效果未知进入核查
        attempts = dict(state.get("step_attempts") or {})
        attempt_no = int(attempts.get(step_id, 0)) + 1
        args = dict(step_def.get("args") or {})
        try:
            result = await run_tool(tool, args, attempt_no)
        except UnknownEffectError as exc:
            if slot_acquired and runtime.slot_release is not None:
                await runtime.slot_release("heavy")
            return {
                **updates,
                "outcome": "needs_review",
                "errors": [*(state.get("errors") or []), _err(exc.code, exc.message, step_id)],
            }
        except TransientToolError as exc:
            if slot_acquired and runtime.slot_release is not None:
                await runtime.slot_release("heavy")
            if tool.read_only and attempt_no <= limits.read_retry_max:
                # 退避 2、8 秒加抖动；真实工具的 Retry-After 以 W07 接入为准
                wait_s = backoff_seconds(attempt_no, limits, jitter=limits.retry_jitter_max)
                await runtime.sleep(wait_s)
                attempts[step_id] = attempt_no
                return {**updates, "step_attempts": attempts, "route_hint": "step"}
            return {
                **updates,
                "outcome": "failed",
                "errors": [*(state.get("errors") or []), _err(exc.code, exc.message, step_id)],
            }
        except ToolError as exc:
            if slot_acquired and runtime.slot_release is not None:
                await runtime.slot_release("heavy")
            return {
                **updates,
                "outcome": "failed",
                "errors": [*(state.get("errors") or []), _err(exc.code, exc.message, step_id)],
            }
        # 成功：记录结果、推进游标、栅栏式步骤事件
        if slot_acquired and runtime.slot_release is not None:
            await runtime.slot_release("heavy")
        attempts[step_id] = attempt_no
        new_cursor = cursor + 1
        await runtime.emit_step(
            {
                "step_id": step_id,
                "tool": tool.name,
                "attempt": attempt_no,
                "cursor": new_cursor,
                "heavy": tool.heavy,
                "graph_version": graph_version,
                "remaining_steps": len(plan) - new_cursor,
            }
        )
        return {
            **updates,
            "step_attempts": attempts,
            "cursor": new_cursor,
            "tool_steps": int(state.get("tool_steps") or 0) + 1,
            "tool_result_refs": [
                *(state.get("tool_result_refs") or []),
                f"inline:{step_id}",
            ],
            "step_results": [
                *(state.get("step_results") or []),
                {"step_id": step_id, "tool": tool.name, "result": result},
            ],
            "remaining_steps": len(plan) - new_cursor,
            "route_hint": "step",
        }

    async def approval_request(state: AtlasGraphState) -> dict:
        plan = state.get("plan") or []
        cursor = int(state.get("cursor") or 0)
        step_def = plan[cursor]
        step_id = str(step_def.get("step_id", ""))
        tool = tool_registry[str(step_def.get("tool", ""))]
        # 中断前写入采用稳定键：request_approval 幂等（同键同摘要返回原审批）
        request_fn = runtime.request_approval
        if request_fn is None:  # 理论不达：step 节点路由前已检查
            return {
                "outcome": "failed",
                "errors": [
                    *(state.get("errors") or []),
                    _err("APPROVAL_UNAVAILABLE", "审批通道未接入", step_id),
                ],
            }
        rec = await request_fn(
            task_id=str(state.get("task_id", "")),
            owner_id=str(state.get("owner_id", "")),
            step_id=step_id,
            tool=tool.name,
            effect=tool.effect,
            args=dict(step_def.get("args") or {}),
        )
        return {
            "approval_ref": f"{step_id}:{rec.get('approval_id', '')}",
            "route_hint": "interrupt",
        }

    async def interrupt_wait(state: AtlasGraphState) -> dict:
        # 恢复消息由服务端（Worker）生成；客户端不得直接传入任意图状态
        payload = interrupt(
            {
                "approval_ref": state.get("approval_ref", ""),
                "task_id": state.get("task_id", ""),
                "reason": "approval",
            }
        )
        return {
            "interrupt_payload": payload if isinstance(payload, dict) else {},
            "route_hint": "check",
        }

    async def approval_check(state: AtlasGraphState) -> dict:
        ref = str(state.get("approval_ref") or "")
        approval_id = ref.split(":", 1)[1] if ":" in ref else ""
        rec = None
        if approval_id and runtime.get_approval is not None:
            rec = await runtime.get_approval(approval_id)
        state_name = str((rec or {}).get("state", ""))
        if state_name == ApprovalState.APPROVED.value:
            return {"route_hint": "execute"}
        if state_name == ApprovalState.PENDING.value:
            # 仍未决策（异常路径）：再次中断等待；恢复消息仍由服务端生成
            interrupt(
                {
                    "approval_ref": ref,
                    "task_id": state.get("task_id", ""),
                    "reason": "approval_pending",
                }
            )
            return {"route_hint": "check"}  # 理论不达：interrupt 会挂起
        if state_name == ApprovalState.REJECTED.value:
            return {"outcome": "rejected", "route_hint": "finish"}
        # EXPIRED / 记录缺失：失败而非静默放行（诚实失败）
        return {
            "outcome": "failed",
            "errors": [
                *(state.get("errors") or []),
                _err("APPROVAL_STATE_UNKNOWN", f"审批状态不可执行：{state_name or '缺失'}"),
            ],
            "route_hint": "finish",
        }

    async def execute_external(state: AtlasGraphState) -> dict:
        ref = str(state.get("approval_ref") or "")
        approval_id = ref.split(":", 1)[1] if ":" in ref else ""
        plan = state.get("plan") or []
        cursor = int(state.get("cursor") or 0)
        step_def = plan[cursor] if cursor < len(plan) else {}
        step_id = str(step_def.get("step_id", ""))
        step_tool_name = str(step_def.get("tool", ""))
        tool_def = tool_registry.get(step_tool_name)
        if runtime.execute_approved is None or not approval_id:
            return {
                "outcome": "failed",
                "errors": [
                    *(state.get("errors") or []),
                    _err("APPROVAL_UNAVAILABLE", "审批执行通道未接入", step_id),
                ],
            }
        # 恢复执行需要完整提案上下文：与 approval_request 相同方式确定性重建，
        # 摘要绑定校验由操作账本（W05）完成
        context = {
            "task_id": str(state.get("task_id", "")),
            "owner_id": str(state.get("owner_id", "")),
            "step_id": step_id,
            "tool": step_tool_name,
            "effect": tool_def.effect if tool_def else "",
            "args": dict(step_def.get("args") or {}),
        }
        try:
            receipt = await runtime.execute_approved(approval_id, context)
        except Exception as exc:  # ApprovalError 等：按错误码分派
            code = str(getattr(exc, "code", "APPROVAL_EXECUTE_FAILED"))
            if code == "OPERATION_NEEDS_REVIEW":
                return {
                    "outcome": "needs_review",
                    "errors": [*(state.get("errors") or []), _err(code, str(exc), step_id)],
                }
            return {
                "outcome": "failed",
                "errors": [*(state.get("errors") or []), _err(code, str(exc), step_id)],
            }
        await runtime.emit_step(
            {
                "step_id": step_id,
                "tool": str((receipt or {}).get("tool", "")),
                "external": True,
                "operation_state": str((receipt or {}).get("operation_state", "")),
                "graph_version": graph_version,
            }
        )
        new_cursor = cursor + 1
        return {
            "cursor": new_cursor,
            "tool_steps": int(state.get("tool_steps") or 0) + 1,
            "step_results": [
                *(state.get("step_results") or []),
                {
                    "step_id": step_id,
                    "tool": str((receipt or {}).get("tool", "")),
                    "receipt": receipt,
                },
            ],
            "remaining_steps": len(plan) - new_cursor,
            "route_hint": "step",
        }

    async def finish(state: AtlasGraphState) -> dict:
        return {}

    def route_after_validate(state: AtlasGraphState) -> str:
        return "finish" if state.get("outcome") else "step"

    def route_after_step(state: AtlasGraphState) -> str:
        if state.get("outcome"):
            return "finish"
        return str(state.get("route_hint") or "step")

    def route_after_approval_check(state: AtlasGraphState) -> str:
        if state.get("outcome"):
            return "finish"
        return "execute_external"

    def route_after_execute(state: AtlasGraphState) -> str:
        if state.get("outcome"):
            return "finish"
        return "step"

    builder = StateGraph(AtlasGraphState)
    builder.add_node("validate", validate)
    builder.add_node("step", step)
    builder.add_node("approval_request", approval_request)
    builder.add_node("interrupt_wait", interrupt_wait)
    builder.add_node("approval_check", approval_check)
    builder.add_node("execute_external", execute_external)
    builder.add_node("finish", finish)
    builder.set_entry_point("validate")
    builder.add_conditional_edges(
        "validate", route_after_validate, {"step": "step", "finish": "finish"}
    )
    builder.add_conditional_edges(
        "step",
        route_after_step,
        {"step": "step", "approval_request": "approval_request", "finish": "finish"},
    )
    builder.add_edge("approval_request", "interrupt_wait")
    builder.add_edge("interrupt_wait", "approval_check")
    builder.add_conditional_edges(
        "approval_check",
        route_after_approval_check,
        {"execute_external": "execute_external", "finish": "finish"},
    )
    builder.add_conditional_edges(
        "execute_external", route_after_execute, {"step": "step", "finish": "finish"}
    )
    builder.add_edge("finish", END)
    return builder.compile(checkpointer=checkpointer)


def register_default() -> None:
    from atlas.graphs import registry

    registry.register("w03-1", build_graph)


register_default()
