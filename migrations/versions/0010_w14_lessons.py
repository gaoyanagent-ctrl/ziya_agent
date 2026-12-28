"""W14: 学习助手（app schema）

- app.lessons：课程与进度（material_name + material_rev 版本控制；chapters /
  progress 为带 schema_version 的 JSONB；Atlas-02 §5 lessons 表）。
- 决策与依据见 ADR-0014。

Revision ID: 0010_w14_lessons
"""

from __future__ import annotations

from collections import abc

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0010_w14_lessons"
down_revision: str | None = "0009_w11_scheduling"
branch_labels: abc.Sequence[str] | None = None
depends_on: abc.Sequence[str] | None = None

SCHEMA = "app"


def upgrade() -> None:
    op.create_table(
        "lessons",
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
        sa.Column("material_name", sa.Text(), nullable=False),
        sa.Column("material_rev", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("fingerprint", sa.Text(), nullable=False),
        sa.Column("chapters", JSONB(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="active"),
        sa.Column("progress", JSONB(), nullable=False),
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
        schema=SCHEMA,
    )
    op.create_index(
        "ix_lessons_owner_project", "lessons", ["owner_id", "project_id"], schema=SCHEMA
    )
    op.create_index(
        "ix_lessons_owner_material", "lessons", ["owner_id", "material_name"], schema=SCHEMA
    )


def downgrade() -> None:
    op.drop_index("ix_lessons_owner_material", table_name="lessons", schema=SCHEMA)
    op.drop_index("ix_lessons_owner_project", table_name="lessons", schema=SCHEMA)
    op.drop_table("lessons", schema=SCHEMA)
