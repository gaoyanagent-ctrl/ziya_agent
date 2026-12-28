"""AT16 集成测试（W16 / M04 扩展）：模型配置真实联调。

对照验收口径：
- 引导种子：表空时受信 JSON（deploy/model-providers.json）导入 spark 与
  commercial-sim；密钥只出现路径（api_key_file），API 响应绝不含密钥内容；
- 供应商 CRUD：创建幂等（同键同体返回原响应；同键不同体 409）、重复 id 409、
  校验失败 422、删除被路由引用 409、先清路由后可删；
- 路由：model_id 必须 ∈ provider.models（422）；provider 不存在 404；
- effective：默认用途视图含路由偏好与供应商可用性；
- 路由日志：只读尾部 N 行，文件缺失 → 空列表；
- 鉴权与 CSRF：未登录 401、缺 CSRF 403。

真实 PostgreSQL（迁移 0011）；REST 接口口径。
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD, TEST_DB_URL

pytestmark = pytest.mark.integration


def _login(client: TestClient) -> str:
    response = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": "web"},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


@pytest.fixture()
def models_env(migrated_db: None, seeded_admin: dict[str, str], truncate_tables: None, tmp_path):
    """独立应用实例：路由日志指向临时文件（hermetic）。"""
    from apps.api.config import Settings
    from apps.api.main import create_app

    log_path = tmp_path / "routing.jsonl"
    settings = Settings(
        database_url=TEST_DB_URL,
        public_origin="http://testserver",
        log_level="WARNING",
        artifact_root=str(tmp_path / "artifacts"),
        model_routing_log_path=str(log_path),
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield {"client": client, "app": app, "csrf": _login(client), "log_path": log_path}


def _create_body(**overrides) -> dict:
    body = {
        "provider_id": "unit-test-prov",
        "kind": "cloud",
        "base_url": "https://api.example.com",
        "models": ["model-a"],
    }
    body.update(overrides)
    return body


class TestAuthAndBootstrap:
    def test_未登录拒绝(self, models_env):
        with TestClient(models_env["app"]) as fresh:
            response = fresh.get("/api/v1/models/providers")
            assert response.status_code == 401

    def test_引导种子导入受信配置(self, models_env):
        client = models_env["client"]
        response = client.get("/api/v1/models/providers")
        assert response.status_code == 200
        providers = {item["provider_id"]: item for item in response.json()["providers"]}
        assert set(providers) == {"spark", "commercial-sim"}
        spark = providers["spark"]
        assert spark["kind"] == "private_net"
        assert spark["models"] == ["emerald"]
        assert spark["api_key_file"] == "~/.codex/emerald.key"  # 只出现路径
        assert providers["commercial-sim"]["simulated"] is True

    def test_幂等引导不重复(self, models_env):
        client = models_env["client"]
        first = client.get("/api/v1/models/providers").json()["providers"]
        second = client.get("/api/v1/models/providers").json()["providers"]
        assert len(first) == len(second) == 2

    def test_缺CSRF拒绝(self, models_env):
        response = models_env["client"].post(
            "/api/v1/models/providers", json=_create_body(), headers={"Idempotency-Key": "k1"}
        )
        assert response.status_code == 403


class TestProviderCrud:
    def test_创建需要幂等键(self, models_env):
        response = models_env["client"].post(
            "/api/v1/models/providers",
            json=_create_body(),
            headers={"X-CSRF-Token": models_env["csrf"]},
        )
        assert response.status_code == 400
        assert response.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"

    def test_创建幂等与冲突(self, models_env):
        client = models_env["client"]
        headers = {"X-CSRF-Token": models_env["csrf"], "Idempotency-Key": str(uuid.uuid4())}
        first = client.post("/api/v1/models/providers", json=_create_body(), headers=headers)
        assert first.status_code == 201
        again = client.post("/api/v1/models/providers", json=_create_body(), headers=headers)
        assert again.status_code == 201
        assert again.json() == first.json()
        conflict = client.post(
            "/api/v1/models/providers",
            json=_create_body(base_url="https://other.example.com"),
            headers=headers,
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"

    def test_校验失败422(self, models_env):
        client = models_env["client"]
        headers = {"X-CSRF-Token": models_env["csrf"], "Idempotency-Key": str(uuid.uuid4())}
        response = client.post(
            "/api/v1/models/providers",
            json=_create_body(provider_id="Bad Id"),
            headers=headers,
        )
        assert response.status_code == 422

    def test_重复id409(self, models_env):
        client = models_env["client"]
        headers = {"X-CSRF-Token": models_env["csrf"], "Idempotency-Key": str(uuid.uuid4())}
        assert (
            client.post(
                "/api/v1/models/providers", json=_create_body(), headers=headers
            ).status_code
            == 201
        )
        dup = client.post(
            "/api/v1/models/providers",
            json=_create_body(),
            headers={"X-CSRF-Token": models_env["csrf"], "Idempotency-Key": str(uuid.uuid4())},
        )
        assert dup.status_code == 409
        assert dup.json()["code"] == "PROVIDER_EXISTS"

    def test_更新与404(self, models_env):
        client = models_env["client"]
        headers = {"X-CSRF-Token": models_env["csrf"], "Idempotency-Key": str(uuid.uuid4())}
        client.post("/api/v1/models/providers", json=_create_body(), headers=headers)
        patch = client.patch(
            "/api/v1/models/providers/unit-test-prov",
            json={"available": False, "quality_score": 5.5},
            headers={"X-CSRF-Token": models_env["csrf"]},
        )
        assert patch.status_code == 200
        assert patch.json()["available"] is False
        assert patch.json()["quality_score"] == 5.5
        missing = client.patch(
            "/api/v1/models/providers/no-such",
            json={"notes": "x"},
            headers={"X-CSRF-Token": models_env["csrf"]},
        )
        assert missing.status_code == 404


class TestRoutes:
    def _create(self, models_env, body: dict) -> None:
        client = models_env["client"]
        headers = {"X-CSRF-Token": models_env["csrf"], "Idempotency-Key": str(uuid.uuid4())}
        response = client.post("/api/v1/models/providers", json=body, headers=headers)
        assert response.status_code == 201

    def test_路由校验(self, models_env):
        client = models_env["client"]
        csrf = {"X-CSRF-Token": models_env["csrf"]}
        self._create(models_env, _create_body(provider_id="route-test", models=["m1"]))
        bad_model = client.put(
            "/api/v1/models/routes",
            json={"purpose": "chat", "provider_id": "route-test", "model_id": "m9"},
            headers=csrf,
        )
        assert bad_model.status_code == 422
        assert bad_model.json()["code"] == "MODEL_NOT_LISTED"
        missing = client.put(
            "/api/v1/models/routes",
            json={"purpose": "chat", "provider_id": "no-such"},
            headers=csrf,
        )
        assert missing.status_code == 404

    def test_路由增删改与删除保护(self, models_env):
        client = models_env["client"]
        csrf = {"X-CSRF-Token": models_env["csrf"]}
        self._create(models_env, _create_body(provider_id="route-test2"))
        upserted = client.put(
            "/api/v1/models/routes",
            json={"purpose": "chat", "provider_id": "route-test2", "model_id": None},
            headers=csrf,
        )
        assert upserted.status_code == 200
        routes = client.get("/api/v1/models/routes").json()["routes"]
        assert any(item["purpose"] == "chat" for item in routes)
        # 供应商被引用 → 409
        blocked = client.delete("/api/v1/models/providers/route-test2", headers=csrf)
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "PROVIDER_IN_USE"
        # 先删路由 → 可删供应商
        assert client.delete("/api/v1/models/routes/chat", headers=csrf).status_code == 204
        assert (
            client.delete("/api/v1/models/providers/route-test2", headers=csrf).status_code == 204
        )
        missing_route = client.delete("/api/v1/models/routes/chat", headers=csrf)
        assert missing_route.status_code == 404

    def test_effective视图(self, models_env):
        client = models_env["client"]
        client.get("/api/v1/models/providers")  # 触发引导
        data = client.get("/api/v1/models/effective").json()["routes"]
        purposes = {item["purpose"] for item in data}
        assert "chat" in purposes and "notify" in purposes
        chat = next(item for item in data if item["purpose"] == "chat")
        assert chat["provider_id"] is None  # 未配置路由


class TestRoutingLog:
    def test_文件缺失返回空(self, models_env):
        response = models_env["client"].get("/api/v1/models/routing-log")
        assert response.status_code == 200
        assert response.json()["entries"] == []

    def test_尾部读取与上限(self, models_env):
        log_path: Path = models_env["log_path"]
        log_path.write_text(
            "\n".join(
                json.dumps({"ts": f"t{i}", "purpose": "chat", "provider_id": "spark"})
                for i in range(5)
            )
            + "\n",
            encoding="utf-8",
        )
        client = models_env["client"]
        entries = client.get("/api/v1/models/routing-log", params={"limit": 3}).json()["entries"]
        assert len(entries) == 3
        assert entries[-1]["ts"] == "t4"
        capped = client.get("/api/v1/models/routing-log", params={"limit": 9999}).json()["entries"]
        assert len(capped) == 5
