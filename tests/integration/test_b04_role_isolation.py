"""集成测试：W20 第二轮复查 B04——数据库角色分离隔离验证（A09 后续）。

接手时核实（2026-12-30）：当前应用与迁移共用同一连接身份（atlas，超级用户，
集群内唯一非系统角色），应用连接对 app.audit 持有 UPDATE/DELETE 权限——
审计防修改目前只是代码约定。本测试用隔离角色验证授权工件
deploy/roles-b04.sql 的效果：

- 应用角色可追加审计（INSERT/SELECT），修改（UPDATE）与删除（DELETE）
  历史被数据库拒绝（InsufficientPrivilege）；业务表 DML 不受影响；
- 迁移角色可在隔离空库独立完成 alembic upgrade head（表 OWNER = 迁移角色）；
- 「同一批准并发消费至多一次」的既有测试保留于 AT05（唯一索引 uq_operations_approval_id）。

连接身份非超级用户、无法创建角色时 pytest.skip（跳过原因记录于 issues，
不计为通过）。测试角色名带随机后缀，结束后 REASSIGN OWNED + DROP ROLE 清理。
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from tests.integration.conftest import ADMIN_LOGIN, TEST_DB_URL

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
ROLES_SQL = REPO_ROOT / "deploy" / "roles-b04.sql"


def _fetch_one(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> Any:
    """psycopg 单值查询（fetchone 口径）。"""
    row = conn.execute(sql, params).fetchone()
    assert row is not None
    return row[0]


@dataclass(frozen=True)
class Roles:
    app_role: str
    mig_role: str
    app_password: str
    mig_password: str
    hostport: str
    superuser: str
    super_password: str
    dbname: str

    def dsn(self, database: str, role: str | None = None, password: str | None = None) -> str:
        user = role or self.superuser
        secret = password if password is not None else self.super_password
        return f"postgresql://{user}:{secret}@{self.hostport}/{database}"


def _parse(db_url: str) -> tuple[str, str, str, str]:
    base = db_url.replace("postgresql+psycopg://", "", 1)
    userinfo, hostpart = base.split("@", 1)
    user, password = userinfo.split(":", 1)
    hostport, dbname = hostpart.split("/", 1)
    return user, password, hostport, dbname


@pytest.fixture()
def roles(engine: Engine) -> Iterator[Roles]:
    superuser, password, hostport, dbname = _parse(TEST_DB_URL)
    server_dsn = f"postgresql://{superuser}:{password}@{hostport}/postgres"
    with psycopg.connect(server_dsn, autocommit=True) as conn:
        is_super = _fetch_one(conn, "SELECT usesuper FROM pg_user WHERE usename = current_user")
    if not is_super:
        pytest.skip("当前连接身份非超级用户，无法创建隔离角色验证 B04 授权（原因记录于 issues）")
    suffix = uuid.uuid4().hex[:12]
    app_role = "b04_app_" + suffix
    mig_role = "b04_mig_" + suffix
    app_password = "B04app-" + suffix
    mig_password = "B04mig-" + suffix
    # 应用授权工件本身（替换角色名与占位密码后执行，验证交付物有效）
    sql = ROLES_SQL.read_text(encoding="utf-8")
    sql = sql.replace("atlas_app_dev_only_change_me", app_password)
    sql = sql.replace("atlas_migrator_dev_only_change_me", mig_password)
    sql = sql.replace("atlas_app", app_role)
    sql = sql.replace("atlas_migrator", mig_role)
    with psycopg.connect(
        f"postgresql://{superuser}:{password}@{hostport}/{dbname}", autocommit=True
    ) as conn:
        conn.execute(sql)
    yield Roles(
        app_role, mig_role, app_password, mig_password, hostport, superuser, password, dbname
    )
    # REASSIGN OWNED / REVOKE 均为库级操作，须在授权所在库（目标库）内执行
    with psycopg.connect(
        f"postgresql://{superuser}:{password}@{hostport}/{dbname}", autocommit=True
    ) as conn:
        # 清理顺序：所有权移回超级用户 → 撤销全部授权依赖 → DROP ROLE
        has_langgraph = conn.execute(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = 'langgraph'"
        ).fetchone()
        for role in (app_role, mig_role):
            conn.execute(f'REASSIGN OWNED BY "{role}" TO "{superuser}"')
            conn.execute(f'REVOKE ALL ON ALL TABLES IN SCHEMA app FROM "{role}"')
            conn.execute(f'REVOKE ALL ON ALL SEQUENCES IN SCHEMA app FROM "{role}"')
            conn.execute(f'REVOKE ALL ON SCHEMA app FROM "{role}"')
            conn.execute(f'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM "{role}"')
            conn.execute(f'REVOKE ALL ON SCHEMA public FROM "{role}"')
            if has_langgraph:
                conn.execute(f'REVOKE ALL ON ALL TABLES IN SCHEMA langgraph FROM "{role}"')
                conn.execute(f'REVOKE ALL ON ALL SEQUENCES IN SCHEMA langgraph FROM "{role}"')
                conn.execute(f'REVOKE ALL ON SCHEMA langgraph FROM "{role}"')
            conn.execute(f'DROP ROLE IF EXISTS "{role}"')


def test_b04_app_role_audit_append_only(engine: Engine, seeded_admin: dict, roles: Roles) -> None:
    """B04：应用角色可追加审计、不能修改/删除历史；业务表 DML 不受影响。"""
    owner_id = None
    with engine.begin() as conn:
        owner_id = conn.execute(
            text("SELECT id FROM app.users WHERE login = :login"), {"login": ADMIN_LOGIN}
        ).scalar()
        assert owner_id is not None
        # 前置：审计表存在历史记录（超级用户写入）
        conn.execute(
            text(
                "INSERT INTO app.audit (id, actor_id, action, target, outcome, trace_id, payload) "
                "VALUES (gen_random_uuid(), NULL, 'b04.seed', 't', 'ok', '', '{}'::jsonb)"
            )
        )

    with psycopg.connect(
        roles.dsn(roles.dbname, roles.app_role, roles.app_password), autocommit=True
    ) as conn:
        # 追加审计：允许
        conn.execute(
            "INSERT INTO app.audit (id, actor_id, action, target, outcome, trace_id, payload) "
            "VALUES (gen_random_uuid(), NULL, 'b04.append', 't', 'ok', '', '{}'::jsonb)"
        )
        count = _fetch_one(
            conn, "SELECT count(*) FROM app.audit WHERE action IN ('b04.seed', 'b04.append')"
        )
        assert count >= 2
        # 修改历史：数据库拒绝
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE app.audit SET outcome = 'hacked' WHERE action = 'b04.seed'")
        # 删除历史：数据库拒绝
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM app.audit WHERE action = 'b04.seed'")
        # 读取：允许（审计可查）
        readable = _fetch_one(conn, "SELECT count(*) FROM app.audit WHERE action = 'b04.seed'")
        assert readable == 1
        # 业务表 DML 不受影响（项目插入/更新）
        conn.execute(
            "INSERT INTO app.projects (id, owner_id, name, privacy) "
            "VALUES (gen_random_uuid(), %s, 'b04-app-project', 'private')",
            (str(owner_id),),
        )
        conn.execute(
            "UPDATE app.projects SET name = 'b04-app-project-2' WHERE name = 'b04-app-project'"
        )
        renamed = _fetch_one(
            conn, "SELECT count(*) FROM app.projects WHERE name = 'b04-app-project-2'"
        )
        assert renamed == 1


def _head_revision() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    head = script.get_current_head()
    assert head is not None
    return head


def test_b04_migrator_can_upgrade_independently(roles: Roles) -> None:
    """B04：迁移角色在隔离空库独立完成 alembic upgrade head（表 OWNER = 迁移角色）。"""
    scratch = "atlas_b04_mig_" + uuid.uuid4().hex[:12]
    server_dsn = roles.dsn("postgres")
    with psycopg.connect(server_dsn, autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {scratch}")
    try:
        # 库级 CREATE + public schema CREATE（空库建 schema/alembic_version 所需）
        with psycopg.connect(roles.dsn(scratch), autocommit=True) as conn:
            conn.execute(f'GRANT CREATE ON DATABASE {scratch} TO "{roles.mig_role}"')
            conn.execute(f'GRANT CREATE ON SCHEMA public TO "{roles.mig_role}"')
        # 以迁移角色身份独立执行迁移
        mig_url = "postgresql+psycopg://" + roles.dsn(
            scratch, roles.mig_role, roles.mig_password
        ).replace("postgresql://", "", 1)
        os.environ["DATABASE_URL"] = mig_url
        try:
            from alembic import command
            from alembic.config import Config

            cfg = Config(str(REPO_ROOT / "alembic.ini"))
            cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
            command.upgrade(cfg, "head")
        finally:
            os.environ.pop("DATABASE_URL", None)
        # 断言：版本号 = head；业务表齐全；表 OWNER 为迁移角色（独立升级能力）
        with psycopg.connect(roles.dsn(scratch, roles.mig_role, roles.mig_password)) as conn:
            version = _fetch_one(conn, "SELECT version_num FROM public.alembic_version")
            assert version == _head_revision()
            tables = _fetch_one(
                conn, "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'app'"
            )
            assert tables >= 15
            owners = conn.execute(
                "SELECT DISTINCT r.rolname FROM pg_class c "
                "JOIN pg_roles r ON r.oid = c.relowner "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'app' AND c.relkind = 'r'"
            ).fetchall()
            assert [row[0] for row in owners] == [roles.mig_role]
    finally:
        with psycopg.connect(server_dsn, autocommit=True) as conn:
            conn.execute(f"DROP DATABASE IF EXISTS {scratch} WITH (FORCE)")
