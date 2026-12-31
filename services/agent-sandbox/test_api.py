"""Offline tests. No guest and no external requests."""

import hashlib
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import main
from fastapi.testclient import TestClient


class ApiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.token = "test." + secrets.token_urlsafe(32)
        (root / "test").write_text(hashlib.sha256(self.token.encode()).hexdigest())
        self.headers = {"Authorization": "Bearer " + self.token}
        main.jobs.clear()
        main.hits.clear()
        self.enterContext(patch.object(main, "AUTH", root))
        self.kvm = self.enterContext(patch.object(main.vm, "available", return_value=True))
        self.vm = self.enterContext(
            patch.object(
                main.vm,
                "launch",
                return_value={
                    "status": "succeeded",
                    "stdout": "ok",
                    "exit_code": 0,
                },
            )
        )
        self.enterContext(patch.object(main.vm, "self_test", return_value=None))
        self.client = self.enterContext(TestClient(main.app))
        self.body = {"language": "python", "code": "print(1)"}

    def post(self, path="/v1/run", **kw):
        return self.client.post(path, json={**self.body, **kw}, headers=self.headers)

    def test_no_fallback(self):
        self.kvm.return_value = False
        self.assertEqual(self.post().status_code, 503)
        self.vm.assert_not_called()

    def test_validation(self):
        for bad in [
            {"language": "shell"},
            {"timeout": 121},
            {"timeout": 0},
            {"files": {"main.py": "replace"}},
            {"files": {"x": "A", "x/y": "B"}},
            {"collect": ["/etc/passwd"]},
            {"files": {"a/../b": "x"}},
            {"network": True},
        ]:
            self.assertEqual(self.post(**bad).status_code, 422)
        self.assertEqual(self.client.post("/v1/run", json=self.body).status_code, 401)
        self.assertEqual(
            self.client.post("/v1/run", headers=self.headers, content=b"x" * 524289).status_code,
            413,
        )
        self.vm.assert_not_called()

    def test_rate_limit(self):
        for _ in range(12):
            self.assertEqual(self.post().status_code, 200)
        self.assertEqual(self.post().status_code, 429)

    def test_revocation_and_expiry(self):
        item = self.post().json()
        path = "/v1/jobs/" + item["job_id"] + "/result"
        self.assertEqual(self.client.get(path, headers=self.headers).json()["stdout"], "ok")
        main.jobs[item["job_id"]].finished -= main.TTL + 1
        self.assertEqual(self.client.get(path, headers=self.headers).status_code, 404)
        (main.AUTH / "test").unlink()
        self.assertEqual(self.post().status_code, 401)
