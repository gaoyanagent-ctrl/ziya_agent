"""Cookie、CSRF 与同源校验辅助（M01）。

会话 Cookie：Secure、HttpOnly、SameSite=Lax。
CSRF：写请求要求 X-CSRF-Token 头，且其摘要必须与会话绑定的摘要一致；
浏览器请求若携带 Origin 头则必须与 PUBLIC_ORIGIN 一致（默认不跨域）。
"""

from __future__ import annotations

import hmac

from starlette.requests import Request
from starlette.responses import Response

from atlas.domain.auth import (
    CSRF_COOKIE,
    CSRF_HEADER,
    SESSION_COOKIE,
    cookie_secure,
    token_digest,
)


def set_session_cookies(
    response: Response,
    *,
    session_token: str,
    csrf_token: str,
    public_origin: str,
    max_age_seconds: int,
) -> None:
    secure = cookie_secure(public_origin)
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        max_age=max_age_seconds,
        path="/",
        httponly=True,
        secure=secure,
        samesite="lax",
    )
    # CSRF cookie 供前端 JS 读取后放入请求头（double-submit 的携带通道）；
    # 服务端仍以会话绑定的 csrf_hash 校验，单独拿到 cookie 不足以通过。
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        max_age=max_age_seconds,
        path="/",
        httponly=False,
        secure=secure,
        samesite="lax",
    )


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def read_session_token(request: Request) -> str | None:
    return request.cookies.get(SESSION_COOKIE)


def is_same_origin(request: Request, public_origin: str) -> bool:
    origin = request.headers.get("origin")
    if origin is None:
        # 非浏览器客户端（无 Origin）依赖 CSRF 头校验；浏览器写请求必带 Origin
        return True
    return origin.rstrip("/") == public_origin.rstrip("/")


def csrf_token_matches(request: Request, csrf_hash: str) -> bool:
    header_token = request.headers.get(CSRF_HEADER)
    if not header_token:
        return False
    return hmac.compare_digest(token_digest(header_token), csrf_hash)
