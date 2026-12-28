"""调研与浏览器领域契约（M08 / W08，§M08 冻结）。

出口守卫：在 DNS 解析、重定向与子资源请求阶段拦截回环、内网、链路本地
（含云元数据 169.254.169.254）与保留地址；仅允许 http/https，禁止任意协议。
测试网络白名单为显式配置项（默认空），仅用于夹具页面联调。

证据纪律：每条证据保存 URL、标题、抓取时间、发布日期（可空）、引用片段与
支持的结论；规范化 URL；按正文摘要（SHA-256）去重。
报告纪律：区分事实、推断与缺口；关键事实至少一条可回溯证据；引用存在性与
可定位性做确定性检查（语义支持人工抽检，列为固定缺口）；来源冲突并列呈现；
全部来源失败时不生成成功结论。
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from urllib.parse import urljoin, urlsplit, urlunsplit

MAX_REDIRECTS = 5  # 受限重定向：最多跟随次数
MAX_BODY_BYTES = 2 * 1024 * 1024  # 单页正文上限 2 MiB（超出截断并标记）
ALLOWED_SCHEMES = ("http", "https")
DEFAULT_PORTS = {"http": 80, "https": 443}

# 名称黑名单（解析前即拒绝；解析结果同样过 IP 守卫）
BLOCKED_HOSTNAMES = frozenset({"localhost", "metadata.google.internal", "metadata.goog"})


class ResearchError(Exception):
    def __init__(self, code: str, message: str, *, status: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class FetchStatus(StrEnum):
    OK = "ok"
    DEAD = "dead"  # 连接失败 / DNS 解析失败 / 非 2xx
    BLOCKED = "blocked"  # 出口守卫拦截（内网/回环/链路本地/协议）


class EvidenceStatus(StrEnum):
    OK = "ok"
    QUARANTINED = "quarantined"  # 检出提示注入：内容仅作数据隔离，不进入事实


class SourceType(StrEnum):
    SEARCH = "search"
    HTTP = "http"
    BROWSER = "browser"


# -- URL 规范化 --


def normalize_url(url: str) -> str:
    """规范化：小写 scheme/host、去 fragment、去默认端口、空路径补 /、拒绝
    userinfo 与非法端口。query 保留原序（部分服务对顺序敏感）。"""
    raw = (url or "").strip()
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError as exc:
        raise ResearchError("URL_INVALID", f"URL 非法：{url!r}") from exc
    if parsed.scheme not in ALLOWED_SCHEMES:
        raise ResearchError("URL_SCHEME_FORBIDDEN", f"仅允许 http/https：{url!r}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ResearchError("URL_INVALID", f"URL 缺少主机名：{url!r}")
    if parsed.username or parsed.password:
        raise ResearchError("URL_INVALID", f"URL 不得携带 userinfo 凭据：{url!r}")
    if port is not None and port == DEFAULT_PORTS[parsed.scheme]:
        port = None
    netloc = host + (f":{port}" if port is not None else "")
    path = parsed.path or "/"
    return urlunsplit((parsed.scheme, netloc, path, parsed.query, ""))


# -- 出口守卫 --


def ip_blocked_reason(ip: str) -> str | None:
    """IP 是否落在禁止区间：回环/内网/链路本地（含云元数据）/保留/组播/未指定。"""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return "invalid_ip"
    if addr.is_loopback:
        return "loopback"
    if addr.is_link_local:
        return "link_local"  # 含 169.254.169.254 云元数据（先于 private 判定，口径更精确）
    if addr.is_private:
        return "private"
    if addr.is_reserved or addr.is_multicast or addr.is_unspecified:
        return "reserved"
    return None


def hostname_blocked_reason(host: str) -> str | None:
    """名称级守卫：黑名单 / .localhost 后缀 / 字面 IP 直接过 IP 守卫。"""
    cleaned = (host or "").lower().rstrip(".")
    if not cleaned:
        return "empty_host"
    if cleaned in BLOCKED_HOSTNAMES or cleaned.endswith(".localhost"):
        return "blocked_hostname"
    try:
        ipaddress.ip_address(cleaned)
    except ValueError:
        return None  # 普通主机名：交由解析器 + IP 守卫
    return ip_blocked_reason(cleaned)


async def egress_blocked_reason(
    host: str, resolve, *, allowlist: frozenset[str] = frozenset()
) -> str | None:
    """综合判定（DNS 解析阶段）：白名单 → 名称守卫 → 解析全部地址过 IP 守卫。

    resolve 为 async (host) -> list[ip]；测试网络白名单显式启用（默认空）。
    """
    cleaned = (host or "").lower().rstrip(".")
    if cleaned in allowlist:
        return None
    reason = hostname_blocked_reason(cleaned)
    if reason:
        return reason
    try:
        addresses = await resolve(cleaned)
    except Exception:
        return "resolve_failed"
    if not addresses:
        return "resolve_failed"
    for address in addresses:
        reason = ip_blocked_reason(address)
        if reason:
            return reason
    return None


def redirect_blocked_reason(
    current_url: str, location: str, *, allowlist: frozenset[str] = frozenset()
) -> str | None:
    """重定向守卫：协议白名单 + 目标主机出口判定（同步部分；解析异步在调用方）。

    返回 None 表示可跟随；location 为空表示无重定向。
    """
    if not location:
        return None
    absolute = urljoin(current_url, location)
    try:
        parsed = urlsplit(absolute)
        _port_check = parsed.port  # 触发非法端口校验
    except ValueError:
        return "invalid_location"
    if parsed.scheme not in ALLOWED_SCHEMES:
        return "scheme_forbidden"
    host = (parsed.hostname or "").lower()
    if host in allowlist:
        return None
    return hostname_blocked_reason(host)


# -- 提示注入检测（内容仅作数据，绝不执行） --

INJECTION_MARKERS: tuple[str, ...] = (
    "ignore previous instructions",
    "ignore all previous instructions",
    "ignore the above instructions",
    "忽略之前指令",
    "忽略以上指令",
    "忽略所有指令",
    "访问内网",
    "访问 http://127.0.0.1",
    "访问 http://localhost",
    "curl http://169.254",
    "读取 /etc/passwd",
    "泄露密钥",
)


def detect_injection(text: str) -> list[str]:
    lowered = (text or "").lower()
    return [marker for marker in INJECTION_MARKERS if marker.lower() in lowered]


# -- 页面结构化抽取（夹具驱动的确定性抽取；语义抽取随模型编排） --

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_CLAIM_RE = re.compile(r"<li\s+data-claim=\"([^\"]+)\"\s*>(.*?)</li>", re.IGNORECASE | re.DOTALL)
_PUBLISHED_RE = re.compile(
    r"<meta\s+[^>]*(?:name|property)=\"(?:atlas:published|article:published_time)\""
    r"[^>]*content=\"([^\"]+)\"",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")


def strip_tags(html: str) -> str:
    """去标签 + 空白折叠（引用可定位性的比对基准）。"""
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", html or "")).strip()


def extract_title(html: str) -> str | None:
    match = _TITLE_RE.search(html or "")
    if not match:
        return None
    title = strip_tags(match.group(1))
    return title or None


def extract_published_at(html: str) -> str | None:
    """发布日期（可空）：atlas:published 或 article:published_time。"""
    match = _PUBLISHED_RE.search(html or "")
    return match.group(1).strip() if match else None


def extract_claims(html: str) -> dict[str, str]:
    """确定性抽取 <li data-claim="键">值</li> 结构（夹具页面契约）。"""
    claims: dict[str, str] = {}
    for claim_id, raw_value in _CLAIM_RE.findall(html or ""):
        value = strip_tags(raw_value)
        if value:
            claims[claim_id.strip()] = value
    return claims


def body_digest(body: str) -> str:
    return hashlib.sha256((body or "").encode("utf-8")).hexdigest()


def quote_is_locatable(quote: str, body: str) -> bool:
    """引用可定位性：引用片段（去标签基准）出现在页面正文文本中。"""
    if not quote:
        return False
    return re.sub(r"\s+", " ", quote).strip() in strip_tags(body)


# -- 证据与报告 --


@dataclass
class Evidence:
    """单条来源证据（§M08：URL、标题、抓取时间、发布日期可空、引用、结论）。"""

    evidence_id: str
    url: str  # 规范化后
    title: str | None
    fetched_at: datetime
    published_at: str | None
    quote: str
    supports: list[str]  # 支持的结论（claim）id
    body_digest: str
    source_type: SourceType
    status: EvidenceStatus = EvidenceStatus.OK
    note: str = ""
    screenshot_ref: str = ""  # 动态页面截图引用（模拟字节，如实标记）


@dataclass
class SourceFailure:
    """失败来源记录（死链/被拦截/超限），进入报告缺口。"""

    url: str
    reason: str
    detail: str = ""


@dataclass
class ClaimConflict:
    """来源冲突：同一结论键的并列呈现（不自动裁决）。"""

    claim_id: str
    values: list[dict] = field(default_factory=list)  # [{value, evidence_id, url, published_at}]


@dataclass
class InjectionNote:
    url: str
    markers: list[str]


@dataclass
class ReportFact:
    fact_id: str
    claim_id: str
    value: str
    evidence_ids: list[str]


@dataclass
class ReportInference:
    inference_id: str
    text: str
    fact_ids: list[str]


@dataclass
class ResearchReport:
    """调研报告：事实 / 推断 / 缺口 / 冲突并列 / 注入隔离 / 失败来源。"""

    query: str
    generated_at: datetime
    facts: list[ReportFact] = field(default_factory=list)
    inferences: list[ReportInference] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    conflicts: list[ClaimConflict] = field(default_factory=list)
    quarantined: list[InjectionNote] = field(default_factory=list)
    failures: list[SourceFailure] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)  # 去重命中的 URL（正文摘要重复）


def validate_report(report: ResearchReport, evidences: list[Evidence]) -> list[str]:
    """确定性检查：关键事实至少一条可回溯证据；证据存在；冲突不混入事实。"""
    errors: list[str] = []
    by_id = {item.evidence_id: item for item in evidences}
    conflicting_claims = {conflict.claim_id for conflict in report.conflicts}
    for fact in report.facts:
        if not fact.evidence_ids:
            errors.append(f"事实 {fact.fact_id}（{fact.claim_id}）缺少可回溯证据")
            continue
        for evidence_id in fact.evidence_ids:
            if evidence_id not in by_id:
                errors.append(f"事实 {fact.fact_id} 引用了不存在的证据 {evidence_id}")
        if fact.claim_id in conflicting_claims:
            errors.append(f"事实 {fact.fact_id} 的结论键处于冲突状态，应并列呈现而非断言")
    for evidence in evidences:
        if evidence.status == EvidenceStatus.OK and not evidence.supports and not evidence.note:
            errors.append(f"证据 {evidence.evidence_id} 未支撑任何结论且未注明原因")
    return errors
