"""集成测试夹具：真实 PostgreSQL + 迁移 + 应用实例。

数据库默认指向 deploy/docker-compose.yml 的 postgres（127.0.0.1:5440），
测试库名固定为 atlas_test，可用 ATLAS_TEST_DATABASE_URL 覆盖。
每个测试前清空业务表，测试间互不污染。
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_TEST_DB_URL = "postgresql+psycopg://atlas:atlas_dev_only@127.0.0.1:5440/atlas_test"
TEST_DB_URL = os.environ.get("ATLAS_TEST_DATABASE_URL", DEFAULT_TEST_DB_URL)

ADMIN_LOGIN = "admin"
ADMIN_PASSWORD = "atlas-integration-test-password"  # 仅测试使用，非真实凭据


def _server_dsn(db_url: str) -> str:
    base = db_url.replace("postgresql+psycopg://", "postgresql://", 1)
    return base.rsplit("/", 1)[0] + "/postgres"


def _ensure_test_database() -> None:
    import psycopg

    dsn = _server_dsn(TEST_DB_URL)
    db_name = TEST_DB_URL.rsplit("/", 1)[1]
    with psycopg.connect(dsn, autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)).fetchone()
        if not exists:
            # db_name 为常量配置，非用户输入
            conn.execute(f"CREATE DATABASE {db_name}")


def _run_migrations() -> None:
    os.environ["DATABASE_URL"] = TEST_DB_URL
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
def migrated_db() -> None:
    _ensure_test_database()
    _run_migrations()


@pytest.fixture(scope="session")
def engine(migrated_db: None) -> Iterator[Engine]:
    eng = create_engine(TEST_DB_URL)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def truncate_tables(engine: Engine) -> Iterator[None]:
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE app.sessions, app.users, app.auth_attempts, app.audit, "
                "app.projects, app.tasks, app.runs, app.task_events, app.idempotency_keys, "
                "app.approvals, app.operations, app.heavy_slots, "
                "app.artifacts, app.sources, app.skills, app.skill_pins, "
                "app.build_runs, app.sandbox_disposals, app.memories, "
                "app.schedules, app.triggers, app.notifications, app.outbox, "
                "app.lessons, app.model_providers, app.model_routes CASCADE"
            )
        )
    yield


@pytest.fixture(scope="session")
def admin_password_hash() -> str:
    from atlas.adapters.hashing import Argon2PasswordHasher

    return Argon2PasswordHasher().hash(ADMIN_PASSWORD)


@pytest.fixture()
def seeded_admin(engine: Engine, truncate_tables: None, admin_password_hash: str) -> dict[str, str]:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app.users (id, login, password_hash, is_admin) "
                "VALUES (:id, :login, :hash, true)"
            ),
            {"id": str(uuid.uuid4()), "login": ADMIN_LOGIN, "hash": admin_password_hash},
        )
    return {"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD}


@pytest.fixture()
def app(migrated_db: None, tmp_path):
    from apps.api.config import Settings
    from apps.api.main import create_app

    settings = Settings(
        database_url=TEST_DB_URL,
        public_origin="http://testserver",
        log_level="WARNING",
        artifact_root=str(tmp_path / "artifacts"),
    )
    return create_app(settings)


@pytest.fixture()
def client(app, seeded_admin: dict[str, str]):
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client
