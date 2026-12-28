"""W09: 构建作业与沙箱销毁记录（app schema）

- app.build_runs：build 作业（夹具或生成项目）状态、修复轮次、配额、
  诊断与测试报告；失败保留记录（§M09：两轮修复后仍失败保留失败记录）。
- app.sandbox_disposals：临时环境销毁审计（交付物「销毁记录」）：
  超时/取消/采集销毁的容器与原因，供 AT13 恢复核查与审计。
- 决策与依据见 ADR-0009。

Revision ID: 0007_w09_sandbox
"""

from __future__ import annotations

from collections import abc

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0007_w09_sandbox"
down_revision: str | None = "0006_w07_skills"
branch_labels: abc.Sequence[str] | None = None
depends_on: abc.Sequence[str] | None = None

SCHEMA = "app"


def upgrade() -> None:
    op.create_table(
        "build_runs",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column(
            "task_id",
            UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.tasks.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("project_id", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.Text(), nullable=False, server_default=""),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("image", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("repair_round", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quota", JSONB(), nullable=False),
        sa.Column("diagnostics", JSONB(), nullable=False),
        sa.Column("test_report", sa.Text(), nullable=False, server_default=""),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_build_runs_task_created", "build_runs", ["task_id", "created_at"], schema=SCHEMA
    )
    op.create_index(
        "ix_build_runs_project_state", "build_runs", ["project_id", "state"], schema=SCHEMA
    )
    op.create_table(
        "sandbox_disposals",
        sa.Column("id", UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", sa.Text(), nullable=False),
        sa.Column("container", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id"),
        schema=SCHEMA,
    )
    op.create_index("ix_sandbox_disposals_job", "sandbox_disposals", ["job_id"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_index("ix_sandbox_disposals_job", table_name="sandbox_disposals", schema=SCHEMA)
    op.drop_table("sandbox_disposals", schema=SCHEMA)
    op.drop_index("ix_build_runs_project_state", table_name="build_runs", schema=SCHEMA)
    op.drop_index("ix_build_runs_task_created", table_name="build_runs", schema=SCHEMA)
    op.drop_table("build_runs", schema=SCHEMA)
