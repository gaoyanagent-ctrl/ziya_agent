"""W20 审查修复（A01/A02/A09，交接文档 2026-12-29）

- app.tasks.pending_input：reply 命令输入暂存列（A02；Worker 恢复消费一次后清空）。
- app.operations.approval_id 唯一索引（A09 / Atlas-02 §5：非空 approval_id 唯一，
  并发消费同一批准至多成功一次）；建索引前检查存量冲突，冲突则迁移失败并列出重复键。

Revision ID: 0012_w20_review_reply（受 alembic_version.version_num varchar(32) 限制用短名）
"""

from __future__ import annotations

from collections import abc

import sqlalchemy as sa
from alembic import op

revision: str = "0012_w20_review_reply"
down_revision: str | None = "0011_w16_model_config"
branch_labels: abc.Sequence[str] | None = None
depends_on: abc.Sequence[str] | None = None

SCHEMA = "app"


def upgrade() -> None:
    # A02：reply 输入暂存列
    op.add_column(
        "tasks",
        sa.Column("pending_input", sa.Text(), nullable=True),
        schema=SCHEMA,
    )
    # A09：存量冲突检查——同一批准多条账本记录时拒绝建索引（人工裁决后再迁移）
    duplicates = (
        op.get_bind()
        .execute(
            sa.text(
                f"SELECT approval_id, count(*) AS n FROM {SCHEMA}.operations "
                "GROUP BY approval_id HAVING count(*) > 1"
            )
        )
        .fetchall()
    )
    if duplicates:
        keys = ", ".join(str(row[0]) for row in duplicates[:20])
        raise RuntimeError(
            f"operations.approval_id 存在存量重复（{len(duplicates)} 组，示例：{keys}），"
            "请先人工裁决冲突数据再执行本迁移"
        )
    op.create_index(
        "uq_operations_approval_id",
        "operations",
        ["approval_id"],
        unique=True,
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_index("uq_operations_approval_id", table_name="operations", schema=SCHEMA)
    op.drop_column("tasks", "pending_input", schema=SCHEMA)
