"""LangGraph 检查点装配（M03 / W03）。

ADR-0001 冻结：业务表与 LangGraph 检查点分 schema。检查点表位于
langgraph schema（CREATE SCHEMA IF NOT EXISTS + search_path），
thread_id = run.id（Atlas-02 §2：检查点以 run.id 作为 thread_id）。
"""

from __future__ import annotations

from typing import Any, cast
from urllib.parse import quote

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

CHECKPOINT_SCHEMA = "langgraph"


def to_psycopg_dsn(database_url: str) -> str:
    """SQLAlchemy URL 转 psycopg DSN：postgresql+psycopg:// → postgresql://"""
    return database_url.replace("postgresql+psycopg://", "postgresql://", 1)


def with_search_path(dsn: str, schema: str) -> str:
    """连接串附带 search_path（URI 参数需 URL 编码；schema 为常量配置名）。"""
    separator = "&" if "?" in dsn else "?"
    return dsn + separator + "options=" + quote("-csearch_path=" + schema)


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
        conninfo=with_search_path(dsn, schema),
        open=False,
        max_size=max_size,
        timeout=30,
        kwargs={"autocommit": True},
    )
    await pool.open(wait=True)
    # psycopg 连接池行类型与 saver 声明不同；运行时兼容，显式 cast 通过类型检查
    saver = AsyncPostgresSaver(cast("AsyncConnectionPool[AsyncConnection[dict[str, Any]]]", pool))
    await saver.setup()
    return saver


async def close_checkpointer(saver: AsyncPostgresSaver) -> None:
    """关闭检查点连接池（测试与 Worker 退出时使用）。"""
    pool = getattr(saver, "conn", None)
    if pool is not None:
        await pool.close()
