"""工具网关（W07 应用层）：ToolPort 实现，工具调用的唯一入口。

前置检查顺序（ADR-0008 第 3 条，任一失败 → REJECTED 且零下游触达）：
描述符与版本 → 技能允许列表 → 作用域 → 参数 JSON Schema → PolicyPort。
- secret 数据等级在网关入口拒绝（与模型网关一致，HARD_DENY_SECRET_DATA）。
- 超时：asyncio.wait_for(descriptor.timeout_seconds)；超时取消 handler → TIMEOUT。
- 写效果未知（ToolUnknownEffectError）→ NEEDS_REVIEW，不得重试（与 W03/W05 一致）。
- 审批消费不在本网关：NEEDS_APPROVAL 时由图编排层走 W05 ApprovalService
  （execute_approved）后再来调用（如实标记：图联动随后续工单）。
- 只读样例工具 external_receipt=None（无出站；如实标记）。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable

import jsonschema
from jsonschema import ValidationError
from jsonschema.exceptions import SchemaError

from atlas.adapters.tools.errors import ToolUnknownEffectError
from atlas.domain.policy import (
    ActionProposal,
    DataLevel,
    PolicyContext,
    PolicyDecision,
)
from atlas.domain.tools import (
    RestrictedContext,
    ToolCall,
    ToolDescriptor,
    ToolErrorCode,
    ToolEvidence,
    ToolResult,
    ToolStatus,
    ToolUsage,
    args_digest,
    content_digest,
)
from atlas.ports.policy import PolicyPort
from atlas.ports.tools import ToolRegistryPort


class ToolGateway:
    """工具网关：注册表 + 策略端口 + handler 分发。"""

    def __init__(
        self,
        registry: ToolRegistryPort,
        policy: PolicyPort,
        *,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self._registry = registry
        self._policy = policy
        self._monotonic = monotonic

    async def invoke(self, call: ToolCall, context: RestrictedContext) -> ToolResult:
        # 0. secret 数据等级入口拒绝（与模型网关一致）
        if context.data_level is DataLevel.SECRET:
            return self._rejected(
                call,
                ToolErrorCode.POLICY_DENIED,
                "secret 数据等级禁止进入工具路径（HARD_DENY_SECRET_DATA）",
                reasons=["HARD_DENY_SECRET_DATA"],
            )

        # 1. 描述符与版本
        descriptor = self._registry.get(call.tool)
        if descriptor is None:
            return self._rejected(call, ToolErrorCode.UNKNOWN_TOOL, f"工具未注册：{call.tool}")
        if call.tool_version and descriptor.version != call.tool_version:
            return self._rejected(
                call,
                ToolErrorCode.VERSION_MISMATCH,
                f"工具版本不符：{call.tool} 注册 {descriptor.version}，调用 {call.tool_version}",
            )

        # 2. 技能允许列表（技能发起的调用必须落在其固定版本的 allowed_tools 内）
        if context.skill_allowed_tools is not None and call.tool not in context.skill_allowed_tools:
            return self._rejected(
                call,
                ToolErrorCode.SKILL_NOT_ALLOWED,
                f"工具 {call.tool} 不在技能 {context.skill_slug or ''} 的允许列表内",
            )

        # 3. 作用域
        missing = descriptor.required_scopes - context.scopes
        if missing:
            return self._rejected(
                call,
                ToolErrorCode.SCOPE_MISSING,
                f"缺少作用域：{', '.join(sorted(missing))}",
            )

        # 4. 参数 JSON Schema
        schema_error = self._validate_args(call, descriptor)
        if schema_error is not None:
            return self._rejected(call, ToolErrorCode.ARGS_SCHEMA_INVALID, schema_error)

        # 5. 策略评估（W05 冻结：必经 PolicyPort；DENY/NEEDS_APPROVAL 零下游）
        effect = descriptor.effect
        risk = descriptor.effective_risk
        if effect is None or risk is None:
            # 注册校验已拦截（UNKNOWN_EFFECT/UNKNOWN_RISK）；防御性诚实失败
            return self._rejected(
                call, ToolErrorCode.UNKNOWN_EFFECT, "描述符缺失效果/风险（注册时应已拦截）"
            )
        proposal = ActionProposal(
            tool=call.tool,
            tool_version=descriptor.version,
            effect=effect,
            risk=risk,
            target=descriptor.target or f"local://{call.tool}",
            data_level=context.data_level,
            params=call.args,
            content_checksum=args_digest(call.args),
        )
        policy_context = PolicyContext(
            owner_id=context.owner_id,
            task_id=context.task_id,
            step_id=context.step_id,
            project_privacy=context.project_privacy,
            allowed_tools=(
                context.skill_allowed_tools
                if context.skill_allowed_tools is not None
                else self._registry.names()
            ),
            budget_exceeded=context.budget_exceeded,
            quota_ok=context.quota_ok,
            preauthorized=context.preauthorized,
        )
        outcome = await self._policy.evaluate(proposal, policy_context)
        if outcome.decision is PolicyDecision.DENY:
            return self._rejected(
                call,
                ToolErrorCode.POLICY_DENIED,
                "策略拒绝：" + ", ".join(outcome.reasons),
                reasons=outcome.reasons,
            )
        if outcome.decision is PolicyDecision.NEEDS_APPROVAL:
            return self._rejected(
                call,
                ToolErrorCode.APPROVAL_REQUIRED,
                "需要审批：" + ", ".join(outcome.reasons),
                reasons=outcome.reasons,
            )

        # 6. 执行（超时取消 handler）
        handler = self._registry.handler_of(call.tool)
        if handler is None:  # 注册表内部不一致：诚实失败
            return self._rejected(call, ToolErrorCode.UNKNOWN_TOOL, f"工具无处理函数：{call.tool}")

        started = self._monotonic()
        try:
            result = await asyncio.wait_for(
                handler(call.args, context), timeout=descriptor.timeout_seconds
            )
        except TimeoutError:
            duration_ms = int((self._monotonic() - started) * 1000)
            return ToolResult(
                status=ToolStatus.TIMEOUT,
                tool=call.tool,
                tool_version=descriptor.version,
                usage=ToolUsage(duration_ms=duration_ms),
                error={
                    "code": str(ToolErrorCode.TIMEOUT),
                    "message": f"工具执行超时（{descriptor.timeout_seconds}s）",
                },
            )
        except ToolUnknownEffectError as exc:
            # 写效果未知：不得重试，进入核查（与 W03/W05 一致）
            duration_ms = int((self._monotonic() - started) * 1000)
            return ToolResult(
                status=ToolStatus.NEEDS_REVIEW,
                tool=call.tool,
                tool_version=descriptor.version,
                usage=ToolUsage(duration_ms=duration_ms),
                error={
                    "code": str(ToolErrorCode.TOOL_FAILED),
                    "message": f"写效果未知，需核查：{exc}",
                    "retry_after": exc.retry_after,
                },
            )
        except Exception as exc:  # 工具异常统一转 FAILED（不泄露栈信息）
            duration_ms = int((self._monotonic() - started) * 1000)
            return ToolResult(
                status=ToolStatus.FAILED,
                tool=call.tool,
                tool_version=descriptor.version,
                usage=ToolUsage(duration_ms=duration_ms),
                error={"code": str(ToolErrorCode.TOOL_FAILED), "message": str(exc)},
            )

        # 7. 成功：证据引用 + 用量（只读样例无 external_receipt，如实标记）
        duration_ms = int((self._monotonic() - started) * 1000)
        payload_json = json.dumps(result, sort_keys=True, ensure_ascii=False)
        return ToolResult(
            status=ToolStatus.SUCCEEDED,
            tool=call.tool,
            tool_version=descriptor.version,
            evidence=(
                ToolEvidence(
                    kind="tool_output",
                    locator=f"tool://{call.tool}",
                    digest=content_digest(payload_json),
                    detail="小结果内联（payload）；大结果走 data_ref 随 W10",
                ),
            ),
            usage=ToolUsage(duration_ms=duration_ms),
            payload=result,
        )

    def _validate_args(self, call: ToolCall, descriptor: ToolDescriptor) -> str | None:
        try:
            jsonschema.validate(instance=call.args, schema=descriptor.input_schema)
        except ValidationError as exc:
            return f"参数不符合 schema：{exc.message}"
        except SchemaError as exc:
            return f"工具 schema 非法：{exc.message}"
        return None

    def _rejected(
        self,
        call: ToolCall,
        code: ToolErrorCode,
        message: str,
        *,
        reasons: list[str] | None = None,
    ) -> ToolResult:
        error: dict[str, object] = {"code": str(code), "message": message}
        if reasons:
            error["reasons"] = reasons
        return ToolResult(
            status=ToolStatus.REJECTED,
            tool=call.tool,
            tool_version=call.tool_version,
            error=error,
        )
