"""AT01 集成测试：身份与设备（真实 PostgreSQL）。

覆盖 Atlas-03 W01 验收：
- A、B 两个"浏览器"（独立 TestClient = 独立 Cookie jar）登录
- A 撤销 B 后，B 读受保护资源返回 401，A 正常
- 匿名读取 401；错误 CSRF 403；过期令牌 401
- 日志中无口令明文

说明：AT01 中"B 再读任务和事件"与"事件流最迟一个心跳内关闭"依赖
W02 的任务/事件端点，本工单以受保护资源（会话列表/健康检查）替代验证
会话失效语义；事件流心跳重校验在 AT02 完整覆盖（验收记录中如实标注）。
"""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD

pytestmark = pytest.mark.integration


def _login(client: TestClient, device: str) -> dict:
    response = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": device},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_at01_login_sets_cookie_and_returns_csrf(client: TestClient) -> None:
    data = _login(client, "browser-a")
    assert data["session"]["device"] == "browser-a"
    assert data["csrf_token"]
    assert data["user"]["login"] == ADMIN_LOGIN
    cookies = client.cookies
    assert "atlas_session" in cookies
    assert "atlas_csrf" in cookies


def test_at01_two_devices_a_revokes_b(client: TestClient, app) -> None:
    # A、B 两个独立客户端（独立 Cookie jar）
    client_a = TestClient(app)
    client_b = TestClient(app)
    data_a = _login(client_a, "browser-a")
    data_b = _login(client_b, "browser-b")

    # 双方都能读受保护资源
    assert client_a.get("/api/v1/sessions").status_code == 200
    assert client_b.get("/api/v1/sessions").status_code == 200
    # A 看到两个会话，且当前会话被标记
    listing = client_a.get("/api/v1/sessions").json()
    assert len(listing) == 2
    current = [item for item in listing if item["current"]]
    assert len(current) == 1
    assert current[0]["id"] == data_a["session"]["id"]

    # A 撤销 B 的会话（带 A 自己的 CSRF 头）
    revoke = client_a.delete(
        f"/api/v1/sessions/{data_b['session']['id']}",
        headers={"x-csrf-token": data_a["csrf_token"]},
    )
    assert revoke.status_code == 204

    # B 失效：读受保护资源 401
    assert client_b.get("/api/v1/sessions").status_code == 401
    assert client_b.get("/api/v1/health").status_code == 401
    # A 正常
    assert client_a.get("/api/v1/sessions").status_code == 200

    # 重复撤销（幂等）仍 204
    again = client_a.delete(
        f"/api/v1/sessions/{data_b['session']['id']}",
        headers={"x-csrf-token": data_a["csrf_token"]},
    )
    assert again.status_code == 204


def test_at01_anonymous_read_rejected(client: TestClient) -> None:
    assert client.get("/api/v1/sessions").status_code == 401
    assert client.get("/api/v1/health").status_code == 401
    body = client.get("/api/v1/sessions").json()
    assert body["code"] == "UNAUTHENTICATED"
    assert body["trace_id"]


def test_at01_wrong_csrf_rejected(client: TestClient) -> None:
    data = _login(client, "browser-a")
    session_id = data["session"]["id"]

    # 缺失 CSRF 头
    missing = client.delete(f"/api/v1/sessions/{session_id}")
    assert missing.status_code == 403
    assert missing.json()["code"] == "CSRF_FAILED"

    # 错误 CSRF 值
    wrong = client.delete(
        f"/api/v1/sessions/{session_id}",
        headers={"x-csrf-token": "attacker-controlled-token"},
    )
    assert wrong.status_code == 403

    # 会话仍然有效（未被撤销）
    assert client.get("/api/v1/sessions").status_code == 200


def test_at01_cross_origin_write_rejected(client: TestClient) -> None:
    data = _login(client, "browser-a")
    session_id = data["session"]["id"]
    cross = client.delete(
        f"/api/v1/sessions/{session_id}",
        headers={
            "x-csrf-token": data["csrf_token"],
            "Origin": "http://evil.example",
        },
    )
    assert cross.status_code == 403
    assert cross.json()["code"] == "ORIGIN_MISMATCH"


def test_at01_expired_token_rejected(client: TestClient, engine: Engine) -> None:
    _login(client, "browser-a")
    # 直接把会话改为已过期（绝对过期），模拟时间流逝
    with engine.begin() as conn:
        conn.execute(text("UPDATE app.sessions SET expires_at = now() - interval '1 hour'"))
    assert client.get("/api/v1/sessions").status_code == 401


def test_at01_idle_expired_token_rejected(client: TestClient, engine: Engine) -> None:
    _login(client, "browser-a")
    with engine.begin() as conn:
        conn.execute(text("UPDATE app.sessions SET last_seen_at = now() - interval '25 hours'"))
    assert client.get("/api/v1/sessions").status_code == 401


def test_at01_login_rate_limited(client: TestClient) -> None:
    # 连续 5 次失败后限速
    for _ in range(5):
        response = client.post(
            "/api/v1/sessions",
            json={"login": ADMIN_LOGIN, "password": "wrong-password", "device": "d"},
        )
        assert response.status_code == 401
    blocked = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": "d"},
    )
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "RATE_LIMITED"
    assert blocked.json()["retryable"] is True


def test_at01_logout_clears_cookies(client: TestClient) -> None:
    data = _login(client, "browser-a")
    logout = client.delete(
        f"/api/v1/sessions/{data['session']['id']}",
        headers={"x-csrf-token": data["csrf_token"]},
    )
    assert logout.status_code == 204
    # 注销后本地 Cookie 被清除，后续请求 401
    assert "atlas_session" not in client.cookies
    assert client.get("/api/v1/sessions").status_code == 401


def test_at01_no_password_in_logs(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    marker = "Sup3r-S3cret-Passw0rd-xyz"
    with caplog.at_level(logging.INFO, logger="atlas"):
        # 失败登录（错误密码）
        client.post(
            "/api/v1/sessions",
            json={"login": ADMIN_LOGIN, "password": marker, "device": "d"},
        )
        # 成功登录
        _login(client, "browser-a")
    logged = caplog.text
    assert marker not in logged
    assert ADMIN_PASSWORD not in logged
    # 也不得出现令牌明文
    data = _login(client, "browser-b")
    assert data["csrf_token"] not in caplog.text


def test_at01_probes(client: TestClient) -> None:
    assert client.get("/livez").status_code == 200
    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
    assert ready.json()["schema_version"]
