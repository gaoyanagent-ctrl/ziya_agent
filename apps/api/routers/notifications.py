"""站内消息路由（M11 / W11 契约：任务完成/待批/失败/核查进入站内消息）。

GET  /api/v1/notifications            消息列表（可按 status 过滤）
POST /api/v1/notifications/{id}/read  标记已读（CSRF）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from apps.api.deps import RequestScope, csrf_guard, current_session, get_scope
from apps.api.errors import ApiError
from atlas.domain.scheduling import ScheduleError
from atlas.ports.auth import SessionRecord

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


def _map_error(exc: ScheduleError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message)


@router.get("")
async def list_notifications(
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
    status: str | None = None,
    limit: int = 20,
) -> dict:
    if not 1 <= limit <= 100:
        raise ApiError(422, "VALIDATION_ERROR", "limit 须为 1–100")
    try:
        items = await scope.notifications.list_for_owner(record.user_id, status=status, limit=limit)
    except ScheduleError as exc:
        raise _map_error(exc) from exc
    return {"items": items}


@router.post("/{notification_id}/read")
async def mark_notification_read(
    notification_id: str,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        return await scope.notifications.mark_read(record.user_id, notification_id)
    except ScheduleError as exc:
        raise _map_error(exc) from exc
