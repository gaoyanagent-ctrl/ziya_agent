"""策略领域单元测试（W05 / M05）：风险矩阵、摘要绑定、操作键与状态机。

纯标准库 + pytest；对照 Atlas-02 §M05 冻结表。
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from atlas.domain.policy import (
    APPROVAL_TTL,
    POLICY_VERSION,
    ActionEffect,
    ActionProposal,
    ApprovalState,
    DataLevel,
    OperationState,
    PolicyContext,
    PolicyDecision,
    RiskLevel,
    approval_transition,
    compute_action_digest,
    compute_op_key,
    compute_preauth_digest,
    effective_risk,
    evaluate_policy,
    operation_transition,
    verify_action_digest,
)

NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=UTC)


def proposal(
    effect: ActionEffect = ActionEffect.EXTERNAL_SEND,
    risk: RiskLevel = RiskLevel.L4,
    data_level: DataLevel = DataLevel.PERSONAL,
    tool: str = "fake.sender",
    target: str = "https://example.invalid/submit",
    params: dict | None = None,
) -> ActionProposal:
    return ActionProposal(
        tool=tool,
        tool_version="1.0.0",
        effect=effect,
        risk=risk,
        target=target,
        data_level=data_level,
        params=params if params is not None else {"body": "draft-1"},
        content_checksum="a" * 64,
    )


def context(**overrides) -> PolicyContext:
    base = dict(
        owner_id="owner-1",
        task_id="task-1",
        step_id="step-1",
        allowed_tools=frozenset({"fake.sender", "fake.reader", "fake.writer"}),
        now=NOW,
    )
    base.update(overrides)
    return PolicyContext(**base)


# -- 风险矩阵（Atlas-02 §M05 表） --


@pytest.mark.parametrize(
    ("effect", "risk", "expected"),
    [
        (ActionEffect.WEB_QUERY, RiskLevel.L0, PolicyDecision.ALLOW),
        (ActionEffect.READ_PROJECT, RiskLevel.L1, PolicyDecision.ALLOW),
        (ActionEffect.WRITE_WORKSPACE, RiskLevel.L2, PolicyDecision.ALLOW),
        (ActionEffect.EXTERNAL_SEND, RiskLevel.L4, PolicyDecision.NEEDS_APPROVAL),
        (ActionEffect.PUBLISH, RiskLevel.L4, PolicyDecision.NEEDS_APPROVAL),
        (ActionEffect.DELETE_ORIGINAL, RiskLevel.L4, PolicyDecision.NEEDS_APPROVAL),
        (ActionEffect.KB_WRITE_CONFIRMED, RiskLevel.L4, PolicyDecision.NEEDS_APPROVAL),
    ],
)
def test_risk_matrix(effect, risk, expected):
    outcome = evaluate_policy(proposal(effect=effect, risk=risk), context())
    assert outcome.decision is expected


def test_l5_hard_deny():
    """L5（宿主密钥/提权/修改策略）Agent 路径硬拒绝。"""
    for effect in (
        ActionEffect.HOST_SECRET,
        ActionEffect.PRIVILEGE_ESCALATION,
        ActionEffect.POLICY_MODIFY,
    ):
        outcome = evaluate_policy(proposal(effect=effect, risk=RiskLevel.L5), context())
        assert outcome.decision is PolicyDecision.DENY
        assert "HARD_DENY_L5" in outcome.reasons


def test_l4_requires_reauth():
    outcome = evaluate_policy(proposal(), context())
    assert outcome.decision is PolicyDecision.NEEDS_APPROVAL
    assert outcome.reauth_required is True


def test_l3_preauthorized_exact_match():
    """L3 精确预授权：摘要匹配则放行，不匹配走审批。"""
    prop = proposal(effect=ActionEffect.DOWNLOAD_DEPENDENCY, risk=RiskLevel.L3)
    preauth = compute_preauth_digest(
        tool=prop.tool,
        tool_version=prop.tool_version,
        params=prop.params,
        target=prop.target,
        content_checksum=prop.content_checksum,
        policy_version=POLICY_VERSION,
        risk=RiskLevel.L3,
        data_level=prop.data_level,
        effect=prop.effect,
    )
    allowed = evaluate_policy(prop, context(preauthorized=frozenset({preauth})))
    assert allowed.decision is PolicyDecision.ALLOW
    assert "ALLOW_PREAUTHORIZED" in allowed.reasons
    denied = evaluate_policy(prop, context())
    assert denied.decision is PolicyDecision.NEEDS_APPROVAL


def test_l2_quota_exceeded_denies():
    prop = proposal(effect=ActionEffect.WRITE_WORKSPACE, risk=RiskLevel.L2)
    outcome = evaluate_policy(prop, context(quota_ok=False))
    assert outcome.decision is PolicyDecision.DENY
    assert "DENY_QUOTA_EXCEEDED" in outcome.reasons


# -- 数据等级与目的地 --


def test_secret_data_hard_deny():
    outcome = evaluate_policy(proposal(data_level=DataLevel.SECRET), context())
    assert outcome.decision is PolicyDecision.DENY
    assert "HARD_DENY_SECRET_DATA" in outcome.reasons


def test_confidential_egress_denied():
    outcome = evaluate_policy(
        proposal(data_level=DataLevel.CONFIDENTIAL),
        context(),
    )
    assert outcome.decision is PolicyDecision.DENY
    assert "DENY_CONFIDENTIAL_EGRESS" in outcome.reasons


def test_confidential_in_public_project_denied():
    outcome = evaluate_policy(
        proposal(
            data_level=DataLevel.CONFIDENTIAL, effect=ActionEffect.READ_PROJECT, risk=RiskLevel.L1
        ),
        context(project_privacy="public"),
    )
    assert outcome.decision is PolicyDecision.DENY


def test_personal_egress_needs_confirmation():
    """personal 外发须用户确认目标与范围：记录原因并走审批。"""
    outcome = evaluate_policy(proposal(data_level=DataLevel.PERSONAL), context())
    assert outcome.decision is PolicyDecision.NEEDS_APPROVAL
    assert "PERSONAL_EGRESS_NEEDS_CONFIRMATION" in outcome.reasons


# -- 计算顺序与默认拒绝 --


def test_tool_allowlist_enforced():
    """工具允许列表在风险分级之前：未知工具默认拒绝。"""
    outcome = evaluate_policy(proposal(tool="unknown.tool"), context())
    assert outcome.decision is PolicyDecision.DENY
    assert "DENY_TOOL_NOT_ALLOWED" in outcome.reasons


def test_budget_denied():
    outcome = evaluate_policy(
        proposal(effect=ActionEffect.READ_PROJECT, risk=RiskLevel.L1), context(budget_exceeded=True)
    )
    assert outcome.decision is PolicyDecision.DENY
    assert "DENY_BUDGET_EXCEEDED" in outcome.reasons


def test_effect_risk_takes_higher():
    """提案风险与效果基线不一致时取更高者（保守）。"""
    assert (
        effective_risk(proposal(effect=ActionEffect.EXTERNAL_SEND, risk=RiskLevel.L2))
        is RiskLevel.L4
    )
    assert (
        effective_risk(proposal(effect=ActionEffect.WEB_QUERY, risk=RiskLevel.L3)) is RiskLevel.L3
    )


# -- 动作摘要绑定 --


def digest_kwargs(**overrides):
    base = dict(
        owner_id="owner-1",
        task_id="task-1",
        step_id="step-1",
        tool="fake.sender",
        tool_version="1.0.0",
        params={"body": "draft-1"},
        target="https://example.invalid/submit",
        content_checksum="a" * 64,
        policy_version=POLICY_VERSION,
        risk=RiskLevel.L4,
        data_level=DataLevel.PERSONAL,
        effect=ActionEffect.EXTERNAL_SEND,
        expires_at=NOW + APPROVAL_TTL,
    )
    base.update(overrides)
    return base


def test_digest_stable_and_verification():
    first = compute_action_digest(**digest_kwargs())
    second = compute_action_digest(**digest_kwargs())
    assert first == second
    assert verify_action_digest(first, action_digest=second)
    assert not verify_action_digest(first, action_digest="f" * 64)


@pytest.mark.parametrize(
    "field",
    [
        "owner_id",
        "task_id",
        "step_id",
        "tool",
        "tool_version",
        "params",
        "target",
        "content_checksum",
        "policy_version",
        "risk",
        "data_level",
        "effect",
        "expires_at",
    ],
)
def test_digest_binding_every_field_invalidates(field):
    """任何绑定值变化 → 摘要变化 → 原批准失效（Atlas-02 §M05）。"""
    original = compute_action_digest(**digest_kwargs())
    changed_value = {"params": {"body": "draft-2"}, "expires_at": NOW, "risk": RiskLevel.L3}
    kwargs = digest_kwargs(**{field: changed_value.get(field, "changed")})
    assert compute_action_digest(**kwargs) != original


def test_digest_param_order_irrelevant():
    """参数键序不影响摘要（规范化 JSON）。"""
    a = compute_action_digest(**digest_kwargs(params={"x": 1, "y": 2}))
    b = compute_action_digest(**digest_kwargs(params={"y": 2, "x": 1}))
    assert a == b


# -- 操作键 --


def test_op_key_stable_across_retries():
    """操作键由任务+逻辑步骤+工具+意图版本确定；重试保持不变。"""
    first = compute_op_key(task_id="t1", logical_step="s1", tool="fake.sender", intent_version="1")
    second = compute_op_key(task_id="t1", logical_step="s1", tool="fake.sender", intent_version="1")
    assert first == second
    assert (
        compute_op_key(task_id="t2", logical_step="s1", tool="fake.sender", intent_version="1")
        != first
    )
    assert (
        compute_op_key(task_id="t1", logical_step="s2", tool="fake.sender", intent_version="1")
        != first
    )
    assert (
        compute_op_key(task_id="t1", logical_step="s1", tool="fake.sender", intent_version="2")
        != first
    )


# -- 状态机 --


@pytest.mark.parametrize(
    ("state", "trigger", "expected"),
    [
        (OperationState.PREPARED, "dispatch", OperationState.DISPATCHED),
        (OperationState.PREPARED, "not_sent", OperationState.NOT_SENT),
        (OperationState.DISPATCHED, "confirm", OperationState.CONFIRMED),
        (OperationState.DISPATCHED, "not_sent", OperationState.NOT_SENT),
        (OperationState.DISPATCHED, "unknown", OperationState.UNKNOWN),
        (OperationState.NOT_SENT, "prepare", OperationState.PREPARED),
        (OperationState.UNKNOWN, "confirm", OperationState.CONFIRMED),
        (OperationState.UNKNOWN, "not_sent", OperationState.NOT_SENT),
    ],
)
def test_operation_transitions(state, trigger, expected):
    assert operation_transition(state, trigger) is expected


@pytest.mark.parametrize(
    ("state", "trigger"),
    [
        (OperationState.CONFIRMED, "confirm"),
        (OperationState.CONFIRMED, "dispatch"),
        (OperationState.PREPARED, "confirm"),
        (OperationState.UNKNOWN, "dispatch"),
        (OperationState.NOT_SENT, "dispatch"),
    ],
)
def test_operation_invalid_transitions(state, trigger):
    assert operation_transition(state, trigger) is None


@pytest.mark.parametrize(
    ("state", "trigger", "expected"),
    [
        (ApprovalState.PENDING, "approve", ApprovalState.APPROVED),
        (ApprovalState.PENDING, "reject", ApprovalState.REJECTED),
        (ApprovalState.PENDING, "expire", ApprovalState.EXPIRED),
        (ApprovalState.PENDING, "invalidate", ApprovalState.SUPERSEDED),
        (ApprovalState.APPROVED, "consume", ApprovalState.CONSUMED),
        (ApprovalState.APPROVED, "expire", ApprovalState.EXPIRED),
        (ApprovalState.APPROVED, "invalidate", ApprovalState.SUPERSEDED),
    ],
)
def test_approval_transitions(state, trigger, expected):
    assert approval_transition(state, trigger) is expected


@pytest.mark.parametrize(
    ("state", "trigger"),
    [
        (ApprovalState.APPROVED, "approve"),
        (ApprovalState.REJECTED, "approve"),
        (ApprovalState.EXPIRED, "consume"),
        (ApprovalState.CONSUMED, "consume"),
        (ApprovalState.SUPERSEDED, "approve"),
    ],
)
def test_approval_invalid_transitions(state, trigger):
    assert approval_transition(state, trigger) is None


def test_default_policy_port():
    """DefaultPolicy 端口实现委托纯函数（W04/W07 消费面）。"""
    import asyncio

    from atlas.ports.policy import DefaultPolicy

    port = DefaultPolicy()
    outcome = asyncio.run(port.evaluate(proposal(), context()))
    assert outcome.decision is PolicyDecision.NEEDS_APPROVAL
