"""HTTP 抓取适配器（真实 HTTP）：出口守卫 + 受限重定向 + 正文摘要。

守卫纪律（§M08）：请求前对主机做出口判定（白名单 → 名称守卫 → DNS 解析 →
IP 守卫）；每个 3xx 先过重定向守卫（协议白名单 + 目标主机判定），被拦截
时绝不向目标发出请求；解析失败记 dead（不可达），守卫命中记 blocked。
非 2xx / 连接错误 → dead；超过正文上限 → 截断并标记。
"""

from __future__ import annotations

import ipaddress
from contextlib import nullcontext
from urllib.parse import urljoin, urlsplit

import httpx

from atlas.domain.research import (
    MAX_BODY_BYTES,
    MAX_REDIRECTS,
    FetchStatus,
    ResearchError,
    body_digest,
    egress_blocked_reason,
    extract_published_at,
    extract_title,
    normalize_url,
    redirect_blocked_reason,
)
from atlas.ports.research import FetchOutcome

_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})


def _dead_or_blocked(reason: str, url: str, *, redirected: int, note: str = "") -> FetchOutcome:
    status = FetchStatus.DEAD if "resolve_failed" in reason else FetchStatus.BLOCKED
    return FetchOutcome(
        url=url, status=status, redirected=redirected, note=note or f"egress:{reason}"
    )


class HttpFetchAdapter:
    def __init__(
        self,
        *,
        resolver,
        allowlist: frozenset[str] = frozenset(),
        client: httpx.AsyncClient | None = None,
        max_redirects: int = MAX_REDIRECTS,
    ):
        self._resolver = resolver
        self._allowlist = frozenset(allowlist)
        self._client = client
        self._max_redirects = max_redirects

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()

    async def _request(self, url: str) -> tuple[int, str, bytes]:
        # 将连接固定到校验过的 IP，避免连接时再次查询 DNS。每跳独立连接，不转发 Cookie。
        target = httpx.URL(url)
        host = target.raw_host.decode("ascii")
        if host not in self._allowlist:
            if target.port is not None:
                raise ValueError("non-standard port")
            addresses = await self._resolver.resolve(host)
            if not addresses:
                raise OSError("resolve_failed")
            ips = [ipaddress.ip_address(ip) for ip in addresses]
            if not all(ip.is_global and not ip.is_multicast for ip in ips):
                raise ValueError("non-public destination")
            target = target.copy_with(host=str(min(ips, key=lambda ip: ip.version)))
        context = (
            nullcontext(self._client)
            if self._client is not None
            else httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False)
        )
        async with (
            context as client,
            client.stream(
                "GET",
                target,
                headers={"Host": httpx.URL(url).netloc.decode(), "Accept-Encoding": "identity"},
                extensions={"sni_hostname": host},
            ) as response,
        ):
            data = bytearray()
            if response.status_code == 200:
                async for chunk in response.aiter_bytes(65536):
                    data.extend(chunk)
                    if len(data) > MAX_BODY_BYTES:
                        break
            return response.status_code, response.headers.get("location", ""), bytes(data)

    async def fetch(self, url: str) -> FetchOutcome:
        try:
            current = normalize_url(url)
        except ResearchError as exc:
            return FetchOutcome(
                url=url, status=FetchStatus.BLOCKED, note=f"{exc.code}: {exc.message}"
            )
        host = (urlsplit(current).hostname or "").lower()
        reason = await egress_blocked_reason(
            host, self._resolver.resolve, allowlist=self._allowlist
        )
        if reason:
            return _dead_or_blocked(reason, current, redirected=0)

        redirects = 0
        try:
            while True:
                status, location, raw = await self._request(current)
                if status in _REDIRECT_CODES:
                    redirects += 1
                    if redirects > self._max_redirects:
                        return FetchOutcome(
                            url=current,
                            status=FetchStatus.DEAD,
                            redirected=redirects - 1,
                            note="too_many_redirects",
                        )
                    reason = redirect_blocked_reason(current, location, allowlist=self._allowlist)
                    if reason:
                        return FetchOutcome(
                            url=current,
                            status=FetchStatus.BLOCKED,
                            redirected=redirects - 1,
                            note=f"redirect:{reason}:{urljoin(current, location)}",
                        )
                    target = urljoin(current, location)
                    target_host = (urlsplit(target).hostname or "").lower()
                    reason = await egress_blocked_reason(
                        target_host, self._resolver.resolve, allowlist=self._allowlist
                    )
                    if reason:
                        return _dead_or_blocked(
                            f"redirect-egress:{reason}", current, redirected=redirects - 1
                        )
                    current = normalize_url(target)
                    continue
                if status != 200:
                    return FetchOutcome(
                        url=current,
                        status=FetchStatus.DEAD,
                        redirected=redirects,
                        note=f"http_{status}",
                    )
                truncated = len(raw) > MAX_BODY_BYTES
                payload = raw[:MAX_BODY_BYTES] if truncated else raw
                body = payload.decode("utf-8", errors="replace")
                return FetchOutcome(
                    url=current,
                    status=FetchStatus.OK,
                    body=body,
                    digest=body_digest(body),
                    title=extract_title(body),
                    published_at=extract_published_at(body),
                    redirected=redirects,
                    truncated=truncated,
                    note="truncated" if truncated else "",
                )
        except (ValueError, httpx.InvalidURL, ResearchError):
            return _dead_or_blocked("invalid_destination", current, redirected=redirects)
        except (httpx.HTTPError, OSError) as exc:
            return FetchOutcome(
                url=current,
                status=FetchStatus.DEAD,
                redirected=redirects,
                note=f"connection_error:{type(exc).__name__}",
            )


