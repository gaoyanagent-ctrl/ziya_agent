"""W02: 任务与事件基础表（app schema）

- projects / tasks / runs / task_events / idempotency_keys
- 索引按 Atlas-02 §5；owner 归属索引为强制安全边界补充（ADR-0002）
- 「活动运行部分唯一」依赖租约语义，随 W03 落地（本迁移仅普通索引）

Revision ID: 0002_tasks
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_tasks"
down_revision: str | None = "0001_initial_auth"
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
    op.create_table(
        "projects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("privacy", sa.Text(), nullable=False, server_default="private"),
        _ts_column("created_at"),
        _ts_column("updated_at"),
        schema=SCHEMA,
    )
    op.create_index("ix_projects_owner_id", "projects", ["owner_id"], schema=SCHEMA)

    op.create_table(
        "tasks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        # goal_ref 存目标文本；大文件引用语义 W07/W10 再引入（ADR-0002）
        sa.Column("goal_ref", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="QUEUED"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("privacy", sa.Text(), nullable=False, server_default="private"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        _ts_column("available_at"),
        sa.Column(
            "parent_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.tasks.id", ondelete="SET NULL"),
            nullable=True,
        ),
        _ts_column("created_at"),
        _ts_column("updated_at"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_tasks_queue", "tasks", ["status", "available_at", "priority"], schema=SCHEMA
    )
    op.create_index(
        "ix_tasks_project_created", "tasks", ["project_id", "created_at"], schema=SCHEMA
    )
    op.create_index("ix_tasks_owner_created", "tasks", ["owner_id", "created_at"], schema=SCHEMA)

    op.create_table(
        "runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "task_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("graph_version", sa.Text(), nullable=False, server_default="w02-mock"),
        sa.Column("epoch", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("lease_owner", sa.Text(), nullable=False, server_default=""),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checkpoint_ref", sa.Text(), nullable=False, server_default=""),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("remaining_steps", sa.Integer(), nullable=True),
        _ts_column("created_at"),
        _ts_column("updated_at"),
        schema=SCHEMA,
    )
    op.create_index("ix_runs_task_id", "runs", ["task_id"], schema=SCHEMA)
    op.create_index("ix_runs_lease_until", "runs", ["lease_until"], schema=SCHEMA)

    op.create_table(
        "task_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "task_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("trace_id", sa.Text(), nullable=False, server_default=""),
        _ts_column("created_at"),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_task_events_task_seq",
        "task_events",
        ["task_id", "seq"],
        unique=True,
        schema=SCHEMA,
    )

    op.create_table(
        "idempotency_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("route", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column(
            "response", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        _ts_column("created_at"),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_idempotency_owner_route_key",
        "idempotency_keys",
        ["owner_id", "route", "key"],
        unique=True,
        schema=SCHEMA,
    )
    op.create_index("ix_idempotency_expires_at", "idempotency_keys", ["expires_at"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_table("idempotency_keys", schema=SCHEMA)
    op.drop_table("task_events", schema=SCHEMA)
    op.drop_table("runs", schema=SCHEMA)
    op.drop_table("tasks", schema=SCHEMA)
    op.drop_table("projects", schema=SCHEMA)
