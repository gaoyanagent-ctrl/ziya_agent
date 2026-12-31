import hashlib
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import main
from fastapi.testclient import TestClient


class ApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        config = patch.multiple(main, auth_dir=self.directory, rpm=2)
        config.start()
        self.addCleanup(config.stop)
        main.hits.clear()
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        self.key = self.new_key("one")
        self.query = {"query": "example", "limit": 2}

    def new_key(self, name):
        token = name + "." + secrets.token_urlsafe(32)
        (self.directory / name).write_text(hashlib.sha256(token.encode()).hexdigest())
        return {"Authorization": "Bearer " + token}

    def post(self, headers):
        return self.client.post("/v1/search", headers=headers, json=self.query)

    def test_auth_and_revoke(self):
        for headers in [{}, {"Authorization": "Bearer one." + "X" * 43}]:
            self.assertEqual(self.post(headers).status_code, 401)
        (self.directory / "one").unlink()
        self.assertEqual(self.post(self.key).status_code, 401)

    def test_limits_and_no_echo(self):
        self.query["limit"] = 0
        res = self.post(self.key)
        self.assertEqual(res.status_code, 422)
        self.assertNotIn("example", res.text)
        res = self.client.post("/v1/search", content=b"x" * 9000, headers=self.key)
        self.assertEqual(res.status_code, 413)

    @patch("httpx.AsyncClient.post")
    def test_results_and_separate_quotas(self, send):
        send.return_value = httpx.Response(
            200,
            request=httpx.Request("POST", "http://test"),
            json={
                "results": [
                    {"url": link}
                    for link in [
                        "file:///tmp",
                        "http://127.0.0.1",
                        "https://example.org/a#ref",
                        "https://example.org/a",
                        "https://example.com/",
                        "https://example.net/",
                    ]
                ],
                "unresponsive_engines": [["b", "timeout"]],
            },
        )
        res = self.post(self.key)
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["partial"])
        self.assertEqual(
            [i["url"] for i in res.json()["results"]],
            ["https://example.org/a", "https://example.com/"],
        )
        self.assertNotIn("Authorization", send.call_args.kwargs)
        self.assertEqual(self.post(self.key).status_code, 200)
        self.assertEqual(self.post(self.key).status_code, 429)
        self.assertEqual(self.post(self.new_key("two")).status_code, 200)

    @patch("httpx.AsyncClient.post")
    def test_engine_failure(self, send):
        send.side_effect = httpx.ReadTimeout("private upstream data")
        response = self.post(self.key)
        self.assertEqual(response.status_code, 504)
        self.assertNotIn("private", response.text)
        send.side_effect = None
        send.return_value = httpx.Response(
            200,
            request=httpx.Request("POST", "http://test"),
            json={"results": [], "unresponsive_engines": [["a", "timeout"]]},
        )
        self.assertEqual(self.post(self.key).status_code, 502)

    @patch("providers.load", return_value={"provider": "tavily", "fallback": True})
    @patch("providers.query")
    def test_fallback(self, query, load):
        query.side_effect = [
            httpx.ReadTimeout("timeout"),
            {"results": [{"url": "https://example.org/"}]},
        ]
        self.assertEqual(self.post(self.key).status_code, 200)
        self.assertEqual(query.call_args.args[0], {"provider": "searxng"})
        load.return_value["fallback"] = False
        query.side_effect = httpx.ReadTimeout("timeout")
        self.assertEqual(self.post(self.key).status_code, 504)


class PageTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_dns_is_rejected(self):
        from pages import pinned_target

        with (
            patch(
                "asyncio.BaseEventLoop.getaddrinfo",
                return_value=[(0, 0, 0, "", ("1.1.1.1", 80)), (0, 0, 0, "", ("127.0.0.1", 80))],
            ),
            self.assertRaises(ValueError),
        ):
            await pinned_target("https://example.com")

    async def test_static_text(self):
        from pages import TextParser, public_link

        parser = TextParser()
        parser.feed("<head><title>title</title></head><script>bad</script><p>Hello</p>")
        self.assertEqual(parser.parts, ["Hello"])
        for url in [
            "file:///tmp",
            "http://localhost/",
            "http://169.254.169.254/",
            "https://example.org:8090",
            "http://bad@host.example",
        ]:
            self.assertIsNone(public_link(url))