class SimulatedFetchSource:
    """模拟抓取（录制夹具）：issue #7 未授权时验收模拟先行。

    诚实标记：simulated=True；真实 HTTP 路径由 HttpFetchAdapter 集成测试
    单独验证（本地夹具服务器 + 测试网络白名单）。守卫逻辑与真实适配器
    共用领域函数（重定向守卫 / 出口判定）。
    """

    simulated = True

    def __init__(self, records: dict[str, dict], *, allowlist: frozenset[str] = frozenset()):
        self._records = records
        self._allowlist = frozenset(allowlist)

    async def fetch(self, url: str) -> FetchOutcome:
        try:
            current = normalize_url(url)
        except ResearchError as exc:
            return FetchOutcome(
                url=url, status=FetchStatus.BLOCKED, note=f"{exc.code}: {exc.message}"
            )
        redirects = 0
        seen: set[str] = set()
        while True:
            if current in seen:
                return FetchOutcome(
                    url=current,
                    status=FetchStatus.DEAD,
                    redirected=redirects,
                    note="redirect_loop",
                )
            seen.add(current)
            record = self._records.get(current)
            if record is None:
                return FetchOutcome(
                    url=current,
                    status=FetchStatus.DEAD,
                    redirected=redirects,
                    note="not_recorded",
                )
            kind = record.get("status", "ok")
            if kind == "dead":
                return FetchOutcome(
                    url=current,
                    status=FetchStatus.DEAD,
                    redirected=redirects,
                    note=record.get("note", "dead_fixture"),
                )
            if kind == "blocked":
                return FetchOutcome(
                    url=current,
                    status=FetchStatus.BLOCKED,
                    redirected=redirects,
                    note=record.get("note", "blocked_fixture"),
                )
            if kind == "redirect":
                redirects += 1
                if redirects > MAX_REDIRECTS:
                    return FetchOutcome(
                        url=current,
                        status=FetchStatus.DEAD,
                        redirected=redirects - 1,
                        note="too_many_redirects",
                    )
                location = record.get("location", "")
                reason = redirect_blocked_reason(current, location, allowlist=self._allowlist)
                if reason:
                    return FetchOutcome(
                        url=current,
                        status=FetchStatus.BLOCKED,
                        redirected=redirects - 1,
                        note=f"redirect:{reason}:{urljoin(current, location)}",
                    )
                current = normalize_url(urljoin(current, location))
                continue
            body = record.get("body", "")
            return FetchOutcome(
                url=current,
                status=FetchStatus.OK,
                body=body,
                digest=body_digest(body),
                title=record.get("title") or extract_title(body),
                published_at=record.get("published_at") or extract_published_at(body),
                redirected=redirects,
            )
