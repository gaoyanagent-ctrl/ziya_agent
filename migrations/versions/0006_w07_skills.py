"""W07: 技能版本库与任务版本固定（app schema）

- app.skills：技能版本表，slug + version 唯一；记录内容摘要（content_digest）、
  Git 提交、审核状态（reviewed）与启用状态（enabled）。新任务仅加载
  已审核且启用的当前版本；运行中任务按固定版本解析，禁止静默升级。
- app.skill_pins：任务版本固定登记（task_id 主键）；任务启动时固定当前
  已审核版本，运行中的任务一律使用固定摘要。
  task_id 不设外键：固定登记可能早于任务行持久化（预演/校验路径），
  且任务删除后固定记录仍需保留用于审计对账。
- 决策与依据见 ADR-0008 第 6、7 条。

Revision ID: 0006_w07_skills
"""

from __future__ import annotations

from collections import abc

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0006_w07_skills"
down_revision: str | None = "0005_w03_execution"
branch_labels: abc.Sequence[str] | None = None
depends_on: abc.Sequence[str] | None = None

SCHEMA = "app"


def upgrade() -> None:
    op.create_table(
        "skills",
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("content_digest", sa.Text(), nullable=False),
        sa.Column("git_commit", sa.Text(), nullable=False, server_default=""),
        sa.Column("reviewed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("allowed_tools", JSONB(), nullable=False),
        sa.Column("input_schema", JSONB(), nullable=True),
        sa.Column("output_schema", JSONB(), nullable=True),
        sa.Column("checks", JSONB(), nullable=False),
        sa.Column("limits", JSONB(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("slug", "version"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_skills_reviewed_slug",
        "skills",
        ["slug"],
        unique=False,
        postgresql_where=sa.text("reviewed AND enabled"),
        schema=SCHEMA,
    )
    op.create_table(
        "skill_pins",
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("digest", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("task_id"),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("skill_pins", schema=SCHEMA)
    op.drop_index("ix_skills_reviewed_slug", table_name="skills", schema=SCHEMA)
    op.drop_table("skills", schema=SCHEMA)
