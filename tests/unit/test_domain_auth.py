"""单元测试：身份领域规则（AT01 相关策略分支）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from atlas.domain.auth import (
    SessionPolicy,
    absolute_expiry,
    cookie_secure,
    generate_token,
    is_idle_expired,
    is_rate_limited,
    needs_reauth,
    normalize_login,
    session_is_valid,
    token_digest,
    utcnow,
)

NOW = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
POLICY = SessionPolicy()


def test_normalize_login() -> None:
    assert normalize_login("  Admin ") == "admin"


def test_token_digest_is_deterministic_hex() -> None:
    digest = token_digest("abc")
    assert digest == token_digest("abc")
    assert len(digest) == 64
    assert token_digest("abc") != token_digest("abd")


def test_generate_token_unique() -> None:
    tokens = {generate_token() for _ in range(50)}
    assert len(tokens) == 50


def test_absolute_expiry() -> None:
    expiry = absolute_expiry(NOW, POLICY)
    assert expiry == NOW + timedelta(seconds=POLICY.absolute_seconds)


def test_idle_expired_boundary() -> None:
    # 恰好等于闲置窗口：未过期（严格大于才过期）
    last_seen = NOW - timedelta(seconds=POLICY.idle_seconds)
    assert not is_idle_expired(last_seen, NOW, POLICY)
    last_seen = NOW - timedelta(seconds=POLICY.idle_seconds + 1)
    assert is_idle_expired(last_seen, NOW, POLICY)


def test_session_valid_matrix() -> None:
    base = dict(
        revoked_at=None,
        last_seen_at=NOW,
        expires_at=NOW + timedelta(days=1),
        now=NOW,
        policy=POLICY,
    )
    assert session_is_valid(**base)
    # 已撤销
    assert not session_is_valid(**{**base, "revoked_at": NOW})
    # 绝对过期
    assert not session_is_valid(**{**base, "expires_at": NOW})
    # 闲置过期
    assert not session_is_valid(**{**base, "last_seen_at": NOW - timedelta(days=2)})


def test_rate_limit_threshold() -> None:
    assert not is_rate_limited(POLICY.max_login_failures - 1, POLICY)
    assert is_rate_limited(POLICY.max_login_failures, POLICY)
    assert is_rate_limited(POLICY.max_login_failures + 3, POLICY)


def test_needs_reauth_window() -> None:
    recent = NOW - timedelta(seconds=POLICY.reauth_window_seconds - 1)
    stale = NOW - timedelta(seconds=POLICY.reauth_window_seconds + 1)
    assert not needs_reauth(recent, NOW, POLICY)
    assert needs_reauth(stale, NOW, POLICY)


def test_cookie_secure_only_https() -> None:
    assert cookie_secure("https://atlas.example")
    assert not cookie_secure("http://localhost:8080")


def test_utcnow_is_tz_aware() -> None:
    assert utcnow().tzinfo is not None
