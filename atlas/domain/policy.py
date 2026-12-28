"""策略与审批领域（M05 / W05）：风险矩阵、动作摘要、操作键与状态机。

按 Atlas-02 §M05 冻结：数据等级 public/personal/confidential/secret；
风险分级 L0–L5；策略计算顺序为硬拒绝 → 项目/数据/目的地校验 → 工具允许列表 →
风险分级 → 预算 → 授权匹配；默认拒绝。动作摘要绑定 owner、task、step、
tool_version、规范化参数、目标、内容校验值、policy_version 与有效期；
任何绑定值变化导致原批准失效。操作键由任务、逻辑步骤、工具和意图版本确定，
重试保持不变。本模块只依赖标准库。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum


class DataLevel(StrEnum):
    """数据等级，从低到高（Atlas-02 §M05）。"""

    PUBLIC = "public"
    PERSONAL = "personal"
    CONFIDENTIAL = "confidential"
    SECRET = "secret"


DATA_LEVEL_ORDER: dict[DataLevel, int] = {
    DataLevel.PUBLIC: 0,
    DataLevel.PERSONAL: 1,
    DataLevel.CONFIDENTIAL: 2,
    DataLevel.SECRET: 3,
}


class RiskLevel(StrEnum):
    """风险分级 L0–L5（Atlas-02 §M05 表）。"""

    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    L4 = "L4"
    L5 = "L5"


RISK_ORDER: dict[RiskLevel, int] = {level: index for index, level in enumerate(RiskLevel)}


class ActionEffect(StrEnum):
    """动作效果类别；用于与风险分级交叉校验（取更高者，保守原则）。"""

    WEB_QUERY = "web_query"  # 公开查询（L0 示例）
    READ_PROJECT = "read_project"  # 读取项目授权文件/知识段落（L1 示例）
    WRITE_WORKSPACE = "write_workspace"  # 写工作区草稿、离线隔离测试（L2 示例）
    DOWNLOAD_DEPENDENCY = "download_dependency"  # 下载依赖（L3 示例）
    MODIFY_BRANCH = "modify_branch"  # 修改已有分支（L3 示例）
    SITE_LOGIN = "site_login"  # 登录业务站点（L3 示例）
    EXTERNAL_SEND = "external_send"  # 外部发送（L4 示例）
    PUBLISH = "publish"  # 发布（L4 示例）
    DELETE_ORIGINAL = "delete_original"  # 删除原件（L4 示例）
    KB_WRITE_CONFIRMED = "kb_write_confirmed"  # 确认写入拾页（L4 示例）
    HOST_SECRET = "host_secret"  # 读取宿主密钥（L5：Agent 路径硬拒绝）
    PRIVILEGE_ESCALATION = "privilege_escalation"  # 提权（L5）
    POLICY_MODIFY = "policy_modify"  # 修改策略（L5）
    # W04 模型网关出站效果（ADR-0007 扩展；基线风险见表）
    MODEL_PRIVATE_INFERENCE = "model_private_inference"  # 私网批准模型推理（L1）
    MODEL_CLOUD_EGRESS = "model_cloud_egress"  # 商业云模型出站（L3，计入出站效果集）


# 效果 → 基线风险（Atlas-02 §M05 表）；提案风险与基线不一致时取更高者。
EFFECT_BASE_RISK: dict[ActionEffect, RiskLevel] = {
    ActionEffect.WEB_QUERY: RiskLevel.L0,
    ActionEffect.READ_PROJECT: RiskLevel.L1,
    ActionEffect.WRITE_WORKSPACE: RiskLevel.L2,
    ActionEffect.DOWNLOAD_DEPENDENCY: RiskLevel.L3,
    ActionEffect.MODIFY_BRANCH: RiskLevel.L3,
    ActionEffect.SITE_LOGIN: RiskLevel.L3,
    ActionEffect.EXTERNAL_SEND: RiskLevel.L4,
    ActionEffect.PUBLISH: RiskLevel.L4,
    ActionEffect.DELETE_ORIGINAL: RiskLevel.L4,
    ActionEffect.KB_WRITE_CONFIRMED: RiskLevel.L4,
    ActionEffect.HOST_SECRET: RiskLevel.L5,
    ActionEffect.PRIVILEGE_ESCALATION: RiskLevel.L5,
    ActionEffect.POLICY_MODIFY: RiskLevel.L5,
    ActionEffect.MODEL_PRIVATE_INFERENCE: RiskLevel.L1,
    ActionEffect.MODEL_CLOUD_EGRESS: RiskLevel.L3,
}

# 产生外部出口的效果（数据边界检查的对象）。
# 云模型出站计入；私网推理不跨私网边界，不计入（ADR-0007）。
EGRESS_EFFECTS: frozenset[ActionEffect] = frozenset(
    {
        ActionEffect.EXTERNAL_SEND,
        ActionEffect.PUBLISH,
        ActionEffect.SITE_LOGIN,
        ActionEffect.WEB_QUERY,
        ActionEffect.MODEL_CLOUD_EGRESS,
    }
)


class PolicyDecision(StrEnum):
    ALLOW = "ALLOW"
    NEEDS_APPROVAL = "NEEDS_APPROVAL"
    DENY = "DENY"


# 审批默认有效期 24 小时（Atlas-02 §M05）。
APPROVAL_TTL = timedelta(hours=24)

#: 策略表版本：绑定值之一；策略表变更须递增并走 ADR。
# w04-1：W04 新增模型网关出站效果（ADR-0007）；旧版本批准摘要随之失效（设计内建）。
POLICY_VERSION = "w04-1"


@dataclass(frozen=True)
class ActionProposal:
    """待评估的动作提案（W04 模型出站、W07 工具调用均产出此结构）。"""

    tool: str
    tool_version: str
    effect: ActionEffect
    risk: RiskLevel
    target: str  # 目标（域名/URL/路径/收件标识），参与摘要绑定
    data_level: DataLevel
    params: dict  # 规范化参数（键排序紧凑 JSON 后参与摘要）
    content_checksum: str = ""  # 内容校验值（SHA-256；无内容体为空）


@dataclass(frozen=True)
class PolicyContext:
    """策略计算所需上下文；由调用方（Worker/网关）装配。"""

    owner_id: str
    task_id: str
    step_id: str
    project_privacy: str = "private"
    allowed_tools: frozenset[str] = frozenset()
    budget_exceeded: bool = False
    quota_ok: bool = True
    preauthorized: frozenset[str] = frozenset()  # 精确预授权摘要集合（L3）
    policy_version: str = POLICY_VERSION
    now: datetime | None = None


@dataclass(frozen=True)
class PolicyOutcome:
    decision: PolicyDecision
    risk: RiskLevel
    reasons: list[str] = field(default_factory=list)
    reauth_required: bool = False


def normalize_params(params: dict) -> str:
    """规范化参数：键排序、紧凑分隔符、UTF-8；用于摘要与预授权匹配。"""

    return json.dumps(params, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def effective_risk(proposal: ActionProposal) -> RiskLevel:
    """提案风险与效果基线取更高者（保守原则）。"""

    baseline = EFFECT_BASE_RISK.get(proposal.effect, RiskLevel.L5)
    if RISK_ORDER[proposal.risk] > RISK_ORDER[baseline]:
        return proposal.risk
    return baseline


def evaluate_policy(proposal: ActionProposal, context: PolicyContext) -> PolicyOutcome:
    """纯函数策略评估；计算顺序按 Atlas-02 §M05 冻结，默认拒绝。

    返回的 reasons 为机器可读代码列表，供审计与审批摘要使用；
    本函数不做任何 I/O，也不读取环境。
    """
    reasons: list[str] = []
    risk = effective_risk(proposal)

    # 1. 硬拒绝：L5 与 secret 数据（凭据代理专用，禁止进入动作路径）
    if risk is RiskLevel.L5:
        return PolicyOutcome(PolicyDecision.DENY, risk, ["HARD_DENY_L5"], reauth_required=False)
    if proposal.data_level is DataLevel.SECRET:
        return PolicyOutcome(PolicyDecision.DENY, risk, ["HARD_DENY_SECRET_DATA"])

    # 2. 项目/数据/目的地校验
    if proposal.data_level is DataLevel.CONFIDENTIAL and proposal.effect in EGRESS_EFFECTS:
        return PolicyOutcome(PolicyDecision.DENY, risk, ["DENY_CONFIDENTIAL_EGRESS"])
    if proposal.data_level is DataLevel.CONFIDENTIAL and context.project_privacy != "private":
        return PolicyOutcome(PolicyDecision.DENY, risk, ["DENY_CONFIDENTIAL_PUBLIC_PROJECT"])
    if proposal.data_level is DataLevel.PERSONAL and proposal.effect in EGRESS_EFFECTS:
        # personal 默认私有：外发须用户对具体副本确认目标与范围 → 走审批
        reasons.append("PERSONAL_EGRESS_NEEDS_CONFIRMATION")

    # 3. 工具允许列表
    if proposal.tool not in context.allowed_tools:
        return PolicyOutcome(PolicyDecision.DENY, risk, reasons + ["DENY_TOOL_NOT_ALLOWED"])

    # 4. 预算
    if context.budget_exceeded:
        return PolicyOutcome(PolicyDecision.DENY, risk, reasons + ["DENY_BUDGET_EXCEEDED"])

    # 5. 授权匹配（风险分级 → 服务端决定）
    if risk is RiskLevel.L0:
        reasons.append("AUTO_PUBLIC_QUERY")
        return PolicyOutcome(PolicyDecision.ALLOW, risk, reasons)
    if risk is RiskLevel.L1:
        reasons.append("AUTO_PROJECT_READ")
        return PolicyOutcome(PolicyDecision.ALLOW, risk, reasons)
    if risk is RiskLevel.L2:
        if not context.quota_ok:
            return PolicyOutcome(PolicyDecision.DENY, risk, reasons + ["DENY_QUOTA_EXCEEDED"])
        reasons.append("AUTO_WITHIN_QUOTA")
        return PolicyOutcome(PolicyDecision.ALLOW, risk, reasons)
    if risk is RiskLevel.L3:
        preauth_digest = compute_preauth_digest(
            tool=proposal.tool,
            tool_version=proposal.tool_version,
            params=proposal.params,
            target=proposal.target,
            content_checksum=proposal.content_checksum,
            policy_version=context.policy_version,
            risk=risk,
            data_level=proposal.data_level,
            effect=proposal.effect,
        )
        if preauth_digest in context.preauthorized:
            reasons.append("ALLOW_PREAUTHORIZED")
            return PolicyOutcome(PolicyDecision.ALLOW, risk, reasons)
        reasons.append("APPROVAL_REQUIRED_L3")
        return PolicyOutcome(PolicyDecision.NEEDS_APPROVAL, risk, reasons)
    # L4：单次审批与重新认证
    reasons.append("APPROVAL_REQUIRED_L4")
    return PolicyOutcome(PolicyDecision.NEEDS_APPROVAL, risk, reasons, reauth_required=True)


def compute_action_digest(
    *,
    owner_id: str,
    task_id: str,
    step_id: str,
    tool: str,
    tool_version: str,
    params: dict,
    target: str,
    content_checksum: str,
    policy_version: str,
    risk: RiskLevel | str,
    data_level: DataLevel | str,
    effect: ActionEffect | str,
    expires_at: datetime,
) -> str:
    """动作摘要：绑定全部契约字段（Atlas-02 §M05）。任何字段变化 → 摘要变化 →
    原批准失效。规范化 JSON + SHA-256。
    """

    bound = {
        "owner_id": owner_id,
        "task_id": task_id,
        "step_id": step_id,
        "tool": tool,
        "tool_version": tool_version,
        "params": json.loads(normalize_params(params)) if params else {},
        "target": target,
        "content_checksum": content_checksum,
        "policy_version": policy_version,
        "risk": str(risk),
        "data_level": str(data_level),
        "effect": str(effect),
        "expires_at": expires_at.isoformat(),
    }
    raw = json.dumps(bound, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def verify_action_digest(expected: str, *, action_digest: str) -> bool:
    """常数时间比较；执行前与批准时各校验一次（Atlas-02 §M05）。"""

    import hmac

    return hmac.compare_digest(expected, action_digest)


def compute_op_key(*, task_id: str, logical_step: str, tool: str, intent_version: str) -> str:
    """操作键：任务、逻辑步骤、工具、意图版本；重试保持不变（Atlas-02 §M05）。"""

    raw = json.dumps(
        [task_id, logical_step, tool, intent_version],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_preauth_digest(
    *,
    tool: str,
    tool_version: str,
    params: dict,
    target: str,
    content_checksum: str,
    policy_version: str,
    risk: RiskLevel | str,
    data_level: DataLevel | str,
    effect: ActionEffect | str,
) -> str:
    """精确预授权摘要（L3）：只绑定动作本身（工具/版本/参数/目标/校验值/版本），
    不绑定 owner/task/step/有效期——预授权表达「这类动作一律放行」，跨任务有效。
    由授权管理方（未来 W07 授权存储）生成并放入 PolicyContext.preauthorized。
    """

    bound = {
        "tool": tool,
        "tool_version": tool_version,
        "params": json.loads(normalize_params(params)) if params else {},
        "target": target,
        "content_checksum": content_checksum,
        "policy_version": policy_version,
        "risk": str(risk),
        "data_level": str(data_level),
        "effect": str(effect),
    }
    raw = json.dumps(bound, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ApprovalState(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    CONSUMED = "CONSUMED"
    SUPERSEDED = "SUPERSEDED"  # 绑定值变化或审批后动作变更：原批准失效（历史保留）


# 审批状态机：PENDING → APPROVED/REJECTED/EXPIRED；APPROVED → CONSUMED/EXPIRED。
# 其余为终态。并发批准由行锁 + 状态检查保证「同一意图最多一次有效批准」。
# 绑定值变化（摘要不匹配）时原批准转 SUPERSEDED，须重新发起审批。
APPROVAL_TRANSITIONS: dict[tuple[ApprovalState, str], ApprovalState] = {
    (ApprovalState.PENDING, "approve"): ApprovalState.APPROVED,
    (ApprovalState.PENDING, "reject"): ApprovalState.REJECTED,
    (ApprovalState.PENDING, "expire"): ApprovalState.EXPIRED,
    (ApprovalState.PENDING, "invalidate"): ApprovalState.SUPERSEDED,
    (ApprovalState.APPROVED, "consume"): ApprovalState.CONSUMED,
    (ApprovalState.APPROVED, "expire"): ApprovalState.EXPIRED,
    (ApprovalState.APPROVED, "invalidate"): ApprovalState.SUPERSEDED,
}


class OperationState(StrEnum):
    PREPARED = "PREPARED"
    DISPATCHED = "DISPATCHED"
    CONFIRMED = "CONFIRMED"
    NOT_SENT = "NOT_SENT"
    UNKNOWN = "UNKNOWN"


# 操作账本状态机（Atlas-02 §M05）：
# 同事务校验租约、消耗批准并唯一插入 PREPARED；发送前提交 DISPATCHED；
# 可信回执 → CONFIRMED；已知未发送 → NOT_SENT；其他不确定结果 → UNKNOWN。
# NOT_SENT 可用同一操作键重新 PREPARED（意图未执行，重试语义不变）；
# UNKNOWN 只能经对账（可信回执查询）转为 CONFIRMED/NOT_SENT，禁止自动重发。
OPERATION_TRANSITIONS: dict[tuple[OperationState, str], OperationState] = {
    (OperationState.PREPARED, "dispatch"): OperationState.DISPATCHED,
    (OperationState.PREPARED, "not_sent"): OperationState.NOT_SENT,
    (OperationState.PREPARED, "unknown"): OperationState.UNKNOWN,
    (OperationState.DISPATCHED, "confirm"): OperationState.CONFIRMED,
    (OperationState.DISPATCHED, "not_sent"): OperationState.NOT_SENT,
    (OperationState.DISPATCHED, "unknown"): OperationState.UNKNOWN,
    (OperationState.NOT_SENT, "prepare"): OperationState.PREPARED,
    (OperationState.UNKNOWN, "confirm"): OperationState.CONFIRMED,
    (OperationState.UNKNOWN, "not_sent"): OperationState.NOT_SENT,
}


def operation_transition(state: OperationState, trigger: str) -> OperationState | None:
    return OPERATION_TRANSITIONS.get((state, trigger))


def approval_transition(state: ApprovalState, trigger: str) -> ApprovalState | None:
    return APPROVAL_TRANSITIONS.get((state, trigger))
