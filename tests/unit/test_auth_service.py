"""单元测试：AuthService 用例（登录、限速、撤销、过期、管理员初始化）。"""

from __future__ import annotations

import asyncio

import pytest

from atlas.application.auth import MIN_PASSWORD_LENGTH, AuthError, AuthService
from atlas.domain.auth import SessionPolicy, token_digest
from tests.unit.fakes import (
    FakeAuditSink,
    FakeClock,
    FakeLoginAttemptRepository,
    FakeSessionRepository,
    FakeUserRepository,
)

STRONG_PASSWORD = "strong-password-1"
OTHER_PASSWORD = "another-strong-pass"


class PlainHasher:
    """测试用假哈希器：只做可逆标记，不模拟 Argon2 成本。"""

    def hash(self, password: str) -> str:
        return "hashed:" + password

    def verify(self, password: str, password_hash: str) -> bool:
        return password_hash == "hashed:" + password


def build_service(clock: FakeClock | None = None, policy: SessionPolicy | None = None):
    clock = clock or FakeClock()
    users = FakeUserRepository()
    sessions = FakeSessionRepository()
    attempts = FakeLoginAttemptRepository()
    audit = FakeAuditSink()
    service = AuthService(
        users=users,
        sessions=sessions,
        attempts=attempts,
        audit=audit,
        hasher=PlainHasher(),
        clock=clock,
        policy=policy or SessionPolicy(),
    )
    return service, users, sessions, attempts, audit


async def seed_user(service, login="admin", password=STRONG_PASSWORD) -> None:
    await service.create_admin(login=login, password=password, trace_id="t-seed")


def login_coro(service, **kwargs):
    """缩短测试中重复的调用点：默认参数与常见测试场景一致。"""
    kwargs.setdefault("login", "admin")
    kwargs.setdefault("password", STRONG_PASSWORD)
    kwargs.setdefault("device", "d")
    kwargs.setdefault("source_ip", "ip")
    kwargs.setdefault("trace_id", "t")
    return service.login(**kwargs)


def test_login_success_creates_session_and_audit():
    service, users, sessions, attempts, audit = build_service()
    asyncio.run(seed_user(service))

    result = asyncio.run(login_coro(service, device="dev-a", source_ip="10.0.0.1", trace_id="t1"))
    assert any(u.id == result.session.user_id for u in users.users.values())
    assert len(sessions.sessions) == 1
    # 数据库只存摘要，不存明文
    stored = sessions.sessions[0]
    assert stored.token_hash == token_digest(result.session_token)
    assert stored.csrf_hash == token_digest(result.csrf_token)
    stored_blob = stored.token_hash + stored.csrf_hash + stored.device
    assert result.session_token not in stored_blob
    assert result.csrf_token not in stored_blob
    assert any(e["action"] == "login.success" for e in audit.events)


def test_login_wrong_password_rejected():
    service, _, sessions, attempts, audit = build_service()
    asyncio.run(seed_user(service))

    with pytest.raises(AuthError) as exc_info:
        asyncio.run(login_coro(service, password="wrong"))
    assert exc_info.value.status == 401
    assert exc_info.value.code == "AUTH_FAILED"
    assert len(sessions.sessions) == 0
    assert attempts.attempts[-1][2] is False


def test_login_unknown_user_same_error():
    service, _, _, _, _ = build_service()
    with pytest.raises(AuthError) as exc_info:
        asyncio.run(login_coro(service, login="ghost", password="x"))
    assert exc_info.value.code == "AUTH_FAILED"
    assert exc_info.value.status == 401


def test_rate_limit_after_max_failures():
    policy = SessionPolicy(max_login_failures=5, failure_window_seconds=900)
    service, _, sessions, _, audit = build_service(policy=policy)
    asyncio.run(seed_user(service))

    for _ in range(5):
        with pytest.raises(AuthError):
            asyncio.run(login_coro(service, password="wrong"))

    # 第 6 次即使密码正确也被限速
    with pytest.raises(AuthError) as exc_info:
        asyncio.run(login_coro(service))
    assert exc_info.value.status == 429
    assert exc_info.value.code == "RATE_LIMITED"
    assert exc_info.value.retryable is True
    assert len(sessions.sessions) == 0
    assert any(e["action"] == "login.blocked" for e in audit.events)


