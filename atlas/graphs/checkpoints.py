"""LangGraph 检查点装配（M03 / W03）。

ADR-0001 冻结：业务表与 LangGraph 检查点分 schema。检查点表位于
langgraph schema（CREATE SCHEMA IF NOT EXISTS + search_path），
thread_id = run.id（Atlas-02 §2：检查点以 run.id 作为 thread_id）。
"""

from __future__ import annotations

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

CHECKPOINT_SCHEMA = "langgraph"


def to_psycopg_dsn(database_url: str) -> str:
    """SQLAlchemy URL 转 psycopg DSN：postgresql+psycopg:// → postgresql://"""
    return database_url.replace("postgresql+psycopg://", "postgresql://", 1)


async def ensure_checkpoint_schema(dsn: str, schema: str = CHECKPOINT_SCHEMA) -> None:
    # schema 为常量配置名，非用户输入
    async with await AsyncConnection.connect(dsn, autocommit=True) as conn:
        await conn.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")


async def make_checkpointer(
    database_url: str, *, schema: str = CHECKPOINT_SCHEMA, max_size: int = 4
) -> AsyncPostgresSaver:
    """构建异步检查点 saver（连接池 search_path 指向检查点 schema）。"""
    dsn = to_psycopg_dsn(database_url)
    await ensure_checkpoint_schema(dsn, schema)
    pool = AsyncConnectionPool(
        conninfo=dsn + f" options='-csearch_path={schema}'",
        open=False,
        max_size=max_size,
        timeout=30,
    )
    await pool.open(wait=True)
    saver = AsyncPostgresSaver(pool)
    await saver.setup()
    return saver
