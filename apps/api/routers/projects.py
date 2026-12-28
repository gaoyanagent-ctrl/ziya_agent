"""项目路由（M10 / W10 / 契约 Atlas-02 §6）。

POST   /api/v1/projects    建立项目（必须 Idempotency-Key；重名 409）
GET    /api/v1/projects    项目列表（含进度摘要）
GET    /api/v1/projects/{id} 项目详情与进度摘要
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict

from apps.api.deps import RequestScope, csrf_guard, current_session, get_scope
from apps.api.errors import ApiError
from atlas.application.project import ProjectError
from atlas.ports.auth import SessionRecord

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


class CreateProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    privacy: Literal["private", "public"] = "private"


def _map_error(exc: ProjectError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message, retryable=exc.retryable, details=exc.details)


@router.post("", status_code=201)
async def create_project(
    body: CreateProjectRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    if not idempotency_key or not idempotency_key.strip():
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "建立项目必须携带 Idempotency-Key 头")
    try:
        result = await scope.projects.create(
            owner_id=record.user_id,
            name=body.name,
            privacy=body.privacy,
            idempotency_key=idempotency_key.strip(),
        )
    except ProjectError as exc:
        raise _map_error(exc) from exc
    return result.response


@router.get("")
async def list_projects(
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        items = await scope.projects.list_for_owner(record.user_id)
    except ProjectError as exc:
        raise _map_error(exc) from exc
    return {"items": items, "next_cursor": None}


@router.get("/{project_id}")
async def get_project(
    project_id: str,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        return await scope.projects.get(record.user_id, project_id)
    except ProjectError as exc:
        raise _map_error(exc) from exc
