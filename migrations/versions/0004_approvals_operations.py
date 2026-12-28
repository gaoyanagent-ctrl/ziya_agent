"""W05: 审批与操作账本（app schema）

- approvals：动作摘要绑定 + 状态机；部分唯一索引 (task_id, op_key) WHERE status IN
  (PENDING, APPROVED) 保证同一意图至多一条活跃审批（数据库层支撑最多一次执行）
- operations：op_key 全局唯一，保证同一意图至多一次 PREPARED；
  external_receipt 仅保存可信回执摘要与受控证据引用（Atlas-02 §M05）
- 决策与依据见 ADR-0005

Revision ID: 0004_approvals_operations
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_approvals_operations"
down_revision: str | None = "0003_artifacts"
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
        "approvals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "task_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("op_key", sa.Text(), nullable=False),
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column("risk", sa.Text(), nullable=False),
        sa.Column("data_level", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="PENDING"),
        sa.Column(
            "summary",
            postgresql.JSONB(),
            nullable=False,
            # JSONB 空对象默认值：SQL 字面量 '{}'::jsonb（text() 原样传递花括号）
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        _ts_column("created_at"),
        _ts_column("updated_at"),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "decided_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        schema=SCHEMA,
    )
    # 部分唯一索引：同一 (task_id, op_key) 至多一条活跃审批。
    # 状态值集合为领域常量（atlas.domain.policy.ApprovalState），变更须同步本迁移。
    op.create_index(
        "uq_approvals_active",
        "approvals",
        ["task_id", "op_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING', 'APPROVED')"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_approvals_task_created",
        "approvals",
        ["task_id", "created_at"],
        schema=SCHEMA,
    )

    op.create_table(
        "operations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "task_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("op_key", sa.Text(), nullable=False),
        sa.Column(
            "approval_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.approvals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("tool_version", sa.Text(), nullable=False),
        sa.Column("logical_step", sa.Text(), nullable=False),
        sa.Column("intent_version", sa.Text(), nullable=False, server_default="1"),
        sa.Column("state", sa.Text(), nullable=False, server_default="PREPARED"),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("request_digest", sa.Text(), nullable=False),
        sa.Column("external_receipt", postgresql.JSONB(), nullable=True),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        _ts_column("created_at"),
        _ts_column("updated_at"),
        schema=SCHEMA,
    )
    # op_key 全局唯一：同一意图（任务+逻辑步骤+工具+意图版本）至多一条账本记录；
    # 并发 PREPARED 插入由唯一约束裁决（败者回滚后按已有状态分派）。
    op.create_index("uq_operations_op_key", "operations", ["op_key"], unique=True, schema=SCHEMA)
    op.create_index(
        "ix_operations_task_created",
        "operations",
        ["task_id", "created_at"],
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("operations", schema=SCHEMA)
    op.drop_index("uq_approvals_active", table_name="approvals", schema=SCHEMA)
    op.drop_table("approvals", schema=SCHEMA)
