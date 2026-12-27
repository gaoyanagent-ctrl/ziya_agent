"""仓储实现：atlas.ports.auth 端口的 SQLAlchemy 实现。

会话只存令牌摘要；审计只存动作摘要，不存口令、Cookie 或令牌明文。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.adapters.models import AuditRow, AuthAttemptRow, SessionRow, UserRow
from atlas.ports.auth import SessionRecord, UserRecord


class SqlUserRepository:
    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: UserRow) -> UserRecord:
        return UserRecord(
            id=str(row.id),
            login=row.login,
            password_hash=row.password_hash,
            is_admin=row.is_admin,
            created_at=row.created_at,
        )

    async def get_by_login(self, login: str) -> UserRecord | None:
        row = self._db.scalar(select(UserRow).where(UserRow.login == login))
        return self._to_record(row) if row is not None else None

    async def get_by_id(self, user_id: str) -> UserRecord | None:
        row = self._db.get(UserRow, uuid.UUID(user_id))
        return self._to_record(row) if row is not None else None

    async def create(
        self, *, login: str, password_hash: str, is_admin: bool, now: datetime
    ) -> UserRecord:
        row = UserRow(login=login, password_hash=password_hash, is_admin=is_admin)
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._to_record(row)


class SqlSessionRepository:
    def __init__(self, db: Session):
        self._db = db

    def _to_record(self, row: SessionRow) -> SessionRecord:
        return SessionRecord(
            id=str(row.id),
            user_id=str(row.user_id),
            device=row.device,
            token_hash=row.token_hash,
            csrf_hash=row.csrf_hash,
            created_at=row.created_at,
            last_seen_at=row.last_seen_at,
            last_auth_at=row.last_auth_at,
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
        )

    async def create(
        self,
        *,
        user_id: str,
        device: str,
        token_hash: str,
        csrf_hash: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> SessionRecord:
        row = SessionRow(
            user_id=uuid.UUID(user_id),
            device=device,
            token_hash=token_hash,
            csrf_hash=csrf_hash,
            created_at=created_at,
            last_seen_at=created_at,
            last_auth_at=created_at,
            expires_at=expires_at,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._to_record(row)

    async def get_by_token_digest(self, digest: str) -> SessionRecord | None:
        row = self._db.scalar(select(SessionRow).where(SessionRow.token_hash == digest))
        return self._to_record(row) if row is not None else None

    async def get_by_id(self, session_id: str) -> SessionRecord | None:
        row = self._db.get(SessionRow, uuid.UUID(session_id))
        return self._to_record(row) if row is not None else None

    async def list_for_user(self, user_id: str) -> list[SessionRecord]:
        rows = self._db.scalars(
            select(SessionRow)
            .where(SessionRow.user_id == uuid.UUID(user_id))
            .order_by(SessionRow.created_at.desc())
        ).all()
        return [self._to_record(row) for row in rows]

    async def revoke(self, session_id: str, now: datetime) -> bool:
        row = self._db.get(SessionRow, uuid.UUID(session_id))
        if row is None or row.revoked_at is not None:
            return False
        row.revoked_at = now
        self._db.commit()
        return True

    async def touch(self, session_id: str, now: datetime) -> None:
        row = self._db.get(SessionRow, uuid.UUID(session_id))
        if row is not None:
            row.last_seen_at = now
            self._db.commit()


class SqlLoginAttemptRepository:
    def __init__(self, db: Session):
        self._db = db

    async def record(self, *, login_key: str, source_ip: str, success: bool, now: datetime) -> None:
        self._db.add(
            AuthAttemptRow(
                login_key=login_key, source_ip=source_ip, success=success, created_at=now
            )
        )
        self._db.commit()

    async def consecutive_failures(
        self, *, login_key: str, source_ip: str, now: datetime, window_seconds: int
    ) -> int:
        """连续失败计数：最近一次成功之后的失败数（窗口内）。"""
        window_start = now - timedelta(seconds=window_seconds)
        rows = self._db.scalars(
            select(AuthAttemptRow)
            .where(
                AuthAttemptRow.login_key == login_key,
                AuthAttemptRow.source_ip == source_ip,
                AuthAttemptRow.created_at >= window_start,
            )
            .order_by(AuthAttemptRow.created_at.desc())
        ).all()
        count = 0
        for row in rows:  # 时间倒序：遇到第一次成功即停止
            if row.success:
                break
            count += 1
        return count


class SqlAuditSink:
    def __init__(self, db: Session):
        self._db = db

    async def record(
        self,
        *,
        actor_id: str | None,
        action: str,
        target: str,
        outcome: str,
        trace_id: str,
        now: datetime,
    ) -> None:
        self._db.add(
            AuditRow(
                actor_id=uuid.UUID(actor_id) if actor_id else None,
                action=action,
                target=target,
                outcome=outcome,
                trace_id=trace_id,
                created_at=now,
            )
        )
        self._db.commit()
