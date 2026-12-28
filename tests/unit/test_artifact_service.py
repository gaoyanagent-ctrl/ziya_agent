"""成果应用服务单元测试（M10 / W10）：内存 fake，不依赖数据库与文件系统。

覆盖 AT10 服务层场景：同名不同内容多版本、幂等重放、超限 413、
路径穿越 422、越权 404、登记失败产生孤立文件、回收不伤已登记文件、
导出哈希校验。
"""

from __future__ import annotations

import asyncio
import hashlib

import pytest

from atlas.application.artifact import ArtifactError, ArtifactService
from atlas.domain.artifact import MAX_UPLOAD_BYTES
from atlas.ports.artifact import ArtifactRecord
from atlas.ports.storage import StoreEntry, TempObject
from atlas.ports.task import IdempotencyRecord, ProjectRecord
from tests.unit.fakes import FakeClock

OWNER = "owner-1"
OTHER = "owner-2"
PROJECT = "project-1"


class FakeDB:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class FakeProjectRepo:
    def __init__(self):
        self.projects = {
            PROJECT: ProjectRecord(
                id=PROJECT,
                owner_id=OWNER,
                name="个人收件箱",
                privacy="private",
                created_at=FakeClock().now(),
                updated_at=FakeClock().now(),
            )
        }

    async def get_for_owner(self, project_id: str, owner_id: str):
        record = self.projects.get(project_id)
        if record and record.owner_id == owner_id:
            return record
        return None

    async def ensure_default(self, owner_id: str):
        record = ProjectRecord(
            id=f"default-{owner_id}",
            owner_id=owner_id,
            name="个人收件箱",
            privacy="private",
            created_at=FakeClock().now(),
            updated_at=FakeClock().now(),
        )
        self.projects[record.id] = record
        return record


class FakeArtifactRepo:
    def __init__(self):
        self.records: dict[str, ArtifactRecord] = {}
        self.fail_add = False

    async def add(self, record: ArtifactRecord) -> None:
        if self.fail_add:
            raise RuntimeError("模拟登记失败")
        self.records[record.id] = record

    async def get_for_owner(self, artifact_id: str, owner_id: str):
        record = self.records.get(artifact_id)
        if record and record.owner_id == owner_id:
            return record
        return None

    async def list_for_project(self, project_id: str):
        return [record for record in self.records.values() if record.project_id == project_id]

    async def all_object_keys(self) -> set[str]:
        return {record.object_key for record in self.records.values()}


class FakeIdempotencyRepo:
    def __init__(self):
        self.records: dict[tuple[str, str, str], IdempotencyRecord] = {}

    async def get(self, owner_id: str, route: str, key: str):
        return self.records.get((owner_id, route, key))

    async def insert(self, record: IdempotencyRecord) -> bool:
        slot = (record.owner_id, record.route, record.key)
        if slot in self.records:
            return False
        self.records[slot] = record
        return True


class FakeStore:
    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.temps: dict[str, bytes] = {}
        self._counter = 0
        self.missing_keys: set[str] = set()

    async def write_temp(self, data: bytes) -> TempObject:
        self._counter += 1
        name = f"temp-{self._counter}.bin"
        self.temps[name] = data
        return TempObject(path=name, sha256=hashlib.sha256(data).hexdigest(), size=len(data))

    async def finalize(self, temp: TempObject, key: str) -> None:
        data = self.temps.pop(temp.path)
        self.files[key] = data

    async def read(self, key: str) -> bytes:
        if key in self.missing_keys:
            raise FileNotFoundError(key)
        return self.files[key]

    async def delete(self, key: str) -> None:
        self.files.pop(key, None)

    async def delete_temp(self, temp_name: str) -> None:
        self.temps.pop(temp_name, None)

    async def exists(self, key: str) -> bool:
        return key in self.files

    async def iter_entries(self) -> list[StoreEntry]:
        clock = FakeClock()
        return [
            StoreEntry(key=key, mtime=clock.now(), size=len(data))
            for key, data in self.files.items()
        ]

    async def iter_temp_entries(self) -> list[StoreEntry]:
        clock = FakeClock()
        return [
            StoreEntry(key=key, mtime=clock.now(), size=len(data))
            for key, data in self.temps.items()
        ]


def build(**overrides):
    clock = FakeClock()
    db = FakeDB()
    repo = FakeArtifactRepo()
    service = ArtifactService(
        artifacts=overrides.get("repo", repo),
        projects=overrides.get("projects", FakeProjectRepo()),
        idempotency=overrides.get("idempotency", FakeIdempotencyRepo()),
        store=overrides.get("store", FakeStore()),
        clock=clock,
        db=db,
    )
    return service, repo, clock, db


def upload(service, **kwargs):
    params = dict(
        owner_id=OWNER,
        filename="报告.txt",
        data=b"content-a",
        mime="text/plain",
        project_id=PROJECT,
        idempotency_key="key-1",
    )
    params.update(kwargs)
    return asyncio.run(service.upload(**params))


