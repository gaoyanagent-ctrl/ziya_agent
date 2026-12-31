"""Provider config shared by search worker and admin. Never redirect a provider secret."""

import asyncio
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet
from pages import pinned_target

CONFIG = Path("/provider/config.json")
KEY = Path("/run/provider.key")
DEFAULT = "https://api.tavily.com"
ENGINE = os.getenv("SEARCH_ENGINE", "http://engine:8080").rstrip("/")


def load():
    if not CONFIG.exists():
        return {"provider": "searxng", "url": DEFAULT, "secret": "", "revision": 0}
    return json.loads(CONFIG.read_text())


def endpoint(value):
    value = value.strip().rstrip("/").removesuffix("/search").rstrip("/")
    parts = urlsplit(value)
    if (
        not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::443)?(?:/[a-zA-Z0-9_.~-]+)*", value)
        or not parts.hostname
        or "." not in parts.hostname
        or any(p in (".", "..") for p in parts.path.split("/"))
    ):
        raise ValueError("invalid endpoint")
    return value


def encrypt(secret):
    return Fernet(KEY.read_bytes()).encrypt(secret.encode()).decode()


async def query(cfg, text, limit, language):
    async with asyncio.timeout(14), httpx.AsyncClient(timeout=12, trust_env=False) as client:
        if cfg["provider"] == "searxng":
            response = await client.post(
                ENGINE + "/search",
                data={
                    "q": text,
                    "language": language,
                    "format": "json",
                    "categories": "general",
                    "safesearch": "1",
                },
            )
        elif cfg["provider"] == "tavily" and cfg["secret"]:
            # Bind TLS verification and the HTTP Host to the validated public destination.
            target, host = await pinned_target(endpoint(cfg["url"]) + "/search")
            token = Fernet(KEY.read_bytes()).decrypt(cfg["secret"].encode()).decode()
            response = await client.post(
                target,
                headers={"Host": host, "Authorization": "Bearer " + token},
                extensions={"sni_hostname": host},
                json={"query": text, "max_results": limit, "search_depth": "basic"},
            )
        else:
            raise ValueError("unconfigured provider")
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("results"), list):
            raise ValueError("invalid upstream response")
        if cfg["provider"] == "tavily":
            for item in data["results"]:
                if not isinstance(item, dict):
                    raise ValueError("invalid result")
                item["engine"] = "tavily"
                item["publishedDate"] = item.get("published_date")
        return data
