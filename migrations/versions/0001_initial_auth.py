"""W01: 身份与设备基础表（app schema）

- users / sessions / auth_attempts / audit
- 业务表位于 app schema；检查点 schema 由 W03 单独管理
- 时间为 timestamptz，主键 UUID

Revision ID: 0001_initial_auth
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_auth"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "app"


def _ts_column(name: str) -> sa.Column:
    """带时区、默认当前时间的时间列。"""
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
    )


def upgrade() -> None:
    op.execute(sa.schema.CreateSchema(SCHEMA, if_not_exists=True))

    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("login", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()),
        _ts_column("created_at"),
        _ts_column("updated_at"),
        schema=SCHEMA,
    )
    op.create_index("uq_users_login", "users", ["login"], unique=True, schema=SCHEMA)

    op.create_table(
        "sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("device", sa.Text(), nullable=False, server_default=""),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("csrf_hash", sa.Text(), nullable=False),
        _ts_column("created_at"),
        _ts_column("last_seen_at"),
        _ts_column("last_auth_at"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["app.users.id"], ondelete="CASCADE"),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_sessions_token_hash", "sessions", ["token_hash"], unique=True, schema=SCHEMA
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"], schema=SCHEMA)
    op.create_index("ix_sessions_expires_at", "sessions", ["expires_at"], schema=SCHEMA)

    op.create_table(
        "auth_attempts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("login_key", sa.Text(), nullable=False),
        sa.Column("source_ip", sa.Text(), nullable=False),
        sa.Column("success", sa.Boolean(), nullable=False),
        _ts_column("created_at"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_auth_attempts_lookup",
        "auth_attempts",
        ["login_key", "source_ip", "created_at"],
        schema=SCHEMA,
    )

    op.create_table(
        "audit",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target", sa.Text(), nullable=False, server_default=""),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("trace_id", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        _ts_column("created_at"),
        schema=SCHEMA,
    )
    op.create_index("ix_audit_created_at", "audit", ["created_at"], schema=SCHEMA)
    op.create_index("ix_audit_action", "audit", ["action", "created_at"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_table("audit", schema=SCHEMA)
    op.drop_table("auth_attempts", schema=SCHEMA)
    op.drop_table("sessions", schema=SCHEMA)
    op.drop_table("users", schema=SCHEMA)
    op.execute(sa.schema.DropSchema(SCHEMA, if_exists=True))
