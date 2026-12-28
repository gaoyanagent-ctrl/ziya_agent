"""身份与设备用例（M01 / W01）。

登录、会话认证、撤销、设备列表与管理员初始化。
错误统一为 AuthError，由 API 层映射为契约错误体。
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from atlas.domain.auth import (
    SessionPolicy,
    absolute_expiry,
    generate_token,
    is_rate_limited,
    normalize_login,
    session_is_valid,
    token_digest,
)
from atlas.ports.auth import (
    AuditSink,
    Clock,
    LoginAttemptRepository,
    PasswordHasher,
    SessionRecord,
    SessionRepository,
    UserRecord,
    UserRepository,
)

MIN_PASSWORD_LENGTH = 12


class AuthError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int = 400,
        retryable: bool = False,
        details: dict | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable
        self.details = details or {}


@dataclass(frozen=True)
class LoginResult:
    session: SessionRecord
    session_token: str  # 明文仅此一次返回；数据库只存摘要
    csrf_token: str


class AuthService:
    def __init__(
        self,
        *,
        users: UserRepository,
        sessions: SessionRepository,
        attempts: LoginAttemptRepository,
        audit: AuditSink,
        hasher: PasswordHasher,
        clock: Clock,
        policy: SessionPolicy,
    ):
        self._users = users
        self._sessions = sessions
        self._attempts = attempts
        self._audit = audit
        self._hasher = hasher
        self._clock = clock
        self._policy = policy
        self._dummy_hash: str | None = None

    # -- 登录 --

    async def login(
        self, *, login: str, password: str, device: str, source_ip: str, trace_id: str
    ) -> LoginResult:
        now = self._clock.now()
        login_key = normalize_login(login)

        failures = await self._attempts.consecutive_failures(
            login_key=login_key,
            source_ip=source_ip,
            now=now,
            window_seconds=self._policy.failure_window_seconds,
        )
        if is_rate_limited(failures, self._policy):
            await self._audit.record(
                actor_id=None,
                action="login.blocked",
                target=login_key,
                outcome="rate_limited",
                trace_id=trace_id,
                now=now,
            )
            raise AuthError(
                "RATE_LIMITED",
                "连续失败次数过多，请稍后再试",
                status=429,
                retryable=True,
                details={"retry_after_seconds": self._policy.failure_window_seconds},
            )

        user = await self._users.get_by_login(login_key)
        if user is None:
            # 时序均衡：未知用户也执行一次等成本校验，避免用户枚举
            self._hasher.verify(password, self._dummy())
            await self._attempts.record(
                login_key=login_key, source_ip=source_ip, success=False, now=now
            )
            await self._audit.record(
                actor_id=None,
                action="login.failed",
                target=login_key,
                outcome="unknown_user",
                trace_id=trace_id,
                now=now,
            )
            raise AuthError("AUTH_FAILED", "登录名或密码不正确", status=401)

        if not self._hasher.verify(password, user.password_hash):
            await self._attempts.record(
                login_key=login_key, source_ip=source_ip, success=False, now=now
            )
            await self._audit.record(
                actor_id=user.id,
                action="login.failed",
                target=login_key,
                outcome="bad_password",
                trace_id=trace_id,
                now=now,
            )
            raise AuthError("AUTH_FAILED", "登录名或密码不正确", status=401)

        session_token = generate_token()
        csrf_token = generate_token()
        session = await self._sessions.create(
            user_id=user.id,
            device=device[:128],
            token_hash=token_digest(session_token),
            csrf_hash=token_digest(csrf_token),
            created_at=now,
            expires_at=absolute_expiry(now, self._policy),
        )
        await self._attempts.record(login_key=login_key, source_ip=source_ip, success=True, now=now)
        await self._audit.record(
            actor_id=user.id,
            action="login.success",
            target=session.id,
            outcome="ok",
            trace_id=trace_id,
            now=now,
        )
        return LoginResult(session=session, session_token=session_token, csrf_token=csrf_token)

    # -- 会话认证 --

    async def get_user(self, user_id: str) -> UserRecord | None:
        return await self._users.get_by_id(user_id)

    async def verify_password(self, *, user_id: str, password: str) -> bool:
        """重新认证（M05 L4 单次审批与重新认证，W05 消费）。

        校验用户当前口令；不走登录失败计数（非登录路径），不记录口令明文。
        """
        user = await self._users.get_by_id(user_id)
        if user is None or not password:
            return False
        return self._hasher.verify(password, user.password_hash)

    async def authenticate(self, token: str, *, trace_id: str = "") -> SessionRecord:
        record = await self._sessions.get_by_token_digest(token_digest(token))
        if record is None:
            raise AuthError("SESSION_INVALID", "会话无效或已过期", status=401)
        now = self._clock.now()
        if not session_is_valid(
            revoked_at=record.revoked_at,
            last_seen_at=record.last_seen_at,
            expires_at=record.expires_at,
            now=now,
            policy=self._policy,
        ):
            await self._audit.record(
                actor_id=record.user_id,
                action="session.rejected",
                target=record.id,
                outcome="expired_or_revoked",
                trace_id=trace_id,
                now=now,
            )
            raise AuthError("SESSION_INVALID", "会话无效或已过期", status=401)
        return record

    async def touch_if_stale(self, record: SessionRecord) -> None:
        now = self._clock.now()
        if (now - record.last_seen_at).total_seconds() >= self._policy.touch_interval_seconds:
            await self._sessions.touch(record.id, now)

    # -- 设备列表与撤销 --

    async def list_sessions(self, user_id: str) -> list[SessionRecord]:
        return await self._sessions.list_for_user(user_id)

    async def revoke(self, *, user_id: str, session_id: str, trace_id: str) -> None:
        record = await self._sessions.get_by_id(session_id)
        # 归属校验：不是自己的会话一律 404，不泄露存在性
        if record is None or record.user_id != user_id:
            raise AuthError("SESSION_NOT_FOUND", "会话不存在", status=404)
        if record.revoked_at is not None:
            return  # 幂等：重复撤销返回已保存结果
        now = self._clock.now()
        await self._sessions.revoke(session_id, now)
        await self._audit.record(
            actor_id=user_id,
            action="session.revoke",
            target=session_id,
            outcome="ok",
            trace_id=trace_id,
            now=now,
        )

    # -- 管理员初始化（仅本机 CLI 调用，无公开注册）--

    async def create_admin(self, *, login: str, password: str, trace_id: str) -> UserRecord:
        now = self._clock.now()
        login_key = normalize_login(login)
        if len(password) < MIN_PASSWORD_LENGTH:
            raise AuthError(
                "WEAK_PASSWORD",
                f"密码至少 {MIN_PASSWORD_LENGTH} 位",
                status=400,
            )
        existing = await self._users.get_by_login(login_key)
        if existing is not None:
            raise AuthError("USER_EXISTS", "登录名已存在", status=409)
        user = await self._users.create(
            login=login_key, password_hash=self._hasher.hash(password), is_admin=True, now=now
        )
        await self._audit.record(
            actor_id=user.id,
            action="admin.create",
            target=login_key,
            outcome="ok",
            trace_id=trace_id,
            now=now,
        )
        return user

    def _dummy(self) -> str:
        if self._dummy_hash is None:
            self._dummy_hash = self._hasher.hash("dummy-" + secrets.token_urlsafe(16))
        return self._dummy_hash
