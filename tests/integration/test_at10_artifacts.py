"""集成测试：AT10 项目与成果（同名多版本、越权、路径穿越、413、孤立回收、导出哈希）。

场景来源：Atlas-03 AT10 操作与通过条件。
诚实标记：上传/下载/导出/回收均跑在真实 PostgreSQL 与真实本地文件卷上；
「模拟登记失败」通过 monkeypatch 仓储注入（故障注入，非真实硬件故障）。
"""

from __future__ import annotations

import asyncio
import hashlib
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from atlas.adapters.clock import SystemClock
from atlas.adapters.repositories import (
    SqlArtifactRepository,
    SqlIdempotencyRepository,
    SqlProjectRepository,
)
from atlas.application.artifact import ArtifactService
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD

pytestmark = pytest.mark.integration


def login_csrf(client: TestClient, device: str = "test") -> str:
    response = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": device},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def upload_file(
    client: TestClient,
    csrf: str,
    key: str,
    filename: str = "报告.txt",
    data: bytes = b"content-a",
    mime: str = "text/plain",
    project_id: str | None = None,
):
    form = {} if project_id is None else {"project_id": project_id}
    return client.post(
        "/api/v1/uploads",
        files={"file": (filename, data, mime)},
        data=form,
        headers={"Idempotency-Key": key, "X-CSRF-Token": csrf},
    )


def make_reclaim_service(client: TestClient, engine: Engine) -> tuple[ArtifactService, object]:
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    service = ArtifactService(
        artifacts=SqlArtifactRepository(db),
        projects=SqlProjectRepository(db),
        idempotency=SqlIdempotencyRepository(db),
        store=client.app.state.store,
        clock=SystemClock(),
        db=db,
    )
    # 会话必须显式关闭：否则 idle-in-transaction 持锁阻塞后续测试的 TRUNCATE
    return service, db


def store_root(client: TestClient):
    return client.app.state.store._root  # 测试内直接检查文件卷


