"""身份与会话领域规则（M01）。

纯标准库实现：策略计算、令牌摘要、限速判定。时间一律为带时区的 UTC。
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

SESSION_COOKIE = "atlas_session"
CSRF_COOKIE = "atlas_csrf"
CSRF_HEADER = "x-csrf-token"
TRACE_HEADER = "x-trace-id"


@dataclass(frozen=True)
class SessionPolicy:
    """M01 会话与限速参数（Atlas-02 §4 默认值）。"""

    idle_seconds: int = 24 * 3600
    absolute_seconds: int = 7 * 24 * 3600
    reauth_window_seconds: int = 10 * 60
    max_login_failures: int = 5
    failure_window_seconds: int = 15 * 60
    touch_interval_seconds: int = 60


def utcnow() -> datetime:
    return datetime.now(UTC)


def normalize_login(login: str) -> str:
    return login.strip().lower()


def generate_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def token_digest(token: str) -> str:
    """SHA-256 摘要：服务端只存摘要，明文只经 Cookie/响应一次性下发。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def absolute_expiry(created_at: datetime, policy: SessionPolicy) -> datetime:
    return created_at + timedelta(seconds=policy.absolute_seconds)


def is_idle_expired(last_seen_at: datetime, now: datetime, policy: SessionPolicy) -> bool:
    return now - last_seen_at > timedelta(seconds=policy.idle_seconds)


def is_absolutely_expired(expires_at: datetime, now: datetime) -> bool:
    return now >= expires_at


def session_is_valid(
    *,
    revoked_at: datetime | None,
    last_seen_at: datetime,
    expires_at: datetime,
    now: datetime,
    policy: SessionPolicy,
) -> bool:
    if revoked_at is not None:
        return False
    if is_absolutely_expired(expires_at, now):
        return False
    return not is_idle_expired(last_seen_at, now, policy)


def is_rate_limited(failure_count: int, policy: SessionPolicy) -> bool:
    return failure_count >= policy.max_login_failures


def needs_reauth(last_auth_at: datetime, now: datetime, policy: SessionPolicy) -> bool:
    """敏感动作要求最近 10 分钟内重新认证（W05 审批等敏感端点消费）。"""
    return now - last_auth_at > timedelta(seconds=policy.reauth_window_seconds)


def cookie_secure(public_origin: str) -> bool:
    return public_origin.startswith("https://")
