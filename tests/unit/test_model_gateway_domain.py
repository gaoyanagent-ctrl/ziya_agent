"""模型网关领域层单元测试（W04 / M04）：预算、数据边界、路由决策、策略集成、用量映射。

全部为纯函数/内存测试，不需要数据库与网络。
"""

from __future__ import annotations

from atlas.domain.model_gateway import (
    MODEL_GATEWAY_TOOL,
    MODEL_GATEWAY_TOOL_VERSION,
    OUTPUT_RESERVE_RATIO,
    ContextSegments,
    DataLevel,
    GatewayErrorCode,
    ModelMode,
    ModelRequest,
    PriceSpec,
    ProviderKind,
    ProviderSpec,
    build_egress_proposal,
    cloud_egress_allowed,
    cloud_preauth_digests,
    compute_usage,
    estimate_tokens,
    filter_candidates,
    order_candidates,
    plan_context,
    private_net_allowed,
    usage_display,
)
from atlas.domain.policy import (
    POLICY_VERSION,
    PolicyContext,
    PolicyDecision,
    evaluate_policy,
)


def make_spec(
    provider_id: str,
    kind: ProviderKind,
    *,
    domain: str = "example.invalid",
    models: tuple[str, ...] = ("m1",),
    quality: float = 5.0,
    available: bool = True,
    price: PriceSpec | None = None,
) -> ProviderSpec:
    return ProviderSpec(
        provider_id=provider_id,
        kind=kind,
        base_url=f"https://{domain}",
        models=models,
        quality_score=quality,
        available=available,
        price=price,
    )


def make_request(**overrides) -> ModelRequest:
    base = dict(
        request_id="req-1",
        purpose="单元测试",
        privacy=DataLevel.PUBLIC,
        allowed_targets=frozenset({"private.example.invalid", "cloud.example.invalid"}),
        context=ContextSegments(goal="目标"),
        mode=ModelMode.AUTO,
    )
    base.update(overrides)
    return ModelRequest(**base)


def private_spec() -> ProviderSpec:
    return make_spec(
        "spark", ProviderKind.PRIVATE_NET, domain="private.example.invalid", quality=8.0
    )


def cloud_spec() -> ProviderSpec:
    return make_spec("cloud", ProviderKind.CLOUD, domain="cloud.example.invalid", quality=6.0)


# ---------------------------------------------------------------- token 估算


def test_estimate_tokens_cjk_and_ascii():
    assert estimate_tokens("你好") == 2  # CJK ≈ 1 token/字
    assert estimate_tokens("abcd") == 1  # 4 字符 ≈ 1 token
    assert estimate_tokens("") == 0


# ---------------------------------------------------------------- 上下文预算


def test_plan_context_reserve_output_and_tools_first():
    segments = ContextSegments(goal="目标", constraints=["约束甲", "约束乙"])
    plan = plan_context(segments, tool_schema=({"name": "t"},), token_budget=10000)
    # 先保留输出（30%）与工具空间，再加入固定段
    assert plan.reserved_output_tokens == int(10000 * OUTPUT_RESERVE_RATIO)
    assert plan.reserved_tool_tokens == 96
    assert plan.overflow is False
    system = plan.messages[0]
    assert system["role"] == "system"
    assert "约束甲" in system["content"] and "约束乙" in system["content"]


def test_plan_context_never_truncates_constraints():
    # 预算极小：固定段装不下 → overflow，但约束完整保留（不静默截断）
    segments = ContextSegments(goal="目标", constraints=["绝不可截断的长约束" * 50])
    plan = plan_context(segments, token_budget=100)
    assert plan.overflow is True
    joined = "\n".join(str(m["content"]) for m in plan.messages)
    assert "绝不可截断的长约束" in joined


def test_plan_context_evidence_paginated_not_silent():
    long_evidence = "证" * 500
    segments = ContextSegments(goal="目标", evidence=(long_evidence, "短证据"))
    plan = plan_context(segments, token_budget=600)
    # 装不下的证据被记录（调用方分页取回），短证据仍可装入
    assert 0 in plan.dropped_evidence
    assert any("短证据" in str(m["content"]) for m in plan.messages)


# ---------------------------------------------------------------- 数据边界


def test_cloud_only_public():
    assert cloud_egress_allowed(DataLevel.PUBLIC) is True
    assert cloud_egress_allowed(DataLevel.PERSONAL) is False
    assert cloud_egress_allowed(DataLevel.CONFIDENTIAL) is False
    assert private_net_allowed(DataLevel.PERSONAL) is True
    assert private_net_allowed(DataLevel.SECRET) is False


def test_filter_candidates_secret_forbidden():
    candidates, rejected = filter_candidates(
        [private_spec(), cloud_spec()], make_request(privacy=DataLevel.SECRET)
    )
    assert candidates == []
    assert {r.reason for r in rejected} == {"SECRET_FORBIDDEN"}


def test_filter_candidates_personal_never_cloud():
    candidates, rejected = filter_candidates(
        [private_spec(), cloud_spec()], make_request(privacy=DataLevel.PERSONAL)
    )
    assert [c.provider_id for c in candidates] == ["spark"]
    assert any(
        r.provider_id == "cloud" and r.reason == "CLOUD_NOT_ALLOWED_FOR_LEVEL" for r in rejected
    )


def test_filter_candidates_empty_targets_denied():
    # allowed_targets 空集 = 无显式授权 = 默认拒绝
    candidates, rejected = filter_candidates(
        [private_spec()], make_request(allowed_targets=frozenset())
    )
    assert candidates == []
    assert any(r.reason == "TARGET_NOT_AUTHORIZED" for r in rejected)


