"""W16: 模型配置（app schema）

- app.model_providers：供应商配置（provider_id 每用户唯一；models/price JSONB；
  api_key_file 只存路径——密钥纪律）。
- app.model_routes：用途 → 供应商路由偏好（purpose 每用户唯一；偏好语义，
  最终选择仍经 W04 隐私过滤与质量排序）。
- 决策与依据见 ADR-0016。

Revision ID: 0011_w16_model_config
"""

from __future__ import annotations

from collections import abc

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision: str = "0011_w16_model_config"
down_revision: str | None = "0010_w14_lessons"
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
        "model_providers",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_id",
            UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False, server_default="cloud"),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("models", JSONB(), nullable=False),
        sa.Column("api_key_file", sa.Text(), nullable=False, server_default=""),
        sa.Column("quality_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("available", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("price", JSONB(), nullable=True),
        sa.Column("simulated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        *_ts_columns(),
        sa.UniqueConstraint("owner_id", "provider_id", name="uq_model_providers_owner_id"),
        schema=SCHEMA,
    )
    op.create_table(
        "model_routes",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_id",
            UUID(as_uuid=True),
            sa.ForeignKey(f"{SCHEMA}.users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("provider_id", sa.Text(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=True),
        *_ts_columns(),
        sa.UniqueConstraint("owner_id", "purpose", name="uq_model_routes_owner_purpose"),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_table("model_routes", schema=SCHEMA)
    op.drop_table("model_providers", schema=SCHEMA)