class TestAt10Upload:
    def test_concurrent_same_key_upload_creates_one_artifact(self, client, app, engine):
        key = "at10-concurrent-upload"
        data = b"concurrent-body"

        def post_one(_index: int):
            with TestClient(app) as thread_client:
                login = thread_client.post(
                    "/api/v1/sessions",
                    json={
                        "login": ADMIN_LOGIN,
                        "password": ADMIN_PASSWORD,
                        "device": "concurrent-upload",
                    },
                )
                assert login.status_code == 200
                csrf = login.json()["csrf_token"]
                return thread_client.post(
                    "/api/v1/uploads",
                    files={"file": ("报告.txt", data, "text/plain")},
                    headers={"Idempotency-Key": key, "X-CSRF-Token": csrf},
                )

        with ThreadPoolExecutor(max_workers=10) as pool:
            responses = list(pool.map(post_one, range(10)))

        # 通过条件：只登记 1 个成果，所有响应重放同一结果
        assert {r.status_code for r in responses} == {201}
        ids = {r.json()["id"] for r in responses}
        assert len(ids) == 1
        with engine.connect() as conn:
            count = conn.execute(text("SELECT count(*) FROM app.artifacts")).scalar()
        assert count == 1

        # 竞争败者已原子移动的文件成为孤立文件；宽限期 0 回收后卷内只剩已登记文件
        service, db = make_reclaim_service(client, engine)
        try:
            asyncio.run(service.reclaim_orphans(grace_seconds=0))
        finally:
            db.close()
        root = store_root(client)
        files = sorted(p.name for p in root.iterdir() if p.is_file())
        assert len(files) == 1

    def test_same_name_different_content_versions_traceable(self, client, engine):
        csrf = login_csrf(client)
        first = upload_file(client, csrf, "k1", data=b"version-1")
        second = upload_file(client, csrf, "k2", data=b"version-2")
        assert first.status_code == 201 and second.status_code == 201
        assert first.json()["sha256"] != second.json()["sha256"]
        listing = client.get(f"/api/v1/projects/{first.json()['project_id']}/artifacts")
        assert listing.status_code == 200
        items = listing.json()["items"]
        assert len(items) == 2
        assert {item["filename"] for item in items} == {"报告.txt"}
        # 两个版本均可下载且内容正确
        for item in items:
            download = client.get(f"/api/v1/artifacts/{item['id']}/download")
            assert download.status_code == 200
            expected = b"version-1" if item["sha256"] == first.json()["sha256"] else b"version-2"
            assert download.content == expected
            assert "attachment" in download.headers["content-disposition"]
            assert download.headers["cache-control"] == "no-store"

    def test_oversize_26mib_413(self, client):
        csrf = login_csrf(client)
        data = b"x" * (26 * 1024 * 1024)  # AT10：26 MiB 超过 25 MiB 上限
        response = upload_file(client, csrf, "k-big", data=data)
        assert response.status_code == 413
        assert response.json()["code"] == "UPLOAD_TOO_LARGE"

    def test_path_traversal_rejected(self, client):
        csrf = login_csrf(client)
        for index, bad_name in enumerate(("../../etc/passwd", "a/b.txt", "..", ".")):
            response = upload_file(client, csrf, f"k-bad-{index}", filename=bad_name)
            assert response.status_code == 422, bad_name

    def test_idempotent_replay_and_conflict(self, client):
        csrf = login_csrf(client)
        first = upload_file(client, csrf, "k-idem", data=b"same")
        replay = upload_file(client, csrf, "k-idem", data=b"same")
        assert replay.status_code == 201
        assert replay.json()["id"] == first.json()["id"]
        conflict = upload_file(client, csrf, "k-idem", data=b"different")
        assert conflict.status_code == 409

    def test_missing_idempotency_key_400(self, client):
        csrf = login_csrf(client)
        response = client.post(
            "/api/v1/uploads",
            files={"file": ("a.txt", b"x", "text/plain")},
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 400
        assert response.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"

    def test_anonymous_rejected(self, client):
        response = client.post(
            "/api/v1/uploads",
            files={"file": ("a.txt", b"x", "text/plain")},
            headers={"Idempotency-Key": "k-anon"},
        )
        assert response.status_code == 401


class TestAt10AccessControl:
    def test_cross_project_listing_404(self, client):
        csrf = login_csrf(client)
        created = upload_file(client, csrf, "k-x")
        project_id = created.json()["project_id"]
        other = "11111111-1111-4111-8111-111111111111"
        assert other != project_id
        listing = client.get(f"/api/v1/projects/{other}/artifacts")
        assert listing.status_code == 404
        export = client.get(f"/api/v1/projects/{other}/export")
        assert export.status_code == 404

    def test_download_unknown_id_404(self, client):
        login_csrf(client)
        response = client.get("/api/v1/artifacts/11111111-1111-4111-8111-111111111111/download")
        assert response.status_code == 404

    def test_download_anonymous_401(self, client):
        response = client.get("/api/v1/artifacts/whatever/download")
        assert response.status_code == 401


class TestAt10OrphanReclaim:
    def test_registration_failure_orphan_reclaimed_registered_safe(
        self, client, engine, monkeypatch
    ):
        csrf = login_csrf(client)
        # 先正常登记一个文件，作为「已登记文件」对照
        good = upload_file(client, csrf, "k-good", data=b"keep-me")
        assert good.status_code == 201
        with engine.connect() as conn:
            good_key = conn.execute(
                text("SELECT object_key FROM app.artifacts WHERE id = :id"),
                {"id": good.json()["id"]},
            ).scalar()

        # 注入登记失败：文件已原子移动但未入库 → 孤立文件
        async def failing_add(self, record):
            raise RuntimeError("模拟登记失败（故障注入）")

        monkeypatch.setattr(SqlArtifactRepository, "add", failing_add)
        # TestClient 默认把服务端异常重新抛出（raise_server_exceptions）；
        # 生产环境由 Exception handler 返回 500，此处捕获即等价。
        with pytest.raises(RuntimeError):
            upload_file(client, csrf, "k-broken", data=b"orphan-body")

        root = store_root(client)
        files_before = sorted(p.name for p in root.iterdir() if p.is_file())
        assert good_key in files_before
        assert len(files_before) == 2  # 一个已登记 + 一个孤立

        # 回收：宽限期 0，孤立文件应被删除，已登记文件不受影响
        service, db = make_reclaim_service(client, engine)
        try:
            report = asyncio.run(service.reclaim_orphans(grace_seconds=0))
        finally:
            db.close()
        assert len(report.removed_final) == 1
        files_after = sorted(p.name for p in root.iterdir() if p.is_file())
        assert good_key in files_after
        assert report.removed_final[0] not in files_after
        # 已登记文件内容完好
        download = client.get(f"/api/v1/artifacts/{good.json()['id']}/download")
        assert download.content == b"keep-me"


class TestAt10Projects:
    def test_create_list_get_flow(self, client):
        csrf = login_csrf(client)
        created = client.post(
            "/api/v1/projects",
            json={"name": "维修 Demo", "privacy": "private"},
            headers={"Idempotency-Key": "k-proj-1", "X-CSRF-Token": csrf},
        )
        assert created.status_code == 201
        project_id = created.json()["id"]
        assert created.json()["progress"] == {"artifact_count": 0, "task_count": 0}

        # 幂等重放：同键同内容返回同一项目
        replay = client.post(
            "/api/v1/projects",
            json={"name": "维修 Demo", "privacy": "private"},
            headers={"Idempotency-Key": "k-proj-1", "X-CSRF-Token": csrf},
        )
        assert replay.status_code == 201
        assert replay.json()["id"] == project_id

        # 重名 409
        duplicate = client.post(
            "/api/v1/projects",
            json={"name": "维修 Demo"},
            headers={"Idempotency-Key": "k-proj-2", "X-CSRF-Token": csrf},
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "PROJECT_NAME_EXISTS"

        # 上传到指定项目后，摘要计数增加
        # 先做一次不带 project_id 的上传，触发默认项目「个人收件箱」创建
        default_upload = upload_file(client, csrf, "k-default-proj")
        assert default_upload.status_code == 201
        uploaded = upload_file(client, csrf, "k-in-proj", project_id=project_id)
        assert uploaded.status_code == 201
        detail = client.get(f"/api/v1/projects/{project_id}")
        assert detail.status_code == 200
        assert detail.json()["progress"]["artifact_count"] == 1

        listing = client.get("/api/v1/projects")
        assert listing.status_code == 200
        names = {item["name"] for item in listing.json()["items"]}
        assert "维修 Demo" in names
        assert "个人收件箱" in names  # 默认项目仍存在

    def test_create_requires_idempotency_key(self, client):
        csrf = login_csrf(client)
        response = client.post(
            "/api/v1/projects",
            json={"name": "无键项目"},
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 400
        assert response.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"

    def test_get_unknown_project_404(self, client):
        login_csrf(client)
        response = client.get("/api/v1/projects/11111111-1111-4111-8111-111111111111")
        assert response.status_code == 404


class TestAt10Export:
    def test_export_hash_consistency(self, client):
        csrf = login_csrf(client)
        payload_a = b"export-a"
        payload_b = b"export-b"
        created = upload_file(client, csrf, "k-ea", data=payload_a)
        upload_file(client, csrf, "k-eb", filename="b.txt", data=payload_b)
        project_id = created.json()["project_id"]

        manifest = client.get(f"/api/v1/projects/{project_id}/export")
        assert manifest.status_code == 200
        body = manifest.json()
        assert body["hash_verified"] is True
        assert body["schema_version"] == 1
        digests = {item["sha256"] for item in body["artifacts"]}
        assert digests == {
            hashlib.sha256(payload_a).hexdigest(),
            hashlib.sha256(payload_b).hexdigest(),
        }
        # 清单不泄露内部对象键与文件卷路径
        raw = manifest.text
        assert "object_key" not in raw
        assert str(store_root(client)) not in raw

    def test_export_detects_tampered_file(self, client, engine):
        csrf = login_csrf(client)
        created = upload_file(client, csrf, "k-tamper", data=b"original")
        project_id = created.json()["project_id"]
        with engine.connect() as conn:
            object_key = conn.execute(
                text("SELECT object_key FROM app.artifacts WHERE id = :id"),
                {"id": created.json()["id"]},
            ).scalar()
        (store_root(client) / object_key).write_bytes(b"tampered")
        manifest = client.get(f"/api/v1/projects/{project_id}/export")
        assert manifest.status_code == 500
        assert manifest.json()["code"] == "EXPORT_HASH_MISMATCH"
