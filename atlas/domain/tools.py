"""工具与技能领域（M07 / W07）：工具描述符与注册校验、调用契约、技能清单与版本固定。

按 Atlas-02 §M07 冻结：
- 工具描述包含 name、version、JSON Schema、effect、risk、timeout、egress、required_scopes；
  注册时拒绝重名、缺 schema 或未知风险。
- ToolPort.invoke 接收已批准的 ToolCall 和受限上下文，返回 status、data_ref、evidence、
  usage、external_receipt、error。
- 技能位于 skills/<slug>/SKILL.md（name、description 与操作步骤）；Atlas 单独保存
  manifest.json（version、allowed_tools、input_schema、output_schema、checks、limits）；
  按名称和简介筛选后再加载正文；记录 Git 提交和内容摘要；运行中禁止静默升级；
  技能正文、网页和模型输出均无权更改策略。
- MCP 连接仅从已配置服务中选择；工具列表和参数变化需审核；默认不执行下载技能附带的脚本。

本模块只依赖标准库与 atlas.domain.policy（冻结策略表），不做任何 I/O。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from atlas.domain.policy import (
    EFFECT_BASE_RISK,
    RISK_ORDER,
    ActionEffect,
    DataLevel,
    RiskLevel,
)


class ToolStatus(StrEnum):
    """工具调用状态（ToolPort 输出契约之一）。"""

    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    NEEDS_REVIEW = "NEEDS_REVIEW"  # 写效果未知：不得重试，进入核查（与 W03/W05 一致）
    TIMEOUT = "TIMEOUT"
    REJECTED = "REJECTED"  # 注册/策略/权限拒绝：未触达下游


class ToolErrorCode(StrEnum):
    """工具域错误代码（机器可读；注册校验、调用前置检查与执行错误共用）。"""

    # 注册校验（Atlas-02 §M07：注册时拒绝重名、缺 schema 或未知风险）
    DUPLICATE_NAME = "DUPLICATE_NAME"
    MISSING_SCHEMA = "MISSING_SCHEMA"
    UNKNOWN_EFFECT = "UNKNOWN_EFFECT"
    UNKNOWN_RISK = "UNKNOWN_RISK"
    INVALID_TIMEOUT = "INVALID_TIMEOUT"
    # 调用前置
    UNKNOWN_TOOL = "UNKNOWN_TOOL"
    VERSION_MISMATCH = "VERSION_MISMATCH"
    ARGS_SCHEMA_INVALID = "ARGS_SCHEMA_INVALID"
    SCOPE_MISSING = "SCOPE_MISSING"
    SKILL_NOT_ALLOWED = "SKILL_NOT_ALLOWED"
    POLICY_DENIED = "POLICY_DENIED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    # 执行
    TIMEOUT = "TIMEOUT"
    TOOL_FAILED = "TOOL_FAILED"
    # 技能
    SKILL_NOT_FOUND = "SKILL_NOT_FOUND"
    SKILL_DISABLED = "SKILL_DISABLED"
    SKILL_VERSION_MISSING = "SKILL_VERSION_MISSING"  # 固定版本不存在：禁止静默升级
    ESCALATION = "ESCALATION"  # 越权：L5 效果或未经审核的写/出站工具
    MANIFEST_INVALID = "MANIFEST_INVALID"
    # MCP
    MCP_REVIEW_REQUIRED = "MCP_REVIEW_REQUIRED"
    SCRIPT_EXECUTION_FORBIDDEN = "SCRIPT_EXECUTION_FORBIDDEN"  # 默认不执行技能附带脚本


# 不可重试的调用前置错误（策略/权限/注册类）。
TOOL_ERROR_RETRYABLE: frozenset[ToolErrorCode] = frozenset()

# 默认超时上限（描述符未声明时使用）；超过上限的声明在注册时拒绝。
DEFAULT_TOOL_TIMEOUT_SECONDS = 30.0
MAX_TOOL_TIMEOUT_SECONDS = 600.0


@dataclass(frozen=True)
class ToolDescriptor:
    """工具描述（Atlas-02 §M07 字段集）。

    target：出站目标（域名/URL 模板）；本地只读工具为空串（策略目的地校验对本地工具
    退化为效果/风险校验，见 ADR-0008）。
    """

    name: str
    version: str
    description: str = ""
    input_schema: dict | None = None  # JSON Schema（参数）
    output_schema: dict | None = None  # JSON Schema（结果，可空）
    effect: ActionEffect | None = None
    risk: RiskLevel | None = None
    timeout_seconds: float = DEFAULT_TOOL_TIMEOUT_SECONDS
    egress: bool = False  # 是否产生外部出口
    required_scopes: frozenset[str] = frozenset()
    target: str = ""

    @property
    def effective_risk(self) -> RiskLevel | None:
        """声明风险与效果基线取更高者（保守原则，与策略层一致）。"""

        if self.effect is None:
            return self.risk
        if self.risk is None:
            return EFFECT_BASE_RISK.get(self.effect)
        baseline = EFFECT_BASE_RISK.get(self.effect, RiskLevel.L5)
        return self.risk if RISK_ORDER[self.risk] > RISK_ORDER[baseline] else baseline


def validate_descriptor(descriptor: ToolDescriptor, *, existing_names: frozenset[str]) -> list[str]:
    """注册校验纯函数：返回违规代码列表（空 = 通过）。

    规则（Atlas-02 §M07 + ADR-0008）：
    - DUPLICATE_NAME：同名工具已注册（拒绝覆盖安装）。
    - MISSING_SCHEMA：缺输入 schema（或不是 JSON 对象）。
    - UNKNOWN_EFFECT / UNKNOWN_RISK：效果或风险不在冻结表内。
    - INVALID_TIMEOUT：超时必须为正且不超过上限。
    """

    violations: list[str] = []
    if descriptor.name in existing_names:
        violations.append(str(ToolErrorCode.DUPLICATE_NAME))
    if not isinstance(descriptor.input_schema, dict) or not descriptor.input_schema:
        violations.append(str(ToolErrorCode.MISSING_SCHEMA))
    if descriptor.effect is None or descriptor.effect not in ActionEffect:
        violations.append(str(ToolErrorCode.UNKNOWN_EFFECT))
    if descriptor.risk is None or descriptor.risk not in RiskLevel:
        violations.append(str(ToolErrorCode.UNKNOWN_RISK))
    if not (0 < descriptor.timeout_seconds <= MAX_TOOL_TIMEOUT_SECONDS):
        violations.append(str(ToolErrorCode.INVALID_TIMEOUT))
    return violations


@dataclass(frozen=True)
class ToolCall:
    """已批准的调用请求（ToolPort.invoke 输入之一）。

    approval_id / operation 相关字段由审批与账本链路（W05）装配；
    skill_* 为技能上下文（版本固定摘要随调用传递，供审计与一致性校验）。
    """

    tool: str
    tool_version: str
    args: dict
    owner_id: str
    task_id: str
    step_id: str
    logical_step: str = ""
    approval_id: str | None = None
    skill_slug: str | None = None
    skill_version: str | None = None
    skill_digest: str | None = None
    idempotency_key: str = ""


@dataclass(frozen=True)
class RestrictedContext:
    """受限上下文（ToolPort.invoke 输入之二）：网关据其构造策略上下文并做权限交集。

    skill_allowed_tools：技能固定版本的 allowed_tools（技能发起的调用必须落在其内）；
    非技能调用为 None。secret 数据等级在网关入口拒绝（与模型网关一致）。
    """

    owner_id: str
    task_id: str
    step_id: str
    data_level: DataLevel
    project_privacy: str = "private"
    scopes: frozenset[str] = frozenset()
    skill_slug: str | None = None
    skill_allowed_tools: frozenset[str] | None = None
    budget_exceeded: bool = False
    quota_ok: bool = True
    preauthorized: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ToolEvidence:
    """证据引用（ToolPort 输出契约之一）：受控证据引用而非原始大对象。"""

    kind: str  # tool_output / citation / artifact / external_receipt
    locator: str  # 引用定位（artifact_id、URL、内联摘要键等）
    digest: str = ""  # 内容校验值（SHA-256）
    detail: str = ""


@dataclass(frozen=True)
class ToolUsage:
    """工具用量：纯工具无 token；模型支撑工具记录 tokens（未知为 null）。"""

    duration_ms: int | None = None
    tokens: int | None = None
    items: int | None = None


@dataclass(frozen=True)
class ToolResult:
    """工具调用结果（Atlas-02 §M07 输出契约：status、data_ref、evidence、usage、
    external_receipt、error）。"""

    status: ToolStatus
    tool: str
    tool_version: str
    data_ref: str | None = None
    evidence: tuple[ToolEvidence, ...] = ()
    usage: ToolUsage = ToolUsage()
    external_receipt: dict | None = None  # 可信回执（仅摘要与受控证据引用）
    error: dict | None = None  # {"code": ..., "message": ...}
    payload: dict | None = None  # 小结果内联（大结果走 data_ref，W10 成果联动）


def content_digest(*parts: str) -> str:
    """内容摘要：多段规范化拼接后 SHA-256（技能正文与清单共用口径）。"""

    joined = "\u241f".join(parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def args_digest(args: dict) -> str:
    """参数摘要：键排序紧凑 JSON + SHA-256（与策略层规范化口径一致）。"""

    raw = json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 技能（清单、校验、版本固定）
# ---------------------------------------------------------------------------

# L5 效果：Agent 路径硬拒绝；技能申请即越权（无例外，策略表冻结）。
HARD_DENY_EFFECTS: frozenset[ActionEffect] = frozenset(
    {
        ActionEffect.HOST_SECRET,
        ActionEffect.PRIVILEGE_ESCALATION,
        ActionEffect.POLICY_MODIFY,
    }
)

# 有效风险 ≥ 该级别的效果属于写/出站类：技能申请须 limits 显式声明
# escalation_reviewed=true（审核人确认），否则按越权拒绝（ADR-0008）。
ESCALATION_REVIEW_RISK = RiskLevel.L3


@dataclass(frozen=True)
class SkillManifest:
    """技能清单（Atlas 单独保存的 manifest.json 内容 + Git/摘要记录）。"""

    slug: str
    name: str
    description: str
    version: str
    allowed_tools: tuple[str, ...] = ()
    input_schema: dict | None = None
    output_schema: dict | None = None
    checks: tuple[str, ...] = ()
    limits: dict = field(default_factory=dict)
    git_commit: str = ""
    content_digest: str = ""
    reviewed: bool = False  # 审核状态：新任务仅加载已审核版本
    enabled: bool = True
    published_at: datetime | None = None


@dataclass(frozen=True)
class SkillContent:
    """技能内容：清单 + SKILL.md 正文（操作步骤）。按名称和简介筛选后才加载正文。"""

    manifest: SkillManifest
    body: str


@dataclass(frozen=True)
class SkillPin:
    """技能版本固定（运行中禁止静默升级）：任务启动时固定当前已审核版本。

    运行中的任务一律使用固定摘要；固定版本缺失时诚实失败
    （SKILL_VERSION_MISSING），绝不静默切换到更新版本。
    """

    slug: str
    version: str
    digest: str


def validate_skill_manifest(
    manifest: SkillManifest, registered: dict[str, ToolDescriptor]
) -> list[str]:
    """技能清单校验纯函数：返回违规代码列表（空 = 通过）。

    规则（Atlas-02 §M07 + ADR-0008）：
    - MANIFEST_INVALID：slug/name/description/version 缺失，或 allowed_tools 为空。
    - SKILL_NOT_ALLOWED（工具维度）：allowed_tools 含未注册工具。
    - ESCALATION：申请 L5 效果工具（硬拒绝，无例外）；或申请有效风险 ≥ L3 的
      写/出站类工具而 limits 未声明 escalation_reviewed=true（越权）。
    - 技能正文、网页和模型输出均无权更改策略：清单不接受策略字段（未知键由
      文件存储层拒绝，见 adapters/skills/store.py）。
    """

    violations: list[str] = []
    if not manifest.slug or not manifest.name or not manifest.description or not manifest.version:
        violations.append(str(ToolErrorCode.MANIFEST_INVALID))
    if not manifest.allowed_tools:
        violations.append(str(ToolErrorCode.MANIFEST_INVALID))
    escalation_reviewed = bool(manifest.limits.get("escalation_reviewed", False))
    for tool_name in manifest.allowed_tools:
        descriptor = registered.get(tool_name)
        if descriptor is None:
            violations.append(str(ToolErrorCode.SKILL_NOT_ALLOWED))
            continue
        if descriptor.effect in HARD_DENY_EFFECTS:
            violations.append(str(ToolErrorCode.ESCALATION))
            continue
        risk = descriptor.effective_risk
        if (
            risk is not None
            and RISK_ORDER[risk] >= RISK_ORDER[ESCALATION_REVIEW_RISK]
            and not escalation_reviewed
        ):
            violations.append(str(ToolErrorCode.ESCALATION))
    # 去重保序
    seen: set[str] = set()
    unique: list[str] = []
    for violation in violations:
        if violation not in seen:
            seen.add(violation)
            unique.append(violation)
    return unique


def resolve_skill_pin(
    pin: SkillPin | None,
    reviewed: SkillManifest | None,
    by_slug_version: dict[tuple[str, str], SkillManifest],
) -> SkillManifest:
    """版本解析纯函数（版本固定语义）：

    - 有固定版本：按 (slug, version) 取回；缺失 → SKILL_VERSION_MISSING
      （禁止静默升级）；存在则原样返回（即使已被升级/禁用，运行中任务仍用旧摘要）。
    - 无固定版本（新任务）：仅加载已审核且启用的当前版本；缺失 → SKILL_NOT_FOUND。
    """

    if pin is not None:
        found = by_slug_version.get((pin.slug, pin.version))
        if found is None or found.content_digest != pin.digest:
            raise SkillVersionMissingError(pin)
        return found
    if reviewed is None or not reviewed.reviewed or not reviewed.enabled:
        raise SkillNotFoundError(pin.slug if pin else "")
    return reviewed


class SkillVersionMissingError(Exception):
    """固定版本缺失：运行中任务不得静默升级（诚实失败）。"""

    def __init__(self, pin: SkillPin):
        super().__init__(f"技能固定版本缺失：{pin.slug}@{pin.version}（{pin.digest[:12]}）")
        self.pin = pin


class SkillNotFoundError(Exception):
    """技能不存在或未审核/未启用。"""

    def __init__(self, slug: str):
        super().__init__(f"技能不存在或不可加载：{slug}")
        self.slug = slug


# ---------------------------------------------------------------------------
# MCP 服务（仅从已配置服务中选择；工具列表/参数变化需审核）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class McpServiceSpec:
    """MCP 服务配置项（受信配置；密钥只以文件路径出现）。"""

    service_id: str
    transport: str  # streamable-http / sse / stdio
    endpoint: str
    allowed: bool = True  # 仅从已配置且允许的服务中选择
    baseline_tools: tuple[str, ...] = ()  # 已审核的工具列表基线
    notes: str = ""


@dataclass(frozen=True)
class McpToolChange:
    """MCP 工具列表变化：需审核后才能使用（变化前工具不可调用）。"""

    service_id: str
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()

    @property
    def requires_review(self) -> bool:
        return bool(self.added or self.removed)


def diff_mcp_tools(
    service_id: str, baseline: tuple[str, ...], current: tuple[str, ...]
) -> McpToolChange | None:
    """基线与当前工具列表差异（纯函数）；无变化返回 None。"""

    baseline_set = set(baseline)
    current_set = set(current)
    added = tuple(sorted(current_set - baseline_set))
    removed = tuple(sorted(baseline_set - current_set))
    if not added and not removed:
        return None
    return McpToolChange(service_id=service_id, added=added, removed=removed)
