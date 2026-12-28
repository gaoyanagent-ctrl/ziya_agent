"""模型网关应用服务（M04 / W04）：三模式路由、出站策略评估、上下文预算、用量与错误映射。

安全边界（不得降级）：
- 所有出站必经 PolicyPort 评估（W05 冻结，ADR-0005/0007）；DENY 零出站。
- secret 在网关入口拒绝；personal/confidential 永不路由到云供应商（数据边界硬过滤）。
- 格式类错误修正最多一次，超过按次数停止；private 模式不自动转云。
- 网关本身不执行任何工具：只产出经 schema 验证的 ToolProposal（W07 职责）。
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime

from atlas.domain.model_gateway import (
    FORMAT_REPAIR_LIMIT,
    MODEL_GATEWAY_TOOL,
    PRIVATE_MODE_RETRY_LIMIT,
    RATE_LIMIT_RETRY_LIMIT,
    RETRY_BACKOFF_BASE_SECONDS,
    CandidateRejection,
    ContextBudgetPlan,
    GatewayError,
    GatewayErrorCode,
    ModelRequest,
    ModelResult,
    ProviderSpec,
    RoutingLogRecord,
    StreamChunk,
    ToolProposal,
    Usage,
    build_egress_proposal,
    cloud_preauth_digests,
    compute_usage,
    filter_candidates,
    order_candidates,
    plan_context,
)
from atlas.domain.policy import POLICY_VERSION, DataLevel, PolicyContext, PolicyDecision
from atlas.ports.model_gateway import ProviderAdapter, ProviderGeneration, UsageSink
from atlas.ports.policy import PolicyPort


def _validate_schema(instance: object, schema: dict) -> tuple[bool, str]:
    """JSON Schema 验证（jsonschema 惰性导入，保持模块可测）。"""

    import jsonschema

    try:
        jsonschema.validate(instance, schema)
        return True, ""
    except jsonschema.ValidationError as exc:
        return False, str(exc.message)[:300]


class ModelGateway:
    """ModelPort 实现：generate / stream。

    组合方式：注册表（受信配置）+ 适配器映射 + PolicyPort + 用量汇；
    sleep 可注入以便测试退避语义（默认 asyncio.sleep）。
    """

    def __init__(
        self,
        *,
        specs: Sequence[ProviderSpec],
        adapters: Mapping[str, ProviderAdapter],
        policy: PolicyPort,
        usage_sink: UsageSink,
        preauthorized: frozenset[str] | None = None,
        allowed_tools: frozenset[str] = frozenset({MODEL_GATEWAY_TOOL}),
        default_project_privacy: str = "private",
        sleep: Callable[[float], Awaitable[None]] | None = None,
        now: Callable[[], datetime] | None = None,
    ):
        self._specs = {spec.provider_id: spec for spec in specs}
        self._adapters = dict(adapters)
        self._policy = policy
        self._usage_sink = usage_sink
        self._preauthorized = (
            cloud_preauth_digests(list(specs), POLICY_VERSION)
            if preauthorized is None
            else preauthorized
        )
        self._allowed_tools = allowed_tools
        self._default_project_privacy = default_project_privacy
        self._sleep = sleep
        self._now = now

    # ------------------------------------------------------------------ 内部
    async def _record(
        self,
        request: ModelRequest,
        *,
        candidates: tuple[str, ...],
        rejections: tuple[CandidateRejection, ...],
        chosen_provider: str | None,
        chosen_model: str | None,
        policy_decision: str | None,
        policy_reasons: tuple[str, ...],
        outcome: str,
        error_code: str | None,
        attempts: int,
        latency_ms: int | None,
        usage: Usage | None,
        degrade_reason: str | None,
        egress_target: str | None,
    ) -> None:
        record = RoutingLogRecord(
            request_id=request.request_id,
            recorded_at=datetime.now(UTC) if self._now is None else self._now(),
            mode=str(request.mode),
            privacy=str(request.privacy),
            owner_id=request.owner_id,
            task_id=request.task_id,
            step_id=request.step_id,
            candidates=candidates,
            rejections=tuple((r.provider_id, r.reason) for r in rejections),
            chosen_provider=chosen_provider,
            chosen_model=chosen_model,
            # egress_target 语义：实际发生（或尝试）出站的域名；策略拦截等未出站场景为 None
            egress_target=egress_target,
            policy_decision=policy_decision,
            policy_reasons=policy_reasons,
            outcome=outcome,
            error_code=error_code,
            attempts=attempts,
            latency_ms=latency_ms,
            usage=usage,
            degrade_reason=degrade_reason,
        )
        await self._usage_sink.record(record)

    def _policy_context(self, request: ModelRequest) -> PolicyContext:
        return PolicyContext(
            owner_id=request.owner_id,
            task_id=request.task_id,
            step_id=request.step_id,
            # 项目隐私由工作图挂接时以真实值注入（W06/W14）；默认 private 为保守缺省
            project_privacy=self._default_project_privacy,
            allowed_tools=self._allowed_tools,
            quota_ok=True,
            preauthorized=self._preauthorized,
            policy_version=POLICY_VERSION,
        )

    def _adapter_for(self, spec: ProviderSpec) -> ProviderAdapter:
        adapter = self._adapters.get(spec.provider_id)
        if adapter is None:
            raise GatewayError(
                GatewayErrorCode.PROVIDER_UNAVAILABLE,
                f"供应商 {spec.provider_id} 无适配器",
                retryable=False,
            )
        return adapter

    # ------------------------------------------------------------ 重试与修正
    async def _backoff(self, attempt: int) -> None:
        if self._sleep is not None:
            await self._sleep(RETRY_BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)))

    async def _call_with_retry(
        self,
        *,
        spec: ProviderSpec,
        request: ModelRequest,
        model_id: str,
        plan: ContextBudgetPlan,
        mode_private: bool,
    ) -> tuple[ProviderGeneration, str | None]:
        """单次候选调用：可重试错误指数退避；按次数停止（ADR-0007 第 7 条）。

        返回 (生成结果, 格式修正说明)——修正由 _generate_validated 内部处理，
        此处只负责传输层重试。
        """

        adapter = self._adapter_for(spec)
        limit = PRIVATE_MODE_RETRY_LIMIT if mode_private else RATE_LIMIT_RETRY_LIMIT
        max_tokens = plan.reserved_output_tokens if request.token_budget else None
        last_error: GatewayError | None = None
        for attempt in range(1, limit + 1):
            try:
                generation = await self._generate_validated(
                    adapter=adapter,
                    spec=spec,
                    request=request,
                    model_id=model_id,
                    plan=plan,
                    max_tokens=max_tokens,
                )
                return generation, None
            except GatewayError as exc:
                last_error = exc
                if not exc.retryable or attempt >= limit:
                    break
                await self._backoff(attempt)
        assert last_error is not None
        if mode_private:
            last_error.details.setdefault("hint", "private 模式不自动转云；超限失败并提示")
        raise last_error

    async def _generate_validated(
        self,
        *,
        adapter: ProviderAdapter,
        spec: ProviderSpec,
        request: ModelRequest,
        model_id: str,
        plan: ContextBudgetPlan,
        max_tokens: int | None,
    ) -> ProviderGeneration:
        """调用 + 输出校验 + 工具提案验证；格式错误修正最多一次（Atlas-02 §M04）。

        校验结果通过 generation 对象本身携带（text/tool_calls 即验证后内容）；
        验证失败按错误映射表抛出，修正指令经 extra_instructions 传回。
        """

        repair_attempts = 0
        extra = ""
        while True:
            generation = await adapter.generate(
                model_id=model_id,
                messages=plan.messages,
                tools=request.tool_schema or None,
                json_mode=request.output_schema is not None,
                timeout_seconds=request.timeout_seconds,
                max_tokens=max_tokens,
                extra_instructions=extra,
            )
            # 空 content 与格式错误必须区分（environment.md：qwen4 推理模型
            # max_tokens 不足时 content 为 null）
            if (
                generation.text is None
                and not generation.tool_calls
                and generation.finish_reason == "length"
            ):
                raise GatewayError(
                    GatewayErrorCode.TOKEN_BUDGET_EXCEEDED,
                    "输出预算不足：推理模型思维链耗尽 max_tokens，请提高 token_budget",
                    retryable=False,
                    details={"finish_reason": "length"},
                )
                # 空 content 且非 length：按格式错误进入修正路径
            failure = self._check_output(generation, request)
            if failure is None:
                return generation
            code, message = failure
            repair_attempts += 1
            if repair_attempts > FORMAT_REPAIR_LIMIT:
                raise GatewayError(
                    code,
                    f"{message}（修正 {FORMAT_REPAIR_LIMIT} 次后仍失败，按次数停止）",
                    retryable=False,
                    details={"attempts": repair_attempts},
                )
            extra = f"你上一次的输出未通过验证：{message}。请严格按要求重新输出，不要解释。"

    @staticmethod
    def _check_output(
        generation: ProviderGeneration, request: ModelRequest
    ) -> tuple[GatewayErrorCode, str] | None:
        """输出校验：返回 (错误码, 说明) 或 None（通过）。"""

        if request.output_schema is not None:
            text = generation.text or ""
            try:
                parsed = json.loads(text)
            except (json.JSONDecodeError, ValueError):
                return GatewayErrorCode.INVALID_OUTPUT_FORMAT, "结构化输出非合法 JSON"
            ok, message = _validate_schema(parsed, request.output_schema)
            if not ok:
                return GatewayErrorCode.INVALID_OUTPUT_FORMAT, f"结构化输出不符合 schema：{message}"

        if not request.tool_schema:
            return None

        schema_by_name = {
            str(t["name"]): t for t in request.tool_schema if isinstance(t, dict) and "name" in t
        }
        if generation.tool_calls:
            for call in generation.tool_calls:
                name = str(call.get("name", ""))
                tool = schema_by_name.get(name)
                if tool is None:
                    return GatewayErrorCode.TOOL_SCHEMA_INVALID, f"工具 {name} 不在 schema 允许列表"
                ok, message = _validate_schema(call.get("args"), tool.get("parameters", {}))
                if not ok:
                    return (
                        GatewayErrorCode.TOOL_SCHEMA_INVALID,
                        f"工具 {name} 参数不符合 schema：{message}",
                    )
            return None

        # 无原生工具调用：仅允许文本解析的 schema 验证动作提案（解析失败修正最多一次）
        text = generation.text or ""
        start = text.find("{")
        if start < 0:
            return GatewayErrorCode.TOOL_SCHEMA_INVALID, "未找到动作提案 JSON"
        depth = 0
        end = -1
        for index in range(start, len(text)):
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
                if depth == 0:
                    end = index + 1
                    break
        if end < 0:
            return GatewayErrorCode.TOOL_SCHEMA_INVALID, "动作提案 JSON 括号不完整"
        try:
            proposal = json.loads(text[start:end])
        except (json.JSONDecodeError, ValueError):
            return GatewayErrorCode.TOOL_SCHEMA_INVALID, "动作提案非合法 JSON"
        if not isinstance(proposal, dict):
            return GatewayErrorCode.TOOL_SCHEMA_INVALID, "动作提案不是 JSON 对象"
        name = str(proposal.get("name", ""))
        tool = schema_by_name.get(name)
        if tool is None:
            return GatewayErrorCode.TOOL_SCHEMA_INVALID, f"动作 {name} 不在 schema 允许列表"
        args = proposal.get("args")
        if not isinstance(args, dict):
            return GatewayErrorCode.TOOL_SCHEMA_INVALID, "动作提案 args 不是对象"
        ok, message = _validate_schema(args, tool.get("parameters", {}))
        if not ok:
            return GatewayErrorCode.TOOL_SCHEMA_INVALID, f"动作 {name} 参数不符合 schema：{message}"
        return None

    # ---------------------------------------------------------------- 主流程
    async def generate(self, request: ModelRequest) -> ModelResult:
        started = time.monotonic()

        # 0. secret 禁止进入提示词：网关入口即拒绝（Atlas-02 §M05）
        if request.privacy is DataLevel.SECRET:
            await self._record(
                request,
                candidates=(),
                rejections=(),
                chosen_provider=None,
                chosen_model=None,
                policy_decision=None,
                policy_reasons=("HARD_DENY_SECRET_DATA",),
                outcome="error",
                error_code=str(GatewayErrorCode.SECRET_FORBIDDEN),
                attempts=0,
                latency_ms=None,
                usage=None,
                degrade_reason=None,
                egress_target=None,
            )
            raise GatewayError(
                GatewayErrorCode.SECRET_FORBIDDEN, "secret 数据禁止进入模型提示词", retryable=False
            )

        # 1. 候选硬过滤（数据边界 + 目的地 + 严格型号）与模式排序
        candidates, rejections = filter_candidates(list(self._specs.values()), request)
        ordered = order_candidates(candidates, request.mode)
        candidate_ids = tuple(spec.provider_id for spec in ordered)
        if not ordered:
            await self._record(
                request,
                candidates=candidate_ids,
                rejections=tuple(rejections),
                chosen_provider=None,
                chosen_model=None,
                policy_decision=None,
                policy_reasons=(),
                outcome="error",
                error_code=str(GatewayErrorCode.NO_CANDIDATE),
                attempts=0,
                latency_ms=None,
                usage=None,
                degrade_reason=None,
                egress_target=None,
            )
            reasons = ", ".join(f"{r.provider_id}:{r.reason}" for r in rejections)
            raise GatewayError(
                GatewayErrorCode.NO_CANDIDATE,
                f"无可用候选（{reasons or '空授权集合'}）",
                retryable=False,
            )

        # 2. 上下文预算（约束永不截断；overflow → 失败并提示）
        plan = plan_context(
            request.context, tool_schema=request.tool_schema, token_budget=request.token_budget
        )
        if plan.overflow:
            await self._record(
                request,
                candidates=candidate_ids,
                rejections=tuple(rejections),
                chosen_provider=None,
                chosen_model=None,
                policy_decision=None,
                policy_reasons=(),
                outcome="error",
                error_code=str(GatewayErrorCode.TOKEN_BUDGET_EXCEEDED),
                attempts=0,
                latency_ms=None,
                usage=None,
                degrade_reason=None,
                egress_target=None,
            )
            raise GatewayError(
                GatewayErrorCode.TOKEN_BUDGET_EXCEEDED,
                f"上下文预算不足（估算 {plan.estimated_tokens} > {request.token_budget}）；"
                "用户约束未被截断",
                retryable=False,
                details={"dropped_evidence": list(plan.dropped_evidence)},
            )

        # 3. 按序尝试候选（策略评估 → 传输重试 → 降级说明）
        mode_private = request.mode.value == "private"
        degrade_reason: str | None = None
        last_error: GatewayError | None = None
        attempted_domain: str | None = None
        for position, spec in enumerate(ordered):
            model_id = request.strict_model or (spec.models[0] if spec.models else "")
            if not model_id or model_id not in spec.models:
                last_error = GatewayError(
                    GatewayErrorCode.UNKNOWN_MODEL,
                    f"供应商 {spec.provider_id} 无可用模型 {model_id}",
                    retryable=False,
                )
                continue

            # 出站策略评估（W05 冻结：必经 PolicyPort；DENY/NEEDS_APPROVAL 零出站）
            proposal = build_egress_proposal(spec, request, model_id)
            outcome = await self._policy.evaluate(proposal, self._policy_context(request))
            if outcome.decision is PolicyDecision.DENY:
                await self._record(
                    request,
                    candidates=candidate_ids,
                    rejections=tuple(rejections),
                    chosen_provider=spec.provider_id,
                    chosen_model=model_id,
                    policy_decision=str(outcome.decision),
                    policy_reasons=tuple(outcome.reasons),
                    outcome="error",
                    error_code=str(GatewayErrorCode.POLICY_DENIED),
                    attempts=0,
                    latency_ms=None,
                    usage=None,
                    degrade_reason=degrade_reason,
                    egress_target=None,
                )
                raise GatewayError(
                    GatewayErrorCode.POLICY_DENIED,
                    f"策略拒绝出站：{','.join(outcome.reasons)}",
                    retryable=False,
                    details={"reasons": outcome.reasons},
                )
            if outcome.decision is PolicyDecision.NEEDS_APPROVAL:
                await self._record(
                    request,
                    candidates=candidate_ids,
                    rejections=tuple(rejections),
                    chosen_provider=spec.provider_id,
                    chosen_model=model_id,
                    policy_decision=str(outcome.decision),
                    policy_reasons=tuple(outcome.reasons),
                    outcome="error",
                    error_code=str(GatewayErrorCode.APPROVAL_REQUIRED),
                    attempts=0,
                    latency_ms=None,
                    usage=None,
                    degrade_reason=degrade_reason,
                    egress_target=None,
                )
                raise GatewayError(
                    GatewayErrorCode.APPROVAL_REQUIRED,
                    f"模型出站需要审批：{','.join(outcome.reasons)}"
                    "（W04 不消费审批，随工作图工单接入）",
                    retryable=False,
                )

            attempted_domain = spec.domain
            try:
                generation, _ = await self._call_with_retry(
                    spec=spec,
                    request=request,
                    model_id=model_id,
                    plan=plan,
                    mode_private=mode_private,
                )
            except GatewayError as exc:
                last_error = exc
                if exc.retryable and position + 1 < len(ordered):
                    degrade_reason = (
                        f"候选 {spec.provider_id} 不可用（{exc.code}），降级至下一授权候选"
                    )
                    continue
                break

            latency_ms = int((time.monotonic() - started) * 1000)
            usage = compute_usage(
                raw_usage=generation.raw_usage, latency_ms=latency_ms, price=spec.price
            )
            proposals = self._to_tool_proposals(generation, request)
            validated_object = None
            if request.output_schema is not None and generation.text:
                validated_object = json.loads(generation.text)
            await self._record(
                request,
                candidates=candidate_ids,
                rejections=tuple(rejections),
                chosen_provider=spec.provider_id,
                chosen_model=generation.model_id,
                policy_decision=str(PolicyDecision.ALLOW),
                policy_reasons=("ALLOW",),
                outcome="success",
                error_code=None,
                attempts=1,
                latency_ms=latency_ms,
                usage=usage,
                degrade_reason=degrade_reason,
                egress_target=spec.domain,
            )
            return ModelResult(
                request_id=request.request_id,
                provider=spec.provider_id,
                model_id=generation.model_id,
                text=generation.text,
                validated_object=validated_object,
                tool_proposals=proposals,
                usage=usage,
                finish_reason=generation.finish_reason,
                degrade_reason=degrade_reason,
            )

        # 全部候选失败：路由日志 + 抛出最后错误
        error = last_error or GatewayError(
            GatewayErrorCode.PROVIDER_UNAVAILABLE, "无可用供应商", retryable=False
        )
        latency_ms = int((time.monotonic() - started) * 1000)
        await self._record(
            request,
            candidates=candidate_ids,
            rejections=tuple(rejections),
            chosen_provider=None,
            chosen_model=None,
            policy_decision=None,
            policy_reasons=(),
            outcome="error",
            error_code=str(error.code),
            attempts=error.attempts,
            latency_ms=latency_ms,
            usage=None,
            degrade_reason=degrade_reason,
            egress_target=attempted_domain,
        )
        raise error

    @staticmethod
    def _to_tool_proposals(
        generation: ProviderGeneration, request: ModelRequest
    ) -> tuple[ToolProposal, ...]:
        if generation.tool_calls:
            return tuple(
                ToolProposal(
                    name=str(call.get("name", "")),
                    args=dict(call.get("args") or {}),
                    schema_valid=True,
                    repair_attempts=0,
                    native=True,
                )
                for call in generation.tool_calls
            )
        if not request.tool_schema:
            return ()
        # 文本动作提案：_check_output 已验证通过才可到达此处
        text = generation.text or ""
        start = text.find("{")
        if start < 0:
            return ()
        depth = 0
        end = -1
        for index in range(start, len(text)):
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
                if depth == 0:
                    end = index + 1
                    break
        if end < 0:
            return ()
        try:
            proposal = json.loads(text[start:end])
        except (json.JSONDecodeError, ValueError):
            return ()
        if not isinstance(proposal, dict) or "name" not in proposal:
            return ()
        return (
            ToolProposal(
                name=str(proposal["name"]),
                args=dict(proposal.get("args") or {}),
                schema_valid=True,
                repair_attempts=0,
                native=False,
            ),
        )

    # ---------------------------------------------------------------- 流式
    async def stream(self, request: ModelRequest) -> AsyncIterator[StreamChunk]:
        """流式：路由与策略评估同 generate；末块携带 usage 并写路由日志。"""

        started = time.monotonic()
        if request.privacy is DataLevel.SECRET:
            raise GatewayError(
                GatewayErrorCode.SECRET_FORBIDDEN, "secret 数据禁止进入模型提示词", retryable=False
            )

        candidates, rejections = filter_candidates(list(self._specs.values()), request)
        ordered = order_candidates(candidates, request.mode)
        candidate_ids = tuple(spec.provider_id for spec in ordered)
        if not ordered:
            raise GatewayError(GatewayErrorCode.NO_CANDIDATE, "无可用候选", retryable=False)

        plan = plan_context(
            request.context, tool_schema=request.tool_schema, token_budget=request.token_budget
        )
        if plan.overflow:
            raise GatewayError(
                GatewayErrorCode.TOKEN_BUDGET_EXCEEDED,
                "上下文预算不足；用户约束未被截断",
                retryable=False,
            )

        spec = ordered[0]
        model_id = request.strict_model or (spec.models[0] if spec.models else "")
        proposal = build_egress_proposal(spec, request, model_id)
        outcome = await self._policy.evaluate(proposal, self._policy_context(request))
        if outcome.decision is not PolicyDecision.ALLOW:
            code = (
                GatewayErrorCode.POLICY_DENIED
                if outcome.decision is PolicyDecision.DENY
                else GatewayErrorCode.APPROVAL_REQUIRED
            )
            await self._record(
                request,
                candidates=candidate_ids,
                rejections=tuple(rejections),
                chosen_provider=spec.provider_id,
                chosen_model=model_id,
                policy_decision=str(outcome.decision),
                policy_reasons=tuple(outcome.reasons),
                outcome="error",
                error_code=str(code),
                attempts=0,
                latency_ms=None,
                usage=None,
                degrade_reason=None,
                egress_target=None,
            )
            raise GatewayError(
                code, f"流式出站被策略拦截：{','.join(outcome.reasons)}", retryable=False
            )

        adapter = self._adapter_for(spec)
        max_tokens = plan.reserved_output_tokens if request.token_budget else None
        final_usage: Usage | None = None
        try:
            async for event in adapter.stream(
                model_id=model_id,
                messages=plan.messages,
                tools=request.tool_schema or None,
                json_mode=request.output_schema is not None,
                timeout_seconds=request.timeout_seconds,
                max_tokens=max_tokens,
            ):
                if event.raw_usage:
                    final_usage = compute_usage(
                        raw_usage=event.raw_usage, latency_ms=None, price=spec.price
                    )
                yield StreamChunk(
                    request_id=request.request_id,
                    provider=spec.provider_id,
                    model_id=event.model_id or model_id,
                    delta=event.delta,
                    tool_call=event.tool_call,
                    usage=final_usage,
                    finish_reason=event.finish_reason,
                )
        except GatewayError as exc:
            latency_ms = int((time.monotonic() - started) * 1000)
            await self._record(
                request,
                candidates=candidate_ids,
                rejections=tuple(rejections),
                chosen_provider=spec.provider_id,
                chosen_model=model_id,
                policy_decision=str(PolicyDecision.ALLOW),
                policy_reasons=("ALLOW",),
                outcome="error",
                error_code=str(exc.code),
                attempts=exc.attempts,
                latency_ms=latency_ms,
                usage=None,
                degrade_reason=None,
                egress_target=spec.domain,
            )
            raise

        latency_ms = int((time.monotonic() - started) * 1000)
        if final_usage is not None:
            final_usage = Usage(
                input_tokens=final_usage.input_tokens,
                output_tokens=final_usage.output_tokens,
                reasoning_tokens=final_usage.reasoning_tokens,
                latency_ms=latency_ms,
                cost=final_usage.cost,
                price_version=final_usage.price_version,
                currency=final_usage.currency,
            )
        await self._record(
            request,
            candidates=candidate_ids,
            rejections=tuple(rejections),
            chosen_provider=spec.provider_id,
            chosen_model=model_id,
            policy_decision=str(PolicyDecision.ALLOW),
            policy_reasons=("ALLOW",),
            outcome="success",
            error_code=None,
            attempts=1,
            latency_ms=latency_ms,
            usage=final_usage,
            degrade_reason=None,
            egress_target=spec.domain,
        )
