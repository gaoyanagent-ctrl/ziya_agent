"""测试用内存 fake：实现 atlas.ports.auth 端口，供单元测试使用。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from atlas.ports.auth import SessionRecord, UserRecord


class FakeClock:
    def __init__(self, start: datetime | None = None):
        self._now = start or datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, **kwargs: float) -> None:
        self._now += timedelta(**kwargs)


class FakeUserRepository:
    def __init__(self) -> None:
        self.users: dict[str, UserRecord] = {}

    async def get_by_login(self, login: str) -> UserRecord | None:
        return self.users.get(login)

    async def get_by_id(self, user_id: str) -> UserRecord | None:
        return next((u for u in self.users.values() if u.id == user_id), None)

    async def create(
        self, *, login: str, password_hash: str, is_admin: bool, now: datetime
    ) -> UserRecord:
        user = UserRecord(
            id=str(uuid.uuid4()),
            login=login,
            password_hash=password_hash,
            is_admin=is_admin,
            created_at=now,
        )
        self.users[login] = user
        return user


@dataclass
class FakeSessionRepository:
    sessions: list[SessionRecord] = field(default_factory=list)

    async def create(
        self, *, user_id, device, token_hash, csrf_hash, created_at, expires_at
    ) -> SessionRecord:
        record = SessionRecord(
            id=str(uuid.uuid4()),
            user_id=user_id,
            device=device,
            token_hash=token_hash,
            csrf_hash=csrf_hash,
            created_at=created_at,
            last_seen_at=created_at,
            last_auth_at=created_at,
            expires_at=expires_at,
            revoked_at=None,
        )
        self.sessions.append(record)
        return record

    async def get_by_token_digest(self, digest: str) -> SessionRecord | None:
        return next((s for s in self.sessions if s.token_hash == digest), None)

    async def get_by_id(self, session_id: str) -> SessionRecord | None:
        return next((s for s in self.sessions if s.id == session_id), None)

    async def list_for_user(self, user_id: str) -> list[SessionRecord]:
        return [s for s in self.sessions if s.user_id == user_id]

    async def revoke(self, session_id: str, now: datetime) -> bool:
        record = await self.get_by_id(session_id)
        if record is None or record.revoked_at is not None:
            return False
        record.revoked_at = now
        return True

    async def touch(self, session_id: str, now: datetime) -> None:
        record = await self.get_by_id(session_id)
        if record is not None:
            record.last_seen_at = now


class FakeLoginAttemptRepository:
    def __init__(self) -> None:
        self.attempts: list[tuple[str, str, bool, datetime]] = []

    async def record(self, *, login_key: str, source_ip: str, success: bool, now: datetime) -> None:
        self.attempts.append((login_key, source_ip, success, now))

    async def consecutive_failures(
        self, *, login_key: str, source_ip: str, now: datetime, window_seconds: int
    ) -> int:
        window_start = now - timedelta(seconds=window_seconds)
        recent = [
            a
            for a in self.attempts
            if a[0] == login_key and a[1] == source_ip and a[3] >= window_start
        ]
        recent.sort(key=lambda a: a[3], reverse=True)
        count = 0
        for attempt in recent:
            if attempt[2]:
                break
            count += 1
        return count


class FakeAuditSink:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def record(self, *, actor_id, action, target, outcome, trace_id, now: datetime) -> None:
        self.events.append(
            {
                "actor_id": actor_id,
                "action": action,
                "target": target,
                "outcome": outcome,
                "trace_id": trace_id,
                "now": now,
            }
        )
