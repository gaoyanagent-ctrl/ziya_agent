"""身份与设备端口（M01）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class UserRecord:
    id: str
    login: str
    password_hash: str
    is_admin: bool
    created_at: datetime


@dataclass
class SessionRecord:
    id: str
    user_id: str
    device: str
    token_hash: str
    csrf_hash: str
    created_at: datetime
    last_seen_at: datetime
    last_auth_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


class Clock(Protocol):
    def now(self) -> datetime: ...


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str: ...

    def verify(self, password: str, password_hash: str) -> bool: ...


class UserRepository(Protocol):
    async def get_by_login(self, login: str) -> UserRecord | None: ...

    async def get_by_id(self, user_id: str) -> UserRecord | None: ...

    async def create(
        self, *, login: str, password_hash: str, is_admin: bool, now: datetime
    ) -> UserRecord: ...


class SessionRepository(Protocol):
    async def create(
        self,
        *,
        user_id: str,
        device: str,
        token_hash: str,
        csrf_hash: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> SessionRecord: ...

    async def get_by_token_digest(self, digest: str) -> SessionRecord | None: ...

    async def get_by_id(self, session_id: str) -> SessionRecord | None: ...

    async def list_for_user(self, user_id: str) -> list[SessionRecord]: ...

    async def revoke(self, session_id: str, now: datetime) -> bool: ...

    async def touch(self, session_id: str, now: datetime) -> None: ...


class LoginAttemptRepository(Protocol):
    async def record(
        self, *, login_key: str, source_ip: str, success: bool, now: datetime
    ) -> None: ...

    async def consecutive_failures(
        self, *, login_key: str, source_ip: str, now: datetime, window_seconds: int
    ) -> int: ...


class AuditSink(Protocol):
    async def record(
        self,
        *,
        actor_id: str | None,
        action: str,
        target: str,
        outcome: str,
        trace_id: str,
        now: datetime,
        payload: dict | None = None,
    ) -> None: ...
