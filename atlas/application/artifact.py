"""项目与成果用例（M10 / W10）。

契约（Atlas-02 §4/§5/§6）：上传先临时文件后原子移动再登记；文件名仅展示，
object_key 服务端生成；下载按 artifact_id 鉴权并设附件响应；导出清单不含
密钥、运行令牌或浏览器会话；孤立文件由延迟回收作业核对（宽限期防误删）。
事务纪律：本服务负责 commit/rollback；仓储只 add/flush（与 W02 相同）。
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.orm import Session

from atlas.application.task import IDEMPOTENCY_RETENTION, request_hash
from atlas.domain.artifact import (
    MAX_UPLOAD_BYTES,
    new_object_key,
    validate_filename,
    validate_size,
)
from atlas.ports.artifact import ArtifactRecord, ArtifactRepository
from atlas.ports.auth import Clock
from atlas.ports.storage import ObjectStore
from atlas.ports.task import IdempotencyRecord, IdempotencyRepository, ProjectRepository

ROUTE_UPLOADS = "POST /uploads"
EXPORT_SCHEMA_VERSION = 1


class ArtifactError(Exception):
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
class UploadResult:
    status_code: int
    response: dict


@dataclass(frozen=True)
class DownloadResult:
    record: ArtifactRecord
    data: bytes


@dataclass(frozen=True)
class ReclaimReport:
    removed_final: list[str]
    removed_temp: list[str]


class ArtifactService:
    def __init__(
        self,
        *,
        artifacts: ArtifactRepository,
        projects: ProjectRepository,
        idempotency: IdempotencyRepository,
        store: ObjectStore,
        clock: Clock,
        db: Session,
    ):
        self._artifacts = artifacts
        self._projects = projects
        self._idempotency = idempotency
        self._store = store
        self._clock = clock
        self._db = db

    # -- 上传 --

    async def upload(
        self,
        *,
        owner_id: str,
        filename: str,
        data: bytes,
        mime: str,
        project_id: str | None = None,
        task_id: str | None = None,
        idempotency_key: str,
    ) -> UploadResult:
        if len(data) > MAX_UPLOAD_BYTES:
            # 契约：上传过大 413（Atlas-02 §6），不是 422
            raise ArtifactError(
                "UPLOAD_TOO_LARGE",
                f"上传文件超过 {MAX_UPLOAD_BYTES} 字节上限",
                status=413,
            )
        try:
            display_name = validate_filename(filename)
            validate_size(len(data))
        except ValueError as exc:
            raise ArtifactError("VALIDATION_ERROR", str(exc), status=422) from exc

        # 先核验访问权（项目归属），再读幂等记录（Atlas-02 §6）
        if project_id:
            project = await self._projects.get_for_owner(project_id, owner_id)
            if project is None:
                raise ArtifactError("PROJECT_NOT_FOUND", "项目不存在或不可见", status=404)
        else:
            project = await self._projects.ensure_default(owner_id)
        project_id = project.id

        content_digest = hashlib.sha256(data).hexdigest()
        body = {
            "project_id": project_id,
            "task_id": task_id or "",
            "filename": display_name,
            "mime": mime,
            "sha256": content_digest,
        }
        digest = request_hash(body)
        existing = await self._idempotency.get(owner_id, ROUTE_UPLOADS, idempotency_key)
        if existing is not None:
            if existing.request_hash == digest:
                return UploadResult(existing.status_code, existing.response)
            raise ArtifactError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", status=409)

        now = self._clock.now()
        # 先临时文件 + SHA-256，原子移动，最后登记（Atlas-02 §4 M10）
        temp = await self._store.write_temp(data)
        object_key = new_object_key()
        await self._store.finalize(temp, object_key)

        record = ArtifactRecord(
            id=str(uuid.uuid4()),
            owner_id=owner_id,
            project_id=project_id,
            task_id=task_id or "",
            filename=display_name,
            object_key=object_key,
            mime=mime,
            sha256=content_digest,
            size=len(data),
            created_at=now,
            updated_at=now,
        )
        await self._artifacts.add(record)
        response = self._artifact_response(record)

        idem_record = IdempotencyRecord(
            owner_id=owner_id,
            route=ROUTE_UPLOADS,
            key=idempotency_key,
            request_hash=digest,
            status_code=201,
            response=response,
            expires_at=now + IDEMPOTENCY_RETENTION,
        )
        inserted = await self._idempotency.insert(idem_record)
        if not inserted:
            # 并发竞争：同键记录已被写入。本次登记回滚，已移动文件成为孤立文件，
            # 由回收作业按宽限期清理（ADR-0003）。
            self._db.rollback()
            existing = await self._idempotency.get(owner_id, ROUTE_UPLOADS, idempotency_key)
            if existing is not None and existing.request_hash == digest:
                return UploadResult(existing.status_code, existing.response)
            raise ArtifactError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", status=409)
        self._db.commit()
        return UploadResult(201, response)

    # -- 查询与下载 --

    async def list_for_project(self, owner_id: str, project_id: str) -> list[ArtifactRecord]:
        project = await self._projects.get_for_owner(project_id, owner_id)
        if project is None:
            raise ArtifactError("PROJECT_NOT_FOUND", "项目不存在或不可见", status=404)
        return await self._artifacts.list_for_project(project_id)

    async def download(self, owner_id: str, artifact_id: str) -> DownloadResult:
        record = await self._artifacts.get_for_owner(artifact_id, owner_id)
        if record is None:
            raise ArtifactError("ARTIFACT_NOT_FOUND", "成果不存在或不可见", status=404)
        try:
            data = await self._store.read(record.object_key)
        except FileNotFoundError as exc:
            # 已登记但文件缺失：服务端存储异常，不向客户端泄露内部键
            raise ArtifactError(
                "ARTIFACT_FILE_MISSING", "成果文件缺失，请联系管理员", status=500
            ) from exc
        return DownloadResult(record=record, data=data)

    # -- 项目导出 --

    async def export_project(self, owner_id: str, project_id: str) -> dict:
        """导出项目清单并校验哈希。

        清单只含展示名、摘要与元数据；不含 object_key、密钥、运行令牌、
        浏览器会话（Atlas-02 §4 M10）。导出前逐一重算文件 SHA-256 并比对。
        """
        project = await self._projects.get_for_owner(project_id, owner_id)
        if project is None:
            raise ArtifactError("PROJECT_NOT_FOUND", "项目不存在或不可见", status=404)
        records = await self._artifacts.list_for_project(project_id)
        items: list[dict] = []
        for record in records:
            try:
                data = await self._store.read(record.object_key)
            except FileNotFoundError as exc:
                raise ArtifactError(
                    "ARTIFACT_FILE_MISSING", "成果文件缺失，无法导出", status=500
                ) from exc
            actual = hashlib.sha256(data).hexdigest()
            if actual != record.sha256:
                raise ArtifactError(
                    "EXPORT_HASH_MISMATCH", "导出校验失败：成果哈希与登记不一致", status=500
                )
            items.append(
                {
                    "id": record.id,
                    "task_id": record.task_id,
                    "filename": record.filename,
                    "mime": record.mime,
                    "sha256": record.sha256,
                    "size": record.size,
                    "created_at": record.created_at.isoformat(),
                }
            )
        return {
            "schema_version": EXPORT_SCHEMA_VERSION,
            "exported_at": self._clock.now().isoformat(),
            "project": {
                "id": project.id,
                "name": project.name,
                "privacy": project.privacy,
                "created_at": project.created_at.isoformat(),
                "updated_at": project.updated_at.isoformat(),
            },
            "artifacts": items,
            "hash_verified": True,
        }

    # -- 孤立文件回收 --

    async def reclaim_orphans(self, *, grace_seconds: int) -> ReclaimReport:
        """核对存储卷与登记清单，删除超过宽限期的孤立文件。

        只删除未登记且超过宽限期的文件；已登记文件永不被本作业触碰，
        进行中的上传（宽限期内）不受影响（AT10：清理不损坏已登记文件）。
        """
        now = self._clock.now()
        cutoff = now - timedelta(seconds=grace_seconds)
        registered = await self._artifacts.all_object_keys()
        removed_final: list[str] = []
        removed_temp: list[str] = []
        for entry in await self._store.iter_entries():
            if entry.key in registered:
                continue
            if entry.mtime <= cutoff:
                await self._store.delete(entry.key)
                removed_final.append(entry.key)
        for entry in await self._store.iter_temp_entries():
            if entry.mtime <= cutoff:
                await self._store.delete_temp(entry.key)
                removed_temp.append(entry.key)
        return ReclaimReport(removed_final=removed_final, removed_temp=removed_temp)

    def _artifact_response(self, record: ArtifactRecord) -> dict:
        return {
            "id": record.id,
            "project_id": record.project_id,
            "task_id": record.task_id,
            "filename": record.filename,
            "mime": record.mime,
            "sha256": record.sha256,
            "size": record.size,
            "created_at": record.created_at.isoformat(),
        }


# 供路由层引用的上限常量（避免多处字面量）
UPLOAD_LIMIT_BYTES = MAX_UPLOAD_BYTES
