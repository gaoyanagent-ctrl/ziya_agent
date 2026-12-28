"""空库迁移与升级测试（W13 CI 起步 · Atlas-03 §7 序列「空库迁移和升级测试」）。

在真实 PostgreSQL 上创建隔离空库，从零执行 alembic upgrade head，
校验业务表齐全、版本号等于 head、重复执行幂等，随后清理。
不依赖 atlas_test 业务库，可在 CI 序列中独立运行。
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.integration

DEFAULT_MIGRATION_DB_URL = (
    "postgresql+psycopg://atlas:atlas_dev_only@127.0.0.1:5440/atlas_migration_test"
)
MIGRATION_DB_URL = os.environ.get("ATLAS_MIGRATION_DATABASE_URL", DEFAULT_MIGRATION_DB_URL)

# 迁移 0001–0003 应建立的全部业务表（app schema）。
EXPECTED_TABLES = {
    "users",
    "sessions",
    "auth_attempts",
    "audit",
    "projects",
    "tasks",
    "runs",
    "task_events",
    "idempotency_keys",
    "artifacts",
    "sources",
}


def _server_dsn(db_url: str) -> str:
    base = db_url.replace("postgresql+psycopg://", "postgresql://", 1)
    return base.rsplit("/", 1)[0] + "/postgres"


def _db_name(db_url: str) -> str:
    return db_url.rsplit("/", 1)[1]


def _alembic_config():
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    return cfg


def _head_revision() -> str:
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(_alembic_config())
    head = script.get_current_head()
    assert head is not None
    return head


def _upgrade_head(db_url: str) -> None:
    from alembic import command

    os.environ["DATABASE_URL"] = db_url
    try:
        command.upgrade(_alembic_config(), "head")
    finally:
        os.environ.pop("DATABASE_URL", None)


@pytest.fixture(scope="module")
def empty_database() -> Iterator[str]:
    """创建空库 → upgrade head → 供用例断言 → 用例结束后删库。"""
    db_name = _db_name(MIGRATION_DB_URL)
    with psycopg.connect(_server_dsn(MIGRATION_DB_URL), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {db_name} WITH (FORCE)")
        # db_name 为常量配置，非用户输入
        conn.execute(f"CREATE DATABASE {db_name}")
    _upgrade_head(MIGRATION_DB_URL)
    yield MIGRATION_DB_URL
    with psycopg.connect(_server_dsn(MIGRATION_DB_URL), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {db_name} WITH (FORCE)")


def _app_tables_and_version(db_url: str) -> tuple[set[str], str]:
    engine: Engine = create_engine(db_url)
    try:
        app_tables = set(inspect(engine).get_table_names(schema="app"))
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        return app_tables, str(version)
    finally:
        engine.dispose()


def test_upgrade_head_from_empty_database(empty_database: str) -> None:
    """空库从零升级：业务表齐全，版本号等于 head。"""
    app_tables, version = _app_tables_and_version(empty_database)
    assert app_tables >= EXPECTED_TABLES
    assert version == _head_revision()


def test_upgrade_head_is_idempotent(empty_database: str) -> None:
    """重复执行 upgrade head：无错误，版本号不变。"""
    _upgrade_head(empty_database)
    app_tables, version = _app_tables_and_version(empty_database)
    assert app_tables >= EXPECTED_TABLES
    assert version == _head_revision()


def test_migration_drops_clean(empty_database: str) -> None:
    """迁移产物可清理：删库后重建仍能从零升级（夹具已删库，此处验证可重建）。"""
    db_name = _db_name(empty_database)
    with psycopg.connect(_server_dsn(empty_database), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {db_name} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {db_name}")
    try:
        _upgrade_head(empty_database)
        app_tables, version = _app_tables_and_version(empty_database)
        assert app_tables >= EXPECTED_TABLES
        assert version == _head_revision()
    finally:
        with psycopg.connect(_server_dsn(empty_database), autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {db_name} WITH (FORCE)")
