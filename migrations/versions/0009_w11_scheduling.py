"""W11: 调度与通知（app schema）

- app.schedules：调度计划（cron 五字段、IANA 时区、next_at UTC、工作流模板、
  启停与错过策略；Atlas-02 §5）。
- app.triggers：触发记录（source_id + fire_key 唯一——每个触发键只有一个任务；
  同一事务插入触发记录、任务并更新 next_at）。
- app.notifications：站内消息（任务完成/待批/失败/核查；event_id 去重；
  通知失败独立重试，禁止重跑业务）。
- app.outbox：外部推送 Outbox（event_id + channel 唯一；只含通用提醒与
  需鉴权链接）。
- 决策与依据见 ADR-0011。

Revision ID: 0009_w11_scheduling
"""

from __future__ import annotations

from collections import abc

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0009_w11_scheduling"
down_revision: str | None = "0008_w06_knowledge"
branch_labels: abc.Sequence[str] | None = None
depends_on: abc.Sequence[str] | None = None

SCHEMA = "app"


def _ts_columns() -> list:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "schedules",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_id",
            UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("cron_expr", sa.Text(), nullable=False),
        sa.Column("timezone", sa.Text(), nullable=False),
        sa.Column("next_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("workflow_template", JSONB(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("catchup_policy", sa.Text(), nullable=False, server_default="catchup_latest"),
        *_ts_columns(),
        schema=SCHEMA,
    )
    op.create_index("ix_schedules_enabled_next", "schedules", ["enabled", "next_at"], schema=SCHEMA)
    op.create_table(
        "triggers",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("fire_key", sa.Text(), nullable=False),
        sa.Column("task_id", UUID(as_uuid=True), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("fired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("source_id", "fire_key", name="uq_triggers_source_fire"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_triggers_source_created", "triggers", ["source_id", "fired_at"], schema=SCHEMA
    )
    op.create_table(
        "notifications",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_id",
            UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False, server_default="inapp"),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("event_id", name="uq_notifications_event"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_notifications_owner_status", "notifications", ["owner_id", "status"], schema=SCHEMA
    )
    op.create_table(
        "outbox",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("event_id", "channel", name="uq_outbox_event_channel"),
        schema=SCHEMA,
    )
    op.create_index("ix_outbox_status_next", "outbox", ["status", "next_at"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_index("ix_outbox_status_next", table_name="outbox", schema=SCHEMA)
    op.drop_table("outbox", schema=SCHEMA)
    op.drop_index("ix_notifications_owner_status", table_name="notifications", schema=SCHEMA)
    op.drop_table("notifications", schema=SCHEMA)
    op.drop_index("ix_triggers_source_created", table_name="triggers", schema=SCHEMA)
    op.drop_table("triggers", schema=SCHEMA)
    op.drop_index("ix_schedules_enabled_next", table_name="schedules", schema=SCHEMA)
    op.drop_table("schedules", schema=SCHEMA)
