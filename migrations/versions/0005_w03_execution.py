"""W03: 持久化执行基础结构（app schema）

- runs 增加 active 列与「活动运行部分唯一」索引 uq_runs_active_task
  （同一任务至多一个活动运行；ADR-0002 第 7 条随 W03 租约落地）。
  建索引前对历史数据做软去重：每任务仅保留最新一行为活动，其余置 active=false，
  不删除数据。
- heavy_slots：跨进程数据库重任务槽位（浏览器与编译共享 heavy 槽位；
  Atlas-02 §3.2 第 2 条）。先申请后启动；租约异常时由回收器转移槽位。
- 决策与依据见 ADR-0006。

Revision ID: 0005_w03_execution
"""

from __future__ import annotations

from collections import abc

import sqlalchemy as sa
from alembic import op

revision: str = "0005_w03_execution"
down_revision: str | None = "0004_approvals_operations"
branch_labels: abc.Sequence[str] | None = None
depends_on: abc.Sequence[str] | None = None

SCHEMA = "app"


def upgrade() -> None:
    op.execute(sa.text("ALTER TABLE app.runs ADD COLUMN active BOOLEAN NOT NULL DEFAULT true"))
    # 软去重：每任务仅保留最新一行为活动运行（按 epoch、created_at 取最新）
    op.execute(
        sa.text(
            "UPDATE "
            + SCHEMA
            + ".runs r SET active = false WHERE EXISTS (SELECT 1 FROM "
            + SCHEMA
            + ".runs r2 WHERE r2.task_id = r.task_id "
            + "AND (r2.epoch, r2.created_at, r2.id) > (r.epoch, r.created_at, r.id))"
        )
    )
    op.create_index(
        "uq_runs_active_task",
        "runs",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("active"),
        schema=SCHEMA,
    )
    op.create_table(
        "heavy_slots",
        sa.Column("slot_name", sa.Text(), primary_key=True),
        sa.Column("holder_run_id", sa.dialects.postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("holder_task_id", sa.dialects.postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("holder_worker", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("epoch", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        schema=SCHEMA,
    )
    # 预置 heavy 槽位（浏览器与编译共享）
    op.execute(sa.text("INSERT INTO " + SCHEMA + ".heavy_slots (slot_name) VALUES ('heavy')"))


def downgrade() -> None:
    op.drop_table("heavy_slots", schema=SCHEMA)
    op.drop_index("uq_runs_active_task", table_name="runs", schema=SCHEMA)
    op.execute(sa.text("ALTER TABLE app.runs DROP COLUMN active"))
