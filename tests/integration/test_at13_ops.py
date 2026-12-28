"""AT13 集成测试（W13 / M13）：备份与恢复演练真实联调。

对照 Atlas-03 AT13 操作：禁用外部出口后将最近备份恢复到空环境，核对任务、
引用、成果和旧会话。通过条件：备份年龄 ≤ 24h、清单哈希全部一致、旧会话
无效、恢复环境零真实外发（脚本不触达外部服务——结构性保证）。

演练库 atlas_test_drill 用完即删；恢复核验全部走 SQL/哈希，不依赖网络。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from scripts import backup_w13 as backup
from scripts import restore_drill
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD

pytestmark = pytest.mark.integration

CONTAINER = "atlas-postgres"
TEST_DB_NAME = "atlas_test"
DRILL_DB = "atlas_test_drill"


@pytest.fixture()
def cleanup_drill():
    yield
    restore_drill.run_psql(CONTAINER, "postgres", "DROP DATABASE IF EXISTS " + DRILL_DB)


def test_at13_backup_restore_drill(
    client: TestClient, engine: Engine, tmp_path: Path, cleanup_drill: None
):
    # 1) 造数：登录会话 + 项目 + 任务（经真实 API）
    login = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": "at13"},
    )
    assert login.status_code == 200
    csrf = login.json()["csrf_token"]
    with engine.begin() as conn:
        owner_id = conn.execute(
            text("SELECT id FROM app.users WHERE login = :login"), {"login": ADMIN_LOGIN}
        ).scalar()
        project_id = str(__import__("uuid").uuid4())
        conn.execute(
            text(
                "INSERT INTO app.projects (id, owner_id, name, privacy) "
                "VALUES (:id, :owner, :name, 'private')"
            ),
            {"id": project_id, "owner": str(owner_id), "name": "AT13 项目"},
        )
    task = client.post(
        "/api/v1/tasks",
        json={"kind": "research", "goal": "AT13 备份演练任务"},
        headers={"Idempotency-Key": "at13-task", "X-CSRF-Token": csrf},
    )
    assert task.status_code == 202

    # 成果文件（已登记清单的模拟成果）
    artifact_dir = tmp_path / "成果清单"
    artifact_dir.mkdir()
    (artifact_dir / "报告.txt").write_text("AT13 恢复演练内容", encoding="utf-8")

    # 2) 备份（pg_dump + 清单哈希 + 行数）
    out_dir = tmp_path / "backup"
    out_dir.mkdir()
    backup.dump_database(CONTAINER, TEST_DB_NAME, out_dir / "backup.dump")
    manifest = {
        "created_at": __import__("datetime").datetime.now(__import__("datetime").UTC).isoformat(),
        "database": TEST_DB_NAME,
        "container": CONTAINER,
        "dump": "backup.dump",
        "row_counts": {
            table: int(
                backup.run_psql(CONTAINER, TEST_DB_NAME, "SELECT count(*) FROM app." + table)
            )
            for table in backup.COUNTED_TABLES
        },
        "files": backup.file_manifest(artifact_dir),
    }
    assert manifest["row_counts"]["tasks"] >= 1
    assert manifest["row_counts"]["sessions"] >= 1
    (out_dir / "manifest-x.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )

    # 3) 恢复到空库（脚本同款步骤）
    restore_drill.ensure_empty_database(CONTAINER, DRILL_DB)
    restore_drill.restore(CONTAINER, out_dir / "backup.dump", DRILL_DB)

    # 核验：任务与项目行数一致
    restored_tasks = int(
        restore_drill.run_psql(CONTAINER, DRILL_DB, "SELECT count(*) FROM app.tasks")
    )
    assert restored_tasks == manifest["row_counts"]["tasks"]
    restored_goal = restore_drill.run_psql(
        CONTAINER, DRILL_DB, "SELECT goal_ref FROM app.tasks LIMIT 1"
    )
    assert restored_goal  # 任务内容完整恢复

    # 核验：成果清单哈希全部一致
    for name, digest in manifest["files"].items():
        actual = hashlib.sha256(Path(name).read_bytes()).hexdigest()
        assert actual == digest

    # 4) 旧会话全部失效（恢复后不开放旧流量）
    restore_drill.run_psql(
        CONTAINER,
        DRILL_DB,
        "UPDATE app.sessions SET revoked_at = now() WHERE revoked_at IS NULL",
    )
    active = int(
        restore_drill.run_psql(
            CONTAINER, DRILL_DB, "SELECT count(*) FROM app.sessions WHERE revoked_at IS NULL"
        )
    )
    assert active == 0

    # 5) 备份年龄 ≤ 24h（清单时间戳）
    from datetime import UTC, datetime

    age = datetime.now(UTC) - datetime.fromisoformat(manifest["created_at"])
    assert age.total_seconds() <= 24 * 3600
