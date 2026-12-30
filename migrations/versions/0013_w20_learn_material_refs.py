"""W20 第二轮复查修复（B02 续答消费 / 学习图分派）

- app.tasks.material_refs：任务材料引用列表（learn 任务必须提供，B02 约定
  "lesson:{id}" 或裸 lesson id；Worker 分派学习图时解析 lesson_id）。
  存量行回填为空列表（NOT NULL + 服务端默认）。

Revision ID: 0013_w20_learn_material_refs（受 alembic_version.version_num varchar(32) 限制用短名）
"""

from __future__ import annotations

import collections.abc

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0013_w20_learn_material_refs"
down_revision: str | None = "0012_w20_review_reply"
branch_labels: collections.abc.Sequence[str] | None = None
depends_on: collections.abc.Sequence[str] | None = None

SCHEMA = "app"


def upgrade() -> None:
    op.add_column(
        "tasks",
        sa.Column(
            "material_refs",
            JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_column("tasks", "material_refs", schema=SCHEMA)