class TestUpload:
    def test_happy_path(self):
        service, repo, clock, db = build()
        result = upload(service)
        assert result.status_code == 201
        assert len(repo.records) == 1
        record = next(iter(repo.records.values()))
        assert record.filename == "报告.txt"
        assert record.sha256 == hashlib.sha256(b"content-a").hexdigest()
        assert db.commits == 1

    def test_same_name_different_content_two_versions(self):
        service, repo, _, _ = build()
        first = upload(service, data=b"version-1")
        second = upload(service, data=b"version-2", idempotency_key="key-2")
        assert first.response["sha256"] != second.response["sha256"]
        assert len(repo.records) == 2
        keys = {record.object_key for record in repo.records.values()}
        names = {record.filename for record in repo.records.values()}
        assert len(keys) == 2 and len(names) == 1

    def test_idempotent_replay_same_content(self):
        service, repo, _, _ = build()
        first = upload(service)
        replay = upload(service)
        assert replay.response == first.response
        assert len(repo.records) == 1

    def test_idempotent_conflict_different_content(self):
        service, _, _, _ = build()
        upload(service)
        try:
            upload(service, data=b"different")
        except ArtifactError as exc:
            assert exc.status == 409 and exc.code == "IDEMPOTENCY_CONFLICT"
        else:
            raise AssertionError("应当抛出 409")

    def test_oversize_413(self):
        service, _, _, _ = build()
        try:
            upload(service, data=b"x" * (MAX_UPLOAD_BYTES + 1))
        except ArtifactError as exc:
            assert exc.status == 413 and exc.code == "UPLOAD_TOO_LARGE"
        else:
            raise AssertionError("应当抛出 413")

    def test_path_traversal_filename_422(self):
        service, _, _, _ = build()
        try:
            upload(service, filename="../../etc/passwd")
        except ArtifactError as exc:
            assert exc.status == 422
        else:
            raise AssertionError("应当抛出 422")

    def test_cross_project_access_404(self):
        service, _, _, _ = build()
        try:
            upload(service, project_id="not-mine")
        except ArtifactError as exc:
            assert exc.status == 404 and exc.code == "PROJECT_NOT_FOUND"
        else:
            raise AssertionError("应当抛出 404")

    def test_registration_failure_leaves_orphan(self):
        repo = FakeArtifactRepo()
        repo.fail_add = True
        store = FakeStore()
        service, _, _, db = build(repo=repo, store=store)
        with pytest.raises(RuntimeError):
            upload(service)
        # 文件已移动到正式区但未登记 → 孤立文件；事务回滚
        assert len(store.files) == 1
        assert len(repo.records) == 0
        assert db.rollbacks == 0  # 异常直接上抛，回滚由调用方/会话负责


class TestDownload:
    def test_download_by_owner(self):
        service, repo, _, _ = build()
        result = upload(service)
        download = asyncio.run(service.download(OWNER, result.response["id"]))
        assert download.data == b"content-a"

    def test_download_cross_owner_404(self):
        service, _, _, _ = build()
        result = upload(service)
        try:
            asyncio.run(service.download(OTHER, result.response["id"]))
        except ArtifactError as exc:
            assert exc.status == 404
        else:
            raise AssertionError("应当抛出 404")

    def test_download_missing_file_500(self):
        store = FakeStore()
        service, repo, _, _ = build(store=store)
        result = upload(service)
        record = repo.records[result.response["id"]]
        store.missing_keys.add(record.object_key)
        try:
            asyncio.run(service.download(OWNER, result.response["id"]))
        except ArtifactError as exc:
            assert exc.status == 500 and exc.code == "ARTIFACT_FILE_MISSING"
        else:
            raise AssertionError("应当抛出 500")


class TestExport:
    def test_export_verified(self):
        service, _, _, _ = build()
        upload(service, filename="a.txt", data=b"a", idempotency_key="k1")
        upload(service, filename="b.txt", data=b"b", idempotency_key="k2")
        manifest = asyncio.run(service.export_project(OWNER, PROJECT))
        assert manifest["hash_verified"] is True
        assert len(manifest["artifacts"]) == 2
        # 清单不含 object_key 与 owner_id
        assert all("object_key" not in item for item in manifest["artifacts"])
        assert "owner_id" not in manifest["project"]

    def test_export_hash_mismatch(self):
        store = FakeStore()
        service, repo, _, _ = build(store=store)
        result = upload(service)
        record = repo.records[result.response["id"]]
        store.files[record.object_key] = b"tampered"
        try:
            asyncio.run(service.export_project(OWNER, PROJECT))
        except ArtifactError as exc:
            assert exc.status == 500 and exc.code == "EXPORT_HASH_MISMATCH"
        else:
            raise AssertionError("应当抛出 500")


class TestReclaim:
    def test_reclaim_keeps_registered_and_removes_orphan(self):
        store = FakeStore()
        service, repo, clock, _ = build(store=store)
        upload(service, idempotency_key="k1")
        registered_key = next(iter(repo.records.values())).object_key
        # 人为放置一个超过宽限期的孤立文件
        store.files["ffffffffffffffffffffffffffffffff"] = b"orphan"
        entries = asyncio.run(service.reclaim_orphans(grace_seconds=3600))
        # FakeClock 未前进，mtime=当前时间，未过宽限期 → 不删除
        assert entries.removed_final == []
        assert registered_key in store.files
        clock.advance(hours=2)
        entries = asyncio.run(service.reclaim_orphans(grace_seconds=3600))
        assert "ffffffffffffffffffffffffffffffff" in entries.removed_final
        assert registered_key in store.files  # 已登记文件不受影响

    def test_reclaim_removes_stale_temp(self):
        store = FakeStore()
        service, _, clock, _ = build(store=store)
        asyncio.run(store.write_temp(b"stale"))
        clock.advance(hours=2)
        entries = asyncio.run(service.reclaim_orphans(grace_seconds=3600))
        assert len(entries.removed_temp) == 1
