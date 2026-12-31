import hashlib
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

os.environ.setdefault("PUBLIC_ORIGIN", "https://agents.naturedao.tech")
import admin
import providers


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(admin, AUTH=root, VERIFIER=root / "verify", STATS=root))
        self.enterContext(patch.multiple(providers, CONFIG=root / "config.json", KEY=root / "key"))
        providers.KEY.write_bytes(Fernet.generate_key())
        for name in ["search", "sandbox"]:
            (root / name).mkdir()
        salt = os.urandom(16)
        password = secrets.token_hex(10)
        digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
        admin.VERIFIER.write_text(salt.hex() + ":" + digest.hex())
        self.client = self.enterContext(
            TestClient(
                admin.app, base_url=admin.ORIGIN, headers={"Origin": admin.ORIGIN, "X-Console": "1"}
            )
        )
        self.assertEqual(self.client.get("/api/overview").status_code, 401)
        response = self.client.post("/api/login", json={"username": "admin", "password": password})
        self.assertEqual(response.status_code, 200)
        self.assertIn("HttpOnly", response.headers["set-cookie"])

    def test_session(self):
        r = self.client.post("/api/logout", json={}, headers={"Origin": "https://example.org"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.client.post("/api/logout", json={}).status_code, 200)
        self.assertEqual(self.client.get("/api/overview").status_code, 401)

    def test_tokens(self):
        for svc in ["search", "sandbox"]:
            item = {"service": svc, "name": "audit", "action": "issue"}

            def post(item=item):
                return self.client.post("/api/tokens", json=item)

            key = post().json()["token"]
            path = admin.AUTH / svc / "audit"
            self.assertEqual(path.read_text(), hashlib.sha256(key.encode()).hexdigest())
            self.assertEqual(post().status_code, 409)
            item.update(action="rotate", fingerprint=admin.fingerprint(path))
            self.assertNotEqual(post().json()["token"], key)
            item.update(action="revoke")
            self.assertEqual(post().status_code, 409)
            item.update(fingerprint=admin.fingerprint(path))
            self.assertEqual(post().status_code, 200)
            self.assertFalse(path.exists())

    def test_provider(self):
        key = secrets.token_hex(24)
        body = {"url": providers.DEFAULT + "/search", "revision": 0, "provider": "tavily"}

        def save():
            return self.client.post("/api/provider", json=body)

        self.assertEqual(save().status_code, 422)
        body.update(key=key)
        saved = save()
        self.assertEqual(saved.status_code, 200)
        self.assertNotIn(key, saved.text + providers.CONFIG.read_text())
        self.assertEqual(save().status_code, 409)
        body.update(revision=1, key="", url="https://example.org")
        self.assertEqual(save().status_code, 422)
        body.update(url=providers.DEFAULT)
        with (
            patch(
                "providers.pinned_target",
                return_value=(httpx.URL("https://1.1.1.1/search"), "api.tavily.com"),
            ),
            patch(
                "httpx.AsyncClient.post",
                return_value=httpx.Response(
                    200,
                    request=httpx.Request("POST", providers.DEFAULT),
                    json={"results": [{"url": "https://example.org"}]},
                ),
            ) as send,
        ):
            self.assertEqual(self.client.post("/api/test", json=body).status_code, 200)
            self.assertEqual(send.call_args.kwargs["headers"]["Authorization"], "Bearer " + key)
            self.assertEqual(send.call_args.kwargs["json"]["max_results"], 1)
        body.update(provider="searxng")
        self.assertTrue(save().json()["has_key"])
        body.update(revision=2, clear=True)
        self.assertFalse(save().json()["has_key"])