def test_rate_limit_per_source_and_window():
    clock = FakeClock()
    policy = SessionPolicy(max_login_failures=3, failure_window_seconds=60)
    service, _, _, _, _ = build_service(clock=clock, policy=policy)
    asyncio.run(seed_user(service))

    for _ in range(3):
        with pytest.raises(AuthError):
            asyncio.run(login_coro(service, password="wrong", source_ip="ip-a"))
    # 不同来源不受影响
    result = asyncio.run(login_coro(service, source_ip="ip-b"))
    assert result.session_token
    # 窗口过期后限速解除
    clock.advance(seconds=61)
    result2 = asyncio.run(login_coro(service, source_ip="ip-a"))
    assert result2.session_token


def test_authenticate_rejects_expired_and_revoked():
    clock = FakeClock()
    service, _, sessions, _, _ = build_service(clock=clock)
    asyncio.run(seed_user(service))
    result = asyncio.run(login_coro(service))

    # 闲置过期
    clock.advance(hours=25)
    with pytest.raises(AuthError) as exc_info:
        asyncio.run(service.authenticate(result.session_token))
    assert exc_info.value.status == 401

    # 重置后：绝对过期
    clock2 = FakeClock()
    service2, _, _, _, _ = build_service(clock=clock2)
    asyncio.run(seed_user(service2))
    result2 = asyncio.run(login_coro(service2))
    clock2.advance(days=8)
    with pytest.raises(AuthError):
        asyncio.run(service2.authenticate(result2.session_token))

    # 已撤销
    service3, _, _, _, _ = build_service()
    asyncio.run(seed_user(service3))
    result3 = asyncio.run(login_coro(service3))
    asyncio.run(
        service3.revoke(
            user_id=result3.session.user_id, session_id=result3.session.id, trace_id="t"
        )
    )
    with pytest.raises(AuthError):
        asyncio.run(service3.authenticate(result3.session_token))


def test_revoke_requires_owner():
    service, users, sessions, _, audit = build_service()
    asyncio.run(seed_user(service, login="admin"))
    # 第二个用户
    asyncio.run(service.create_admin(login="other", password=OTHER_PASSWORD, trace_id="t"))
    result = asyncio.run(login_coro(service))
    other_result = asyncio.run(
        login_coro(service, login="other", password=OTHER_PASSWORD, device="d2")
    )

    # 非本人会话：404，不泄露存在性
    with pytest.raises(AuthError) as exc_info:
        asyncio.run(
            service.revoke(
                user_id=other_result.session.user_id,
                session_id=result.session.id,
                trace_id="t",
            )
        )
    assert exc_info.value.status == 404

    # 本人会话：撤销成功且幂等
    asyncio.run(
        service.revoke(user_id=result.session.user_id, session_id=result.session.id, trace_id="t")
    )
    asyncio.run(
        service.revoke(user_id=result.session.user_id, session_id=result.session.id, trace_id="t")
    )
    stored = [s for s in sessions.sessions if s.id == result.session.id][0]
    assert stored.revoked_at is not None
    revoke_events = [e for e in audit.events if e["action"] == "session.revoke"]
    assert len(revoke_events) == 1  # 幂等：重复撤销不再记录


def test_create_admin_rules():
    service, users, _, _, _ = build_service()
    # 弱密码拒绝
    with pytest.raises(AuthError) as exc_info:
        asyncio.run(service.create_admin(login="admin", password="short", trace_id="t"))
    assert exc_info.value.code == "WEAK_PASSWORD"
    assert MIN_PASSWORD_LENGTH == 12

    asyncio.run(service.create_admin(login="admin", password=STRONG_PASSWORD, trace_id="t"))
    # 重复登录名拒绝
    with pytest.raises(AuthError) as exc_info:
        asyncio.run(service.create_admin(login="ADMIN", password=OTHER_PASSWORD, trace_id="t"))
    assert exc_info.value.status == 409
    assert "admin" in users.users


def test_touch_if_stale_updates_last_seen():
    clock = FakeClock()
    service, _, sessions, _, _ = build_service(clock=clock)
    asyncio.run(seed_user(service))
    asyncio.run(login_coro(service))
    stored = sessions.sessions[0]
    original_seen = stored.last_seen_at

    clock.advance(seconds=30)  # 小于 touch_interval（60s）：不更新
    asyncio.run(service.touch_if_stale(stored))
    assert stored.last_seen_at == original_seen

    clock.advance(seconds=60)  # 超过阈值：更新
    asyncio.run(service.touch_if_stale(stored))
    assert stored.last_seen_at > original_seen
