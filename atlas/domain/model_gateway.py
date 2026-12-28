"""模型网关领域（M04 / W04）：请求/结果契约、上下文预算、数据边界与路由决策。

按 Atlas-02 §M04 冻结：
- 端口输入含 purpose、message_refs、privacy、allowed_targets、tool_schema、output_schema、
  timeout、token_budget；输出含 text 或 validated_object、tool_proposals、provider、model_id、
  usage、price_version、finish_reason、request_id。
- 三种模式：private（私网批准模型；不可用时延迟重试，超限失败并提示，不自动转云）、
  auto（先按数据边界过滤，再按任务评测与可用性排序，只在同等授权集合内回退）、
  quality（授权集合中该任务评测最优者；说明实际模型与降级原因；指定严格型号时停止）。
- 上下文预算先保留输出和工具空间，再加入目标、约束、项目摘要、相关证据和近期对话；
  过长证据分页取回，不静默截断用户约束。
- 按请求记录输入输出 token、耗时和费用；未知字段写 null。
- secret 仅由凭据代理用于认证，禁止进入提示词 → 网关入口即拒绝。

本模块只依赖标准库与 atlas.domain.policy（冻结策略表），不做任何 I/O。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlparse

from atlas.domain.policy import (
    ActionEffect,
    ActionProposal,
    DataLevel,
    RiskLevel,
)


class ModelMode(StrEnum):
    """路由模式（Atlas-02 §M04 表）。"""

    PRIVATE = "private"  # 私网批准模型；不自动转云
    AUTO = "auto"  # 数据边界过滤 → 评测/可用性排序 → 同等授权集合内回退
    QUALITY = "quality"  # 授权集合中评测最优；说明降级原因


class ProviderKind(StrEnum):
    """供应商类别：私网批准（如 Spark/myllmapi）与商业云。

    本环境无获准商业 API：云供应商仅以 HTTP 模拟器接入（如实标记）。
    """

    PRIVATE_NET = "private_net"
    CLOUD = "cloud"


class ModelCapability(StrEnum):
    """能力探测项（Atlas-02 §M04：探测生成、流式、JSON、工具调用、视觉、上下文长度、
    限流行为，逐项记录实测能力）。"""

    GENERATE = "generate"
    STREAM = "stream"
    JSON_MODE = "json_mode"
    TOOL_CALLS = "tool_calls"
    VISION = "vision"
    CONTEXT_LENGTH = "context_length"
    RATE_LIMIT = "rate_limit"


class ProbeStatus(StrEnum):
    """探测结论：真实通过 / 失败 / 未验证 / 模拟。"""

    PASS = "pass"
    FAIL = "fail"
    UNVERIFIED = "unverified"
    SIMULATED = "simulated"


@dataclass(frozen=True)
class CapabilityProbeRecord:
    """单项能力探测记录（能力探测报告的行）。"""

    provider: str
    capability: ModelCapability
    status: ProbeStatus
    detail: str = ""
    measured_at: datetime | None = None


@dataclass(frozen=True)
class PriceSpec:
    """价格表（元/千 token）。缺失字段为 None（未知价格）；版本随价格表冻结。"""

    input_price: float | None = None
    output_price: float | None = None
    currency: str | None = None
    version: str | None = None


@dataclass(frozen=True)
class ProviderSpec:
    """供应商注册项。

    模型地址来自服务端受信配置；api_key_file 只是密钥文件路径，配置与日志中
    永不出现密钥明文（Atlas-01 安全基线）。
    """

    provider_id: str
    kind: ProviderKind
    base_url: str
    models: tuple[str, ...]
    api_key_file: str = ""
    quality_score: float = 0.0  # 任务评测分：auto/quality 模式排序依据
    available: bool = True
    price: PriceSpec | None = None  # None → 未知价格（usage.cost 记 null）
    simulated: bool = False  # HTTP 模拟器：接口兼容性未证实时先行支持（Atlas-02 §M04）
    notes: str = ""

    @property
    def domain(self) -> str:
        """出站目标域名（策略目的地校验与预授权绑定使用）。"""

        return urlparse(self.base_url).netloc


class GatewayErrorCode(StrEnum):
    """网关错误映射表代码（机器可读；供应商 HTTP 细节在适配器层映射到此）。"""

    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    RATE_LIMITED = "RATE_LIMITED"
    TIMEOUT = "TIMEOUT"
    INVALID_OUTPUT_FORMAT = "INVALID_OUTPUT_FORMAT"
    TOOL_SCHEMA_INVALID = "TOOL_SCHEMA_INVALID"
    TOKEN_BUDGET_EXCEEDED = "TOKEN_BUDGET_EXCEEDED"
    POLICY_DENIED = "POLICY_DENIED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    SECRET_FORBIDDEN = "SECRET_FORBIDDEN"
    UNKNOWN_MODEL = "UNKNOWN_MODEL"
    NO_CANDIDATE = "NO_CANDIDATE"


# 可重试错误码（网关重试循环依据）。
GATEWAY_RETRYABLE: frozenset[GatewayErrorCode] = frozenset(
    {
        GatewayErrorCode.PROVIDER_UNAVAILABLE,
        GatewayErrorCode.RATE_LIMITED,
        GatewayErrorCode.TIMEOUT,
    }
)

#: 格式类错误修正上限：解析失败最多修正一次（Atlas-02 §M04）；超过按次数停止。
FORMAT_REPAIR_LIMIT = 1
#: private 模式延迟重试上限：超限失败并提示，不自动转云。
PRIVATE_MODE_RETRY_LIMIT = 3
#: 429 重试上限：按次数停止。
RATE_LIMIT_RETRY_LIMIT = 3
#: 重试退避基数秒（指数退避；sleep 可注入以便测试）。
RETRY_BACKOFF_BASE_SECONDS = 2.0
#: 上下文预算：为输出（含推理模型思维链 token）保留的比例。
OUTPUT_RESERVE_RATIO = 0.30
#: 工具 schema 的每条目最低 token 预留。
TOOL_SCHEMA_RESERVE_PER_TOOL = 96

#: 模型网关工具标识（ActionProposal.tool；W05 冻结要求经 PolicyPort 评估）。
MODEL_GATEWAY_TOOL = "model_gateway"
MODEL_GATEWAY_TOOL_VERSION = "w04-1"


@dataclass(frozen=True)
class ContextSegments:
    """上下文段（Atlas-02 §M04 加入顺序：目标、约束、项目摘要、相关证据、近期对话）。"""

    goal: str = ""
    constraints: tuple[str, ...] = ()  # 用户约束：永不静默截断
    project_summary: str = ""
    evidence: tuple[str, ...] = ()  # 过长证据由调用方分页取回；本层只决定装得下的部分
    recent: tuple[dict, ...] = ()  # [{"role": ..., "content": ...}]


@dataclass(frozen=True)
class ModelRequest:
    """模型网关请求（Atlas-02 §M04 端口输入契约）。

    message_refs 由调用方展开为 context 各段（引用解析属 W06 知识端口职责）。
    """

    request_id: str
    purpose: str
    privacy: DataLevel
    context: ContextSegments = ContextSegments()
    allowed_targets: frozenset[str] = frozenset()  # 获准出站目标（域名）；空集 = 默认拒绝
    tool_schema: tuple[dict, ...] = ()  # [{"name", "description", "parameters"}]
    output_schema: dict | None = None  # 结构化输出 JSON Schema
    timeout_seconds: float = 60.0
    token_budget: int | None = None  # 输入+输出总预算；None 不限
    mode: ModelMode = ModelMode.AUTO
    strict_model: str | None = None  # 指定严格型号：不可用时停止（quality 模式）
    owner_id: str = ""
    task_id: str = ""
    step_id: str = ""


@dataclass(frozen=True)
class ToolProposal:
    """工具/动作提案。

    native=True：供应商原生工具调用；False：文本解析出的动作提案——仅当无原生
    工具调用时允许，且必须经 schema 验证；解析失败最多修正一次。
    """

    name: str
    args: dict
    schema_valid: bool
    repair_attempts: int = 0
    native: bool = False


@dataclass(frozen=True)
class Usage:
    """用量与费用（按请求记录）：未知字段一律 null（Atlas-02 §M04）。"""

    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None  # qwen4 推理模型：思维链 token 计入 completion
    latency_ms: int | None = None
    cost: float | None = None  # 未知价格 → null，展示为「未知」
    price_version: str | None = None
    currency: str | None = None


@dataclass(frozen=True)
class ModelResult:
    """模型网关结果（Atlas-02 §M04 端口输出契约）。"""

    request_id: str
    provider: str
    model_id: str
    text: str | None = None
    validated_object: dict | None = None
    tool_proposals: tuple[ToolProposal, ...] = ()
    usage: Usage = Usage()
    finish_reason: str = ""
    degrade_reason: str | None = None  # 实际模型与降级原因说明（quality 模式）


@dataclass(frozen=True)
class StreamChunk:
    """流式响应块：usage 与 finish_reason 出现在末块。"""

    request_id: str
    provider: str
    model_id: str
    delta: str = ""
    tool_call: dict | None = None  # 原生工具调用片段
    usage: Usage | None = None
    finish_reason: str = ""


class GatewayError(Exception):
    """网关错误：code 为错误映射表代码；retryable 决定重试循环行为。"""

    def __init__(
        self,
        code: GatewayErrorCode,
        message: str,
        *,
        retryable: bool | None = None,
        attempts: int = 0,
        details: dict | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable if retryable is not None else code in GATEWAY_RETRYABLE
        self.attempts = attempts
        self.details = details or {}


def estimate_tokens(text: str) -> int:
    """token 估算（仅预算用，不用于计费）：CJK 字符 ≈ 1 token，其余 ≈ 4 字符/token。

    估算口径见 ADR-0007；计费与配额以供应商返回的 usage 为准。
    """

    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return cjk + math.ceil(other / 4)


@dataclass(frozen=True)
class ContextBudgetPlan:
    """上下文预算计划。overflow=True 表示保留空间后仍超预算：
    调用方须失败并提示（TOKEN_BUDGET_EXCEEDED），不静默截断用户约束。"""

    messages: tuple[dict, ...]
    estimated_tokens: int
    reserved_output_tokens: int
    reserved_tool_tokens: int
    dropped_evidence: tuple[int, ...] = ()  # 未装入的证据下标（调用方分页取回）
    dropped_recent: tuple[int, ...] = ()
    overflow: bool = False


def plan_context(
    segments: ContextSegments,
    *,
    tool_schema: Sequence[dict] = (),
    token_budget: int | None = None,
) -> ContextBudgetPlan:
    """上下文预算纯函数（Atlas-02 §M04）。

    顺序：先保留输出与工具空间，再加入目标、约束、项目摘要、相关证据、近期对话。
    用户约束永不静默截断；证据装不下时记录 dropped_evidence 由调用方分页取回。
    """

    reserved_output = max(256, int(token_budget * OUTPUT_RESERVE_RATIO)) if token_budget else 256
    reserved_tools = TOOL_SCHEMA_RESERVE_PER_TOOL * len(tool_schema)

    fixed_parts: list[str] = []
    if segments.goal:
        fixed_parts.append(segments.goal)
    fixed_parts.extend(segments.constraints)  # 约束完整保留，永不截断
    if segments.project_summary:
        fixed_parts.append(segments.project_summary)

    fixed_tokens = sum(estimate_tokens(part) for part in fixed_parts)
    used = fixed_tokens + reserved_output + reserved_tools

    if token_budget is not None and used > token_budget:
        # 预算不足以容纳固定段：约束完整保留在 messages 中供审计，overflow 交调用方失败
        overflow_messages: tuple[dict, ...] = (
            ({"role": "system", "content": "\n\n".join(fixed_parts)},) if fixed_parts else ()
        )
        return ContextBudgetPlan(
            messages=overflow_messages,
            estimated_tokens=used,
            reserved_output_tokens=reserved_output,
            reserved_tool_tokens=reserved_tools,
            overflow=True,
        )

    built: list[dict] = []
    if fixed_parts:
        built.append({"role": "system", "content": "\n\n".join(fixed_parts)})

    dropped_evidence: list[int] = []
    for index, evidence in enumerate(segments.evidence):
        cost = estimate_tokens(evidence)
        if token_budget is not None and used + cost > token_budget:
            dropped_evidence.append(index)
            continue
        built.append({"role": "user", "content": f"[证据 {index}] {evidence}"})
        used += cost

    dropped_recent: list[int] = []
    for index, turn in enumerate(segments.recent):
        cost = estimate_tokens(str(turn.get("content", "")))
        if token_budget is not None and used + cost > token_budget:
            dropped_recent.append(index)
            continue
        built.append({"role": str(turn.get("role", "user")), "content": turn.get("content", "")})
        used += cost

    return ContextBudgetPlan(
        messages=tuple(built),
        estimated_tokens=used,
        reserved_output_tokens=reserved_output,
        reserved_tool_tokens=reserved_tools,
        dropped_evidence=tuple(dropped_evidence),
        dropped_recent=tuple(dropped_recent),
    )


# ---------------------------------------------------------------------------
# 数据边界与路由（Atlas-02 §M04 三模式 + §M05 数据等级）
# ---------------------------------------------------------------------------


def cloud_egress_allowed(level: DataLevel) -> bool:
    """云出站只允许 public：personal 默认私有，confidential 限指定私有环境。"""

    return level is DataLevel.PUBLIC


def private_net_allowed(level: DataLevel) -> bool:
    """私网批准模型可处理 public/personal/confidential（confidential 另受项目隐私校验）。"""

    return level in (DataLevel.PUBLIC, DataLevel.PERSONAL, DataLevel.CONFIDENTIAL)


@dataclass(frozen=True)
class CandidateRejection:
    """候选过滤拒绝记录（进入路由日志审计）。"""

    provider_id: str
    reason: str  # SECRET_FORBIDDEN / UNAVAILABLE / CLOUD_NOT_ALLOWED_FOR_LEVEL /
    # PRIVATE_LEVEL_REQUIRES_PRIVATE / TARGET_NOT_AUTHORIZED / STRICT_MODEL_MISMATCH


def filter_candidates(
    providers: Sequence[ProviderSpec], request: ModelRequest
) -> tuple[list[ProviderSpec], list[CandidateRejection]]:
    """数据边界与目的地硬过滤（三种模式共用）。

    allowed_targets 为空集 = 无显式授权 → 默认拒绝（NO_CANDIDATE）。
    """

    allowed: list[ProviderSpec] = []
    rejected: list[CandidateRejection] = []
    for spec in providers:
        if request.privacy is DataLevel.SECRET:
            rejected.append(CandidateRejection(spec.provider_id, "SECRET_FORBIDDEN"))
            continue
        if not spec.available:
            rejected.append(CandidateRejection(spec.provider_id, "UNAVAILABLE"))
            continue
        if spec.kind is ProviderKind.CLOUD and not cloud_egress_allowed(request.privacy):
            rejected.append(CandidateRejection(spec.provider_id, "CLOUD_NOT_ALLOWED_FOR_LEVEL"))
            continue
        if spec.kind is ProviderKind.PRIVATE_NET and not private_net_allowed(request.privacy):
            rejected.append(CandidateRejection(spec.provider_id, "PRIVATE_LEVEL_REQUIRES_PRIVATE"))
            continue
        if spec.domain not in request.allowed_targets:
            rejected.append(CandidateRejection(spec.provider_id, "TARGET_NOT_AUTHORIZED"))
            continue
        if request.strict_model and request.strict_model not in spec.models:
            rejected.append(CandidateRejection(spec.provider_id, "STRICT_MODEL_MISMATCH"))
            continue
        allowed.append(spec)
    return allowed, rejected


def order_candidates(providers: Sequence[ProviderSpec], mode: ModelMode) -> list[ProviderSpec]:
    """模式排序（Atlas-02 §M04 表）。

    - private：仅私网候选；网关层硬约束——任何情况下不得把云加入回退。
    - auto：评测分与可用性排序；回退只发生在过滤后的同等授权集合内。
    - quality：评测最优在前；降级说明由调用方按实际选用生成。
    """

    pool = (
        [p for p in providers if p.kind is ProviderKind.PRIVATE_NET]
        if mode is ModelMode.PRIVATE
        else list(providers)
    )
    return sorted(pool, key=lambda p: (-int(p.available), -p.quality_score, p.provider_id))


def model_effect(kind: ProviderKind) -> ActionEffect:
    """供应商类别 → 策略效果（ADR-0007 扩展冻结表）。"""

    if kind is ProviderKind.PRIVATE_NET:
        return ActionEffect.MODEL_PRIVATE_INFERENCE
    return ActionEffect.MODEL_CLOUD_EGRESS


def build_egress_proposal(
    spec: ProviderSpec, request: ModelRequest, model_id: str
) -> ActionProposal:
    """出站动作提案（W05 冻结：W04 必须产出 ActionProposal 并经 PolicyPort 评估）。

    params 只绑定 model_id（purpose 随请求变化，不参与预授权绑定）；
    content_checksum 为空串：预授权表达「这类动作一律放行」（目标+效果+等级+模型）。
    """

    return ActionProposal(
        tool=MODEL_GATEWAY_TOOL,
        tool_version=MODEL_GATEWAY_TOOL_VERSION,
        effect=model_effect(spec.kind),
        risk=RiskLevel.L1 if spec.kind is ProviderKind.PRIVATE_NET else RiskLevel.L3,
        target=spec.domain,
        data_level=request.privacy,
        params={"model_id": model_id},
        content_checksum="",
    )


def cloud_preauth_digests(specs: Sequence[ProviderSpec], policy_version: str) -> frozenset[str]:
    """云出站（L3）精确预授权摘要：按（供应商, 模型, 目标域名, public）从受信注册表生成。

    语义见 compute_preauth_digest 文档字符串；未来由 W07 授权存储接管生成入口。
    """

    from atlas.domain.policy import compute_preauth_digest

    digests: set[str] = set()
    for spec in specs:
        if spec.kind is not ProviderKind.CLOUD:
            continue
        for model_id in spec.models:
            digests.add(
                compute_preauth_digest(
                    tool=MODEL_GATEWAY_TOOL,
                    tool_version=MODEL_GATEWAY_TOOL_VERSION,
                    params={"model_id": model_id},
                    target=spec.domain,
                    content_checksum="",
                    policy_version=policy_version,
                    risk=RiskLevel.L3,
                    data_level=DataLevel.PUBLIC,
                    effect=ActionEffect.MODEL_CLOUD_EGRESS,
                )
            )
    return frozenset(digests)


# ---------------------------------------------------------------------------
# 用量映射与路由日志
# ---------------------------------------------------------------------------


def _as_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def compute_usage(
    *,
    raw_usage: dict | None,
    latency_ms: int | None,
    price: PriceSpec | None,
) -> Usage:
    """用量映射：供应商返回缺失的字段记 null；未知价格 → cost/price_version 记 null。"""

    raw = raw_usage or {}
    input_tokens = _as_int(raw.get("prompt_tokens"))
    output_tokens = _as_int(raw.get("completion_tokens"))
    reasoning_tokens: int | None = None
    details = raw.get("completion_tokens_details")
    if isinstance(details, dict):
        reasoning_tokens = _as_int(details.get("reasoning_tokens"))

    cost: float | None = None
    price_version: str | None = None
    currency: str | None = None
    if price is not None:
        price_version = price.version
        currency = price.currency
        if (
            price.input_price is not None
            and price.output_price is not None
            and input_tokens is not None
            and output_tokens is not None
        ):
            cost = round(
                input_tokens / 1000 * price.input_price + output_tokens / 1000 * price.output_price,
                6,
            )
    return Usage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        reasoning_tokens=reasoning_tokens,
        latency_ms=latency_ms,
        cost=cost,
        price_version=price_version,
        currency=currency,
    )


@dataclass(frozen=True)
class RoutingLogRecord:
    """路由日志（按请求一条）：审计出站路径、降级原因与用量。

    私密请求的审计要点：egress_target 只能是私网目标；云/搜索出口须为零。
    """

    request_id: str
    recorded_at: datetime
    mode: str
    privacy: str
    owner_id: str
    task_id: str
    step_id: str
    candidates: tuple[str, ...]  # 硬过滤后的候选供应商 ID
    rejections: tuple[tuple[str, str], ...]  # (供应商 ID, 拒绝原因)
    chosen_provider: str | None
    chosen_model: str | None
    egress_target: str | None  # 实际出站域名；None = 未发生出站
    policy_decision: str | None
    policy_reasons: tuple[str, ...]
    outcome: str  # "success" 或错误代码
    error_code: str | None
    attempts: int
    latency_ms: int | None
    usage: Usage | None
    degrade_reason: str | None = None


def usage_display(usage: Usage) -> str:
    """用量展示串：费用未知显示「未知」（AT04 通过条件：缺价显示未知）。"""

    if usage.cost is None:
        cost_text = "未知"
    elif usage.currency:
        cost_text = f"{usage.cost} {usage.currency}"
    else:
        cost_text = str(usage.cost)
    return (
        f"输入 {usage.input_tokens if usage.input_tokens is not None else '未知'} / "
        f"输出 {usage.output_tokens if usage.output_tokens is not None else '未知'} / "
        f"费用 {cost_text}"
    )
