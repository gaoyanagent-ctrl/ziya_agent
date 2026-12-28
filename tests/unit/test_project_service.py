"""项目用例单元测试（M10 / W10）：内存 fake。"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy.exc import IntegrityError

from atlas.application.project import ProjectError, ProjectService
from atlas.ports.task import ProjectRecord
from tests.unit.fakes import FakeClock

OWNER = "owner-1"


class FakeDB:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class FakeProjectsRepo:
    def __init__(self, fail_unique: bool = False):
        self.records: dict[str, ProjectRecord] = {}
        self.fail_unique = fail_unique

    async def get_for_owner(self, project_id: str, owner_id: str):
        record = self.records.get(project_id)
        return record if record and record.owner_id == owner_id else None

    async def ensure_default(self, owner_id: str):
        raise NotImplementedError

    async def add(self, project: ProjectRecord) -> None:
        if self.fail_unique:
            raise IntegrityError("INSERT", {}, Exception("unique violation"))
        exists = any(
            existing.owner_id == project.owner_id and existing.name == project.name
            for existing in self.records.values()
        )
        if exists:
            raise IntegrityError("INSERT", {}, Exception("unique violation"))
        self.records[project.id] = project

    async def list_for_owner(self, owner_id: str):
        return [r for r in self.records.values() if r.owner_id == owner_id]


class FakeCountsRepo:
    async def count_for_project(self, project_id: str) -> int:
        return 0


class FakeIdempotencyRepo:
    def __init__(self):
        self.records: dict[tuple[str, str, str], object] = {}

    async def get(self, owner_id: str, route: str, key: str):
        return self.records.get((owner_id, route, key))

    async def insert(self, record) -> bool:
        slot = (record.owner_id, record.route, record.key)
        if slot in self.records:
            return False
        self.records[slot] = record
        return True


def build(fail_unique: bool = False):
    db = FakeDB()
    repo = FakeProjectsRepo(fail_unique=fail_unique)
    service = ProjectService(
        projects=repo,
        artifacts=FakeCountsRepo(),
        tasks=FakeCountsRepo(),
        idempotency=FakeIdempotencyRepo(),
        clock=FakeClock(),
        db=db,
    )
    return service, repo, db


def create(service, **kwargs):
    params = dict(owner_id=OWNER, name="维修项目", privacy="private", idempotency_key="k1")
    params.update(kwargs)
    return asyncio.run(service.create(**params))


class TestProjectCreate:
    def test_happy_path(self):
        service, repo, db = build()
        result = create(service)
        assert result.status_code == 201
        assert result.response["name"] == "维修项目"
        assert result.response["progress"] == {"artifact_count": 0, "task_count": 0}
        assert len(repo.records) == 1
        assert db.commits == 1

    def test_duplicate_name_409(self):
        service, _, db = build()
        create(service)
        try:
            create(service, idempotency_key="k2")
        except ProjectError as exc:
            assert exc.status == 409 and exc.code == "PROJECT_NAME_EXISTS"
        else:
            raise AssertionError("应当抛出 409")

    def test_idempotent_replay(self):
        service, repo, _ = build()
        first = create(service)
        replay = create(service)
        assert replay.response == first.response
        assert len(repo.records) == 1

    def test_idempotent_conflict(self):
        service, _, _ = build()
        create(service)
        try:
            create(service, name="另一个名字")
        except ProjectError as exc:
            assert exc.status == 409 and exc.code == "IDEMPOTENCY_CONFLICT"
        else:
            raise AssertionError("应当抛出 409")

    @pytest.mark.parametrize("bad_name", ["", "   ", "x" * 101, "bad\x01name"])
    def test_invalid_name_422(self, bad_name):
        service, _, _ = build()
        try:
            create(service, name=bad_name)
        except ProjectError as exc:
            assert exc.status == 422
        else:
            raise AssertionError("应当抛出 422")

    def test_invalid_privacy_422(self):
        service, _, _ = build()
        try:
            create(service, privacy="secret")
        except ProjectError as exc:
            assert exc.status == 422
        else:
            raise AssertionError("应当抛出 422")

    def test_list_and_get(self):
        service, repo, _ = build()
        result = create(service)
        items = asyncio.run(service.list_for_owner(OWNER))
        assert len(items) == 1
        detail = asyncio.run(service.get(OWNER, result.response["id"]))
        assert detail["id"] == result.response["id"]
        with pytest.raises(ProjectError) as exc_info:
            asyncio.run(service.get("other-owner", result.response["id"]))
        assert exc_info.value.status == 404
