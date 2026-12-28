"""W10: 项目与成果基础表（app schema）

- artifacts / sources（Atlas-02 §5：object_key 唯一、task_id 索引）
- sources 消费方为 W06 知识联调，本迁移仅建表（ADR-0003）
- artifacts.task_id 用可空文本而非外键：空值表示用户直接上传（ADR-0003）

Revision ID: 0003_artifacts
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_artifacts"
down_revision: str | None = "0002_tasks"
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
    # ADR-0002 第 3 条预留：项目名按属主唯一（W10 落地）；
    # 若存量数据存在重名，本迁移会失败——需先人工清理（扩展先行的纪律）。
    op.create_index(
        "uq_projects_owner_name",
        "projects",
        ["owner_id", "name"],
        unique=True,
        schema=SCHEMA,
    )
    op.create_table(
        "artifacts",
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
        sa.Column("task_id", sa.Text(), nullable=True),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("mime", sa.Text(), nullable=False, server_default="application/octet-stream"),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        _ts_column("created_at"),
        _ts_column("updated_at"),
        schema=SCHEMA,
    )
    op.create_index(
        "uq_artifacts_object_key", "artifacts", ["object_key"], unique=True, schema=SCHEMA
    )
    op.create_index("ix_artifacts_task_id", "artifacts", ["task_id"], schema=SCHEMA)
    op.create_index(
        "ix_artifacts_project_created", "artifacts", ["project_id", "created_at"], schema=SCHEMA
    )

    op.create_table(
        "sources",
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
        sa.Column("task_id", sa.Text(), nullable=True),
        sa.Column("locator", sa.Text(), nullable=False),
        sa.Column("rev", sa.Text(), nullable=False, server_default=""),
        sa.Column("block", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("excerpt_ref", sa.Text(), nullable=False, server_default=""),
        _ts_column("created_at"),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_sources_project_created", "sources", ["project_id", "created_at"], schema=SCHEMA
    )


def downgrade() -> None:
    op.drop_table("sources", schema=SCHEMA)
    op.drop_table("artifacts", schema=SCHEMA)
    op.drop_index("uq_projects_owner_name", table_name="projects", schema=SCHEMA)
