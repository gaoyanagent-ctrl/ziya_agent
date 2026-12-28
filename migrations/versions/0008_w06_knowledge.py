"""W06: 记忆表（app schema）

- app.memories：记忆候选与已确认记忆（Atlas-02 §5：project_id、state、
  source_ref、supersedes_id、expires_at）。项目 + 状态索引；supersedes_id
  自引用支撑更正链；version 支撑 If-Match 乐观并发（§6）。
- 撤销/更正为状态迁移不物理删除；删除走保留范围说明（检查点、备份到期、
  原始资料独立保留）。决策与依据见 ADR-0010。

Revision ID: 0008_w06_knowledge
"""

from __future__ import annotations

from collections import abc

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0008_w06_knowledge"
down_revision: str | None = "0007_w09_sandbox"
branch_labels: abc.Sequence[str] | None = None
depends_on: abc.Sequence[str] | None = None

SCHEMA = "app"


def upgrade() -> None:
    op.create_table(
        "memories",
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
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("confidence_basis", sa.Text(), nullable=False),
        sa.Column(
            "supersedes_id",
            UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.memories.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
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
    op.create_index("ix_memories_project_state", "memories", ["project_id", "state"], schema=SCHEMA)
    op.create_index("ix_memories_supersedes", "memories", ["supersedes_id"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_index("ix_memories_supersedes", table_name="memories", schema=SCHEMA)
    op.drop_index("ix_memories_project_state", table_name="memories", schema=SCHEMA)
    op.drop_table("memories", schema=SCHEMA)
