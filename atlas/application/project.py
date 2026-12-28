"""项目用例（M10 / W10）：建立项目、列表与进度摘要。

契约（Atlas-02 §6）：POST /projects 为副作用 POST，必须 Idempotency-Key；
(owner_id, name) 唯一（ADR-0002 第 3 条，W10 落地），重名 409。
事务纪律：本服务负责 commit/rollback；仓储只 add/flush。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from atlas.application.task import IDEMPOTENCY_RETENTION, request_hash
from atlas.ports.artifact import ArtifactRepository
from atlas.ports.auth import Clock
from atlas.ports.task import (
    IdempotencyRecord,
    IdempotencyRepository,
    ProjectRecord,
    ProjectRepository,
    TaskRepository,
)

ROUTE_CREATE_PROJECT = "POST /projects"
MAX_PROJECT_NAME_LENGTH = 100
PRIVACIES = ("private", "public")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class ProjectError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int = 400,
        retryable: bool = False,
        details: dict | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable
        self.details = details or {}


@dataclass(frozen=True)
class ProjectResult:
    status_code: int
    response: dict


class ProjectService:
    def __init__(
        self,
        *,
        projects: ProjectRepository,
        artifacts: ArtifactRepository,
        tasks: TaskRepository,
        idempotency: IdempotencyRepository,
        clock: Clock,
        db: Session,
    ):
        self._projects = projects
        self._artifacts = artifacts
        self._tasks = tasks
        self._idempotency = idempotency
        self._clock = clock
        self._db = db

    async def create(
        self, *, owner_id: str, name: str, privacy: str, idempotency_key: str
    ) -> ProjectResult:
        name = (name or "").strip()
        if not name or len(name) > MAX_PROJECT_NAME_LENGTH or _CONTROL_CHARS.search(name):
            raise ProjectError(
                "VALIDATION_ERROR",
                f"项目名须为 1–{MAX_PROJECT_NAME_LENGTH} 字符且不含控制字符",
                status=422,
            )
        if privacy not in PRIVACIES:
            raise ProjectError("VALIDATION_ERROR", "privacy 仅支持 private/public", status=422)

        digest = request_hash({"name": name, "privacy": privacy})
        existing = await self._idempotency.get(owner_id, ROUTE_CREATE_PROJECT, idempotency_key)
        if existing is not None:
            if existing.request_hash == digest:
                return ProjectResult(existing.status_code, existing.response)
            raise ProjectError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", status=409)

        now = self._clock.now()
        record = ProjectRecord(
            id=str(uuid.uuid4()),
            owner_id=owner_id,
            name=name,
            privacy=privacy,
            created_at=now,
            updated_at=now,
        )
        try:
            await self._projects.add(record)
        except IntegrityError:
            # (owner_id, name) 唯一约束冲突：保存点已隔离，回滚本次事务
            self._db.rollback()
            raise ProjectError("PROJECT_NAME_EXISTS", "同名项目已存在", status=409) from None

        response = self._summary_response(record, await self._counts(project_id=record.id))
        inserted = await self._idempotency.insert(
            IdempotencyRecord(
                owner_id=owner_id,
                route=ROUTE_CREATE_PROJECT,
                key=idempotency_key,
                request_hash=digest,
                status_code=201,
                response=response,
                expires_at=now + IDEMPOTENCY_RETENTION,
            )
        )
        if not inserted:
            self._db.rollback()
            existing = await self._idempotency.get(owner_id, ROUTE_CREATE_PROJECT, idempotency_key)
            if existing is not None and existing.request_hash == digest:
                return ProjectResult(existing.status_code, existing.response)
            raise ProjectError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", status=409)
        self._db.commit()
        return ProjectResult(201, response)

    async def list_for_owner(self, owner_id: str) -> list[dict]:
        records = await self._projects.list_for_owner(owner_id)
        return [self._summary_response(record, await self._counts(record.id)) for record in records]

    async def get(self, owner_id: str, project_id: str) -> dict:
        record = await self._projects.get_for_owner(project_id, owner_id)
        if record is None:
            raise ProjectError("PROJECT_NOT_FOUND", "项目不存在或不可见", status=404)
        return self._summary_response(record, await self._counts(project_id))

    async def _counts(self, project_id: str) -> tuple[int, int]:
        return (
            await self._artifacts.count_for_project(project_id),
            await self._tasks.count_for_project(project_id),
        )

    def _summary_response(self, record: ProjectRecord, counts: tuple[int, int]) -> dict:
        artifact_count, task_count = counts
        return {
            "id": record.id,
            "name": record.name,
            "privacy": record.privacy,
            "created_at": record.created_at.isoformat(),
            "updated_at": record.updated_at.isoformat(),
            "progress": {
                "artifact_count": artifact_count,
                "task_count": task_count,
            },
        }
