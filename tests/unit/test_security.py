"""单元测试：Cookie / CSRF / 同源辅助。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import Response

from apps.api.security import (
    clear_session_cookies,
    csrf_token_matches,
    is_same_origin,
    set_session_cookies,
)
from atlas.domain.auth import CSRF_COOKIE, CSRF_HEADER, SESSION_COOKIE, token_digest


def _request(
    headers: dict[str, str] | None = None, cookies: dict[str, str] | None = None
) -> Request:
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    cookie_value = "; ".join(f"{k}={v}" for k, v in (cookies or {}).items())
    if cookie_value:
        raw_headers.append((b"cookie", cookie_value.encode()))
    scope = {
        "type": "http",
        "method": "DELETE",
        "path": "/api/v1/sessions/x",
        "headers": raw_headers,
        "query_string": b"",
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    return Request(scope)  # type: ignore[arg-type]


def test_csrf_matches_only_bound_token() -> None:
    csrf_hash = token_digest("session-bound-token")
    request = _request({CSRF_HEADER: "session-bound-token"})
    assert csrf_token_matches(request, csrf_hash)
    # 头缺失
    assert not csrf_token_matches(_request(), csrf_hash)
    # 头与摘要不符
    assert not csrf_token_matches(_request({CSRF_HEADER: "attacker-token"}), csrf_hash)


def test_same_origin_check() -> None:
    public = "http://localhost:8080"
    assert is_same_origin(_request({"Origin": "http://localhost:8080"}), public)
    assert is_same_origin(_request({"Origin": "http://localhost:8080/"}), public)
    assert not is_same_origin(_request({"Origin": "http://evil.example"}), public)
    # 无 Origin（非浏览器客户端）：交由 CSRF 头校验
    assert is_same_origin(_request(), public)


def test_set_session_cookie_flags() -> None:
    response = Response()
    set_session_cookies(
        response,
        session_token="s",
        csrf_token="c",
        public_origin="https://atlas.example",
        max_age_seconds=3600,
    )
    cookies = response.headers.getlist("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith(f"{SESSION_COOKIE}="))
    csrf_cookie = next(c for c in cookies if c.startswith(f"{CSRF_COOKIE}="))
    # 会话 Cookie：HttpOnly + Secure + SameSite=Lax
    assert "HttpOnly" in session_cookie
    assert "Secure" in session_cookie
    assert "samesite=lax" in session_cookie.lower()
    # CSRF Cookie 需可被前端 JS 读取（放入请求头），但仍 SameSite=Lax
    assert "HttpOnly" not in csrf_cookie
    assert "samesite=lax" in csrf_cookie.lower()


def test_set_session_cookie_insecure_origin_no_secure_flag() -> None:
    response = Response()
    set_session_cookies(
        response,
        session_token="s",
        csrf_token="c",
        public_origin="http://x",
        max_age_seconds=60,
    )
    cookies = response.headers.getlist("set-cookie")
    assert all("Secure" not in c for c in cookies)


def test_clear_session_cookies() -> None:
    response = Response()
    clear_session_cookies(response)
    cookies = response.headers.getlist("set-cookie")
    assert any(c.startswith(f"{SESSION_COOKIE}=") for c in cookies)
    assert any(c.startswith(f"{CSRF_COOKIE}=") for c in cookies)
