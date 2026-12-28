"""调度计划路由（M11 / W11 契约）。

POST   /api/v1/schedules        创建计划（CSRF + 必须 Idempotency-Key；默认晨报模板）
GET    /api/v1/schedules        计划列表（含未来 3 次触发预览）
GET    /api/v1/schedules/{id}   计划详情
PATCH  /api/v1/schedules/{id}   更新（暂停/恢复、cron/时区/模板；恢复时重算 next_at）
DELETE /api/v1/schedules/{id}   删除
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict

from apps.api.deps import RequestScope, csrf_guard, current_session, get_scope
from apps.api.errors import ApiError
from atlas.domain.scheduling import ScheduleError
from atlas.ports.auth import SessionRecord

router = APIRouter(prefix="/api/v1/schedules", tags=["schedules"])


class CreateScheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    name: str
    cron_expr: str
    timezone: str
    workflow_template: dict | None = None
    catchup_policy: Literal["catchup_latest", "skip"] = "catchup_latest"


class UpdateScheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    cron_expr: str | None = None
    timezone: str | None = None
    workflow_template: dict | None = None
    catchup_policy: Literal["catchup_latest", "skip"] | None = None
    enabled: bool | None = None


def _map_error(exc: ScheduleError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message)


@router.post("", status_code=201)
async def create_schedule(
    body: CreateScheduleRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    if not idempotency_key or not idempotency_key.strip():
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "创建计划必须携带 Idempotency-Key 头")
    try:
        return await scope.schedules.create(
            owner_id=record.user_id,
            project_id=body.project_id,
            name=body.name,
            cron_expr=body.cron_expr,
            timezone=body.timezone,
            workflow_template=body.workflow_template,
            catchup_policy=body.catchup_policy,
            idempotency_key=idempotency_key.strip(),
        )
    except ScheduleError as exc:
        raise _map_error(exc) from exc


@router.get("")
async def list_schedules(
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        items = await scope.schedules.list_for_owner(record.user_id)
    except ScheduleError as exc:
        raise _map_error(exc) from exc
    return {"items": items}


@router.get("/{schedule_id}")
async def get_schedule(
    schedule_id: str,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        return await scope.schedules.get(record.user_id, schedule_id)
    except ScheduleError as exc:
        raise _map_error(exc) from exc


@router.patch("/{schedule_id}")
async def update_schedule(
    schedule_id: str,
    body: UpdateScheduleRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        return await scope.schedules.update(
            record.user_id,
            schedule_id,
            name=body.name,
            cron_expr=body.cron_expr,
            timezone=body.timezone,
            workflow_template=body.workflow_template,
            catchup_policy=body.catchup_policy,
            enabled=body.enabled,
        )
    except ScheduleError as exc:
        raise _map_error(exc) from exc


@router.delete("/{schedule_id}", status_code=204)
async def delete_schedule(
    schedule_id: str,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
) -> None:
    try:
        await scope.schedules.delete(record.user_id, schedule_id)
    except ScheduleError as exc:
        raise _map_error(exc) from exc
