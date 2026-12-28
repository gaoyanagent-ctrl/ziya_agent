"""集成测试：SPA 挂载（W12 骨架）。前端构建产物缺失时跳过。

验证：根路径返回 index.html；客户端路由回退；api/ 前缀保持契约 JSON 404。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

WEB_DIST = Path(__file__).resolve().parents[2] / "apps" / "web" / "dist"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not (WEB_DIST / "index.html").exists(),
        reason="前端构建产物不存在（apps/web 下 npm run build）",
    ),
]


def test_spa_root_serves_index(client: TestClient):
    response = client.get("/")
    assert response.status_code == 200
    assert "Atlas" in response.text


def test_spa_client_route_falls_back_to_index(client: TestClient):
    response = client.get("/tasks/some-task-id")
    assert response.status_code == 200
    assert 'id="root"' in response.text


def test_api_unknown_path_still_json_404(client: TestClient):
    response = client.get("/api/v1/nonexistent")
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "NOT_FOUND"
