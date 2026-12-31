"""Opt-in live checks against a dedicated test deployment. Uses no private input."""

import base64
import os
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import client


@unittest.skipUnless(os.getenv("SANDBOX_LIVE_TEST") == "1", "explicit opt-in required")
class SandboxTest(unittest.TestCase):
    def test_guest(self):
        code = """import os, pathlib, sys
p=pathlib.Path
assert os.getuid()==1000
assert not p('/auth').exists() and not p('/var/run/docker.sock').exists()
assert not p('/dev/kvm').exists()
assert list(p('/sys/class/net').iterdir())==[p('/sys/class/net/lo')]
print(input(),sys.argv[1])
p('result.txt').write_text(p('data/input.txt').read_text().upper())
"""
        result = client.run(
            "python",
            code,
            args=["test"],
            stdin="Hello",
            files={"data/input.txt": "hello"},
            collect=["result.txt"],
        )
        self.assertEqual(result["status"], "succeeded", result)
        self.assertEqual(result["stdout"], "Hello test\n")
        self.assertEqual(base64.b64decode(result["artifacts"]["result.txt"]), b"HELLO")

    def test_node(self):
        result = client.run(
            "node", "console.log(process.getuid(), require('fs').existsSync('result.txt'))"
        )
        self.assertEqual(result["stdout"], "1000 false\n", result)

    def test_timeout(self):
        result = client.run("python", "import time; time.sleep(30)", timeout=1)
        self.assertEqual(result["status"], "timed_out", result)

    def test_invalid(self):
        with self.assertRaises(HTTPError) as ctx:
            client.run("python", "print(1)", files={"../bad": "abc"})
        self.assertEqual(ctx.exception.code, 422)
        ctx.exception.close()
        with (
            patch.dict(os.environ, AGENT_SANDBOX_TOKEN="invalid"),
            self.assertRaises(HTTPError) as ctx,
        ):
            client.run("python", "print(1)")
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()

    def test_ownership_cancel(self):
        key = client.submit("python", "import time;time.sleep(30)", timeout=45)
        try:
            time.sleep(1.5)
            self.assertEqual(client.status(key)["status"], "running")
            with patch.dict(
                os.environ,
                AGENT_SANDBOX_TOKEN_FILE=os.environ["SECOND_KEY"],
                AGENT_SANDBOX_TOKEN="",
            ):
                for action in (client.status, client.cancel, client.collect):
                    with self.assertRaises(HTTPError) as ctx:
                        action(key)
                    self.assertEqual(ctx.exception.code, 404)
                    ctx.exception.close()
        finally:
            self.assertEqual(client.cancel(key)["status"], "cancelled")
        self.assertEqual(client.collect(key)["status"], "cancelled")

    def test_async_failure(self):
        key = client.submit("python", "raise RuntimeError('test')")
        for _ in range(40):
            if client.status(key)["status"] not in {"queued", "running"}:
                break
            time.sleep(0.5)
        result = client.collect(key)
        self.assertEqual(result["status"], "failed", result)
        self.assertIn("RuntimeError: test", result["stderr"])
