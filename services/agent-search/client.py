"""Minimal Python 3 client. No Ziya or third party dependencies."""

import argparse
import json
import os
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def search(query, *, limit=8, include_content=False, language="zh-CN"):
    base = os.environ.get("AGENT_SEARCH_URL", "http://127.0.0.1:18780").rstrip("/")
    url = urlsplit(base)
    local = url.hostname in {"127.0.0.1", "localhost", "::1"} and url.scheme == "http"
    if not (local or url.scheme == "https") or url.username is not None or not url.hostname:
        raise ValueError("Use an HTTPS API URL or a local loopback address")
    token = os.environ.get("AGENT_SEARCH_TOKEN")
    if not token:
        token = Path(os.environ["AGENT_SEARCH_TOKEN_FILE"]).read_text().strip()
    body = {
        "query": query,
        "limit": limit,
        "include_content": include_content,
        "language": language,
    }
    req = urllib.request.Request(
        base + "/v1/search",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(req, timeout=30) as response:
        return json.load(response)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("query")
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--content", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(
            search(args.query, limit=args.limit, include_content=args.content),
            ensure_ascii=False,
            indent=2,
        )
    )