def test_filter_candidates_strict_model():
    candidates, rejected = filter_candidates(
        [
            make_spec(
                "spark",
                ProviderKind.PRIVATE_NET,
                domain="private.example.invalid",
                models=("a", "b"),
            )
        ],
        make_request(strict_model="c"),
    )
    assert candidates == []
    assert any(r.reason == "STRICT_MODEL_MISMATCH" for r in rejected)


def test_order_candidates_private_mode_no_cloud():
    ordered = order_candidates([private_spec(), cloud_spec()], ModelMode.PRIVATE)
    assert [p.provider_id for p in ordered] == ["spark"]
    # auto：评测分排序
    ordered_auto = order_candidates([cloud_spec(), private_spec()], ModelMode.AUTO)
    assert [p.provider_id for p in ordered_auto] == ["spark", "cloud"]


# ---------------------------------------------------------------- 策略集成（W05 冻结端口消费）


def make_policy_context(**overrides) -> PolicyContext:
    base = dict(
        owner_id="o1",
        task_id="t1",
        step_id="s1",
        allowed_tools=frozenset({MODEL_GATEWAY_TOOL}),
        preauthorized=cloud_preauth_digests([cloud_spec()], POLICY_VERSION),
    )
    base.update(overrides)
    return PolicyContext(**base)


def test_private_inference_l1_auto_allow():
    proposal = build_egress_proposal(private_spec(), make_request(privacy=DataLevel.PERSONAL), "m1")
    outcome = evaluate_policy(proposal, make_policy_context())
    assert outcome.decision is PolicyDecision.ALLOW
    assert proposal.effect.value == "model_private_inference"
    assert proposal.target == "private.example.invalid"


def test_cloud_public_preauthorized_allow():
    proposal = build_egress_proposal(cloud_spec(), make_request(), "m1")
    outcome = evaluate_policy(proposal, make_policy_context())
    assert outcome.decision is PolicyDecision.ALLOW
    assert "ALLOW_PREAUTHORIZED" in outcome.reasons


def test_cloud_without_preauth_needs_approval():
    proposal = build_egress_proposal(cloud_spec(), make_request(), "m1")
    outcome = evaluate_policy(proposal, make_policy_context(preauthorized=frozenset()))
    assert outcome.decision is PolicyDecision.NEEDS_APPROVAL


def test_cloud_confidential_denied():
    proposal = build_egress_proposal(
        cloud_spec(), make_request(privacy=DataLevel.CONFIDENTIAL), "m1"
    )
    outcome = evaluate_policy(proposal, make_policy_context())
    assert outcome.decision is PolicyDecision.DENY
    assert "DENY_CONFIDENTIAL_EGRESS" in outcome.reasons


def test_cloud_personal_needs_confirmation():
    # 纵深防御：路由层已硬过滤 personal+云；即便到达策略也必须 NEEDS_APPROVAL
    proposal = build_egress_proposal(cloud_spec(), make_request(privacy=DataLevel.PERSONAL), "m1")
    outcome = evaluate_policy(proposal, make_policy_context())
    assert outcome.decision is PolicyDecision.NEEDS_APPROVAL
    assert "PERSONAL_EGRESS_NEEDS_CONFIRMATION" in outcome.reasons


def test_preauth_digests_bound_per_model_and_target():
    spec_a = make_spec("a", ProviderKind.CLOUD, domain="a.example.invalid", models=("m1", "m2"))
    digests = cloud_preauth_digests([spec_a], POLICY_VERSION)
    assert len(digests) == 2  # 每模型一条
    # 目标变化 → 摘要集合变化（目的地绑定）
    spec_b = make_spec("b", ProviderKind.CLOUD, domain="b.example.invalid", models=("m1",))
    assert cloud_preauth_digests([spec_b], POLICY_VERSION).isdisjoint(digests)


# ---------------------------------------------------------------- 用量映射


def test_compute_usage_missing_fields_null():
    usage = compute_usage(raw_usage=None, latency_ms=120, price=None)
    assert usage.input_tokens is None
    assert usage.cost is None
    assert usage.price_version is None
    assert usage.latency_ms == 120
    assert "未知" in usage_display(usage)


def test_compute_usage_price_and_reasoning():
    raw = {
        "prompt_tokens": 1000,
        "completion_tokens": 500,
        "completion_tokens_details": {"reasoning_tokens": 200},
    }
    price = PriceSpec(input_price=0.002, output_price=0.006, currency="CNY", version="2026-12")
    usage = compute_usage(raw_usage=raw, latency_ms=900, price=price)
    assert usage.input_tokens == 1000
    assert usage.output_tokens == 500
    assert usage.reasoning_tokens == 200  # qwen4 推理 token 单独记录
    assert usage.cost == round(1000 / 1000 * 0.002 + 500 / 1000 * 0.006, 6)
    assert usage.price_version == "2026-12"
    assert usage.currency == "CNY"


def test_compute_usage_unknown_price_null_cost():
    raw = {"prompt_tokens": 10, "completion_tokens": 5}
    usage = compute_usage(
        raw_usage=raw,
        latency_ms=10,
        price=PriceSpec(input_price=None, output_price=None, version="v1"),
    )
    assert usage.cost is None  # 缺价 → 未知
    assert usage.price_version == "v1"  # 版本仍记录
    assert "未知" in usage_display(usage)


def test_error_codes_and_tool_version():
    assert MODEL_GATEWAY_TOOL_VERSION == "w04-1"
    assert GatewayErrorCode.NO_CANDIDATE.value == "NO_CANDIDATE"
