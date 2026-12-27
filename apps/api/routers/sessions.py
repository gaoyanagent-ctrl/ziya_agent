"""会话路由（M01 / 契约 Atlas-02 §6）。

POST /api/v1/sessions        登录：设置会话 Cookie，返回 CSRF 与会话信息
GET  /api/v1/sessions        设备（会话）列表，标记当前会话
DELETE /api/v1/sessions/{id} 撤销指定设备会话（注销当前会话时清除 Cookie），204
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field

from apps.api.deps import RequestScope, client_ip, csrf_guard, current_session, get_scope
from apps.api.errors import ApiError
from apps.api.security import is_same_origin, set_session_cookies
from atlas.application.auth import AuthError
from atlas.domain.auth import CSRF_COOKIE, SESSION_COOKIE
from atlas.ports.auth import SessionRecord

router = APIRouter(prefix="/api/v1/sessions", tags=["sessions"])


class LoginRequest(BaseModel):
    login: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    device: str = Field(default="", max_length=128)


class SessionInfo(BaseModel):
    id: str
    device: str
    created_at: str
    last_seen_at: str
    expires_at: str
    current: bool = False


class LoginResponse(BaseModel):
    session: SessionInfo
    csrf_token: str
    user: dict


def _session_info(record: SessionRecord, *, current_id: str | None = None) -> SessionInfo:
    return SessionInfo(
        id=record.id,
        device=record.device,
        created_at=record.created_at.isoformat(),
        last_seen_at=record.last_seen_at.isoformat(),
        expires_at=record.expires_at.isoformat(),
        current=(current_id is not None and record.id == current_id),
    )


def _map_auth_error(exc: AuthError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message, retryable=exc.retryable, details=exc.details)


@router.post("", response_model=LoginResponse, status_code=200)
async def create_session(
    body: LoginRequest,
    request: Request,
    response: Response,
    scope: RequestScope = Depends(get_scope),
) -> LoginResponse:
    # 登录是唯一不要求 CSRF 的写请求（此时尚无会话）；仍做同源检查
    if not is_same_origin(request, scope.settings.public_origin):
        raise ApiError(403, "ORIGIN_MISMATCH", "跨源请求被拒绝")
    device = body.device.strip() or (request.headers.get("user-agent", "")[:128])
    try:
        result = await scope.auth.login(
            login=body.login,
            password=body.password,
            device=device,
            source_ip=client_ip(request),
            trace_id=scope.trace_id,
        )
    except AuthError as exc:
        raise _map_auth_error(exc) from exc

    user = await scope.auth.get_user(result.session.user_id)
    set_session_cookies(
        response,
        session_token=result.session_token,
        csrf_token=result.csrf_token,
        public_origin=scope.settings.public_origin,
        max_age_seconds=scope.settings.session_absolute_seconds,
    )
    return LoginResponse(
        session=_session_info(result.session),
        csrf_token=result.csrf_token,
        user={"id": user.id, "login": user.login} if user else {},
    )


@router.get("", response_model=list[SessionInfo])
async def list_sessions(
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> list[SessionInfo]:
    records = await scope.auth.list_sessions(record.user_id)
    return [_session_info(item, current_id=record.id) for item in records]


@router.delete("/{session_id}", status_code=204)
async def revoke_session(
    session_id: str,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
) -> Response:
    try:
        await scope.auth.revoke(
            user_id=record.user_id, session_id=session_id, trace_id=scope.trace_id
        )
    except AuthError as exc:
        raise _map_auth_error(exc) from exc
    result = Response(status_code=204)
    if session_id == record.id:
        # 注销当前会话：立即清除客户端 Cookie
        result.delete_cookie(SESSION_COOKIE, path="/")
        result.delete_cookie(CSRF_COOKIE, path="/")
    return result
