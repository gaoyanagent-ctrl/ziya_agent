"""项目与成果路由（M10 / W10 / 契约 Atlas-02 §6）。

POST   /api/v1/uploads                        上传（multipart；必须 Idempotency-Key；
                                              超限 413；文件名仅作展示）
GET    /api/v1/artifacts/{id}/download         鉴权下载（附件响应；禁止直接映射文件卷）
GET    /api/v1/projects/{id}/artifacts         项目成果清单（按上传顺序）
GET    /api/v1/projects/{id}/export            项目导出清单（含哈希校验；无副作用）
"""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Header, Response, UploadFile

from apps.api.deps import RequestScope, csrf_guard, current_session, get_scope
from apps.api.errors import ApiError
from atlas.application.artifact import UPLOAD_LIMIT_BYTES, ArtifactError
from atlas.ports.auth import SessionRecord

router = APIRouter(tags=["artifacts"])


def _map_error(exc: ArtifactError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message, retryable=exc.retryable, details=exc.details)


@router.post("/api/v1/uploads", status_code=201)
async def upload(
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    file: UploadFile = File(...),
    project_id: Annotated[str | None, Form()] = None,
    task_id: Annotated[str | None, Form()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    if not idempotency_key or not idempotency_key.strip():
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "上传必须携带 Idempotency-Key 头")
    # 只读取到上限+1 字节即可判定超限，避免超大请求占满内存
    data = await file.read(UPLOAD_LIMIT_BYTES + 1)
    try:
        result = await scope.artifacts.upload(
            owner_id=record.user_id,
            filename=file.filename or "",
            data=data,
            mime=file.content_type or "application/octet-stream",
            project_id=project_id,
            task_id=task_id,
            idempotency_key=idempotency_key.strip(),
        )
    except ArtifactError as exc:
        raise _map_error(exc) from exc
    return result.response


@router.get("/api/v1/artifacts/{artifact_id}/download")
async def download(
    artifact_id: str,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> Response:
    try:
        result = await scope.artifacts.download(record.user_id, artifact_id)
    except ArtifactError as exc:
        raise _map_error(exc) from exc
    rec = result.record
    # 附件响应 + 禁缓存 + 防 MIME 嗅探；文件名走 RFC 5987，object_key 不出现在响应中
    disposition = f"attachment; filename=\"artifact\"; filename*=UTF-8''{quote(rec.filename)}"
    return Response(
        content=result.data,
        media_type=rec.mime,
        headers={
            "Content-Disposition": disposition,
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/v1/projects/{project_id}/artifacts")
async def list_project_artifacts(
    project_id: str,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        records = await scope.artifacts.list_for_project(record.user_id, project_id)
    except ArtifactError as exc:
        raise _map_error(exc) from exc
    return {
        "items": [
            {
                "id": r.id,
                "task_id": r.task_id,
                "filename": r.filename,
                "mime": r.mime,
                "sha256": r.sha256,
                "size": r.size,
                "created_at": r.created_at.isoformat(),
            }
            for r in records
        ],
        "next_cursor": None,
    }


@router.get("/api/v1/projects/{project_id}/export")
async def export_project(
    project_id: str,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        return await scope.artifacts.export_project(record.user_id, project_id)
    except ArtifactError as exc:
        raise _map_error(exc) from exc
