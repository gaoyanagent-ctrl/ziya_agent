"""HTTP client for the standalone Agent Search API."""

from pathlib import Path
from urllib.parse import urlsplit

import httpx

from atlas.domain.research import ResearchError
from atlas.ports.research import SearchResult


class AgentSearchSource:
    simulated = False

    def __init__(self, endpoint: str, token_file: str):
        self.endpoint = endpoint.rstrip("/")
        self.token_file = token_file

    async def search(self, query: str, *, limit: int = 8) -> list[SearchResult]:
        try:
            url = urlsplit(self.endpoint)
            local = url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
            if not (local or url.scheme == "https") or url.username is not None:
                raise ValueError
            token = Path(self.token_file).read_text().strip()
            if not token or not url.hostname or url.query or url.fragment:
                raise ValueError
            async with httpx.AsyncClient(timeout=16, trust_env=False) as client:
                response = await client.post(
                    self.endpoint + "/v1/search",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"query": query, "limit": limit},
                )
            if response.status_code == 429:
                raise ResearchError("SEARCH_RATE_LIMITED", "搜索已限流，请稍后重试", status=429)
            if response.status_code == 422:
                raise ResearchError(
                    "SEARCH_INVALID_QUERY", "请提供 1～512 字的单行关键词", status=422
                )
            response.raise_for_status()
            items = response.json()["results"]
            if not isinstance(items, list):
                raise ValueError
            return [
                SearchResult(
                    url=item["url"],
                    title=item["title"],
                    snippet=item.get("snippet", ""),
                    simulated=False,
                )
                for item in items[:limit]
            ]
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError, UnicodeError):
            raise ResearchError(
                "SEARCH_UNAVAILABLE", "联网搜索服务不可用，请检查服务地址和凭据", status=503
            ) from None
