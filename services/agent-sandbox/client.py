"""Standalone stdlib client. Configure AGENT_SANDBOX_URL and a per-agent token."""

import argparse
import json
import os
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(method, path, data=None):
    base = os.getenv("AGENT_SANDBOX_URL", "http://127.0.0.1:18781").rstrip("/")
    url = urlsplit(base)
    local = url.hostname in {"localhost", "127.0.0.1", "::1"} and url.scheme == "http"
    if not (local or url.scheme == "https") or url.username is not None or not url.hostname:
        raise ValueError("Use HTTPS or loopback")
    token = os.environ.get("AGENT_SANDBOX_TOKEN")
    if not token:
        token = Path(os.environ["AGENT_SANDBOX_TOKEN_FILE"]).read_text().strip()
    req = urllib.request.Request(
        base + path,
        method=method,
        data=json.dumps(data, ensure_ascii=False).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(req, timeout=155) as response:
        return json.load(response)


def run(language, code, **options):
    return request("POST", "/v1/run", dict(language=language, code=code, **options))


def submit(language, code, **options):
    return request("POST", "/v1/jobs", dict(language=language, code=code, **options))["job_id"]


def status(job_id):
    return request("GET", "/v1/jobs/" + job_id)


def collect(job_id):
    return request("GET", "/v1/jobs/" + job_id + "/result")


def cancel(job_id):
    return request("DELETE", "/v1/jobs/" + job_id)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("language", choices=["python", "node"])
    parser.add_argument("script", type=Path)
    parser.add_argument("--timeout", type=int, default=15)
    args = parser.parse_args()
    result = run(args.language, args.script.read_text(), timeout=args.timeout)
    print(json.dumps(result, ensure_ascii=False, indent=2))
