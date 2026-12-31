"""Optional bounded text extraction, only for links returned by the search engine."""

import asyncio
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

MAX_BYTES = 512 * 1024
MAX_CHARS = 6000
slots = asyncio.Semaphore(6)


def public_link(value):
    if not isinstance(value, str) or len(value) > 4096 or re.search(r"[\s\\\x00-\x1f]", value):
        return None
    try:
        p = urlsplit(value)
        host = (p.hostname or "").lower().rstrip(".")
        if p.scheme not in {"http", "https"} or p.username is not None:
            return None
        if p.port is not None and p.port != {"http": 80, "https": 443}[p.scheme]:
            return None
        if (
            not re.fullmatch(r"[a-z0-9.-]+", host)
            or "." not in host
            or host.endswith((".local", ".localhost", ".internal"))
        ):
            return None
        try:
            address = ipaddress.ip_address(host)
            if not address.is_global or address.is_multicast:
                return None
        except ValueError:
            if host.rsplit(".", 1)[1].isdigit():
                return None
        return urlunsplit((p.scheme, p.netloc.lower(), p.path or "/", p.query, ""))
    except ValueError:
        return None


class TextParser(HTMLParser):
    ignored = {"script", "style", "noscript", "svg", "head", "template", "nav", "footer"}

    def __init__(self):
        super().__init__()
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.ignored:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in self.ignored:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


async def pinned_target(url):
    link = public_link(url)
    if not link:
        raise ValueError
    target = httpx.URL(link)
    # Restrict downloads to validated public IPv4 endpoints. Recheck every redirect.
    records = await asyncio.get_running_loop().getaddrinfo(
        target.host, None, family=socket.AF_INET, type=socket.SOCK_STREAM
    )
    ips = [ipaddress.IPv4Address(record[4][0]) for record in records]
    if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
        raise ValueError
    return target.copy_with(host=str(ips[0])), target.host


async def extract(url):
    async with asyncio.timeout(8), slots:
        for _ in range(4):
            target, host = await pinned_target(url)
            async with (
                httpx.AsyncClient(trust_env=False, timeout=5) as client,
                client.stream(
                    "GET",
                    target,
                    headers={"Host": host, "Accept-Encoding": "identity"},
                    extensions={"sni_hostname": host},
                ) as response,
            ):
                if response.is_redirect and "location" in response.headers:
                    url = urljoin(url, response.headers["location"])
                    continue
                response.raise_for_status()
                mime = response.headers.get("content-type", "").split(";")[0].lower()
                if mime not in {"text/html", "text/plain", "application/xhtml+xml"}:
                    raise ValueError
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ValueError
                raw = bytearray()
                async for block in response.aiter_raw(16384):
                    raw.extend(block)
                    if len(raw) >= MAX_BYTES:
                        break
                charset = (response.encoding or "utf-8").lower()
                if charset not in {"utf-8", "gbk", "gb2312", "gb18030", "big5", "iso-8859-1"}:
                    charset = "utf-8"
                text = raw[:MAX_BYTES].decode(charset, errors="replace")
                if mime != "text/plain":
                    parser = TextParser()
                    parser.feed(text)
                    text = " ".join(parser.parts)
                text = " ".join(text.split())
                if not text:
                    raise ValueError
                return {
                    "url": url,
                    "text": text[:MAX_CHARS],
                    "truncated": len(raw) >= MAX_BYTES or len(text) > MAX_CHARS,
                }
    raise ValueError


async def enrich(item):
    try:
        item.page = await extract(item.url)
    except (httpx.HTTPError, httpx.InvalidURL, OSError, TimeoutError, ValueError, AssertionError):
        item.page_error = "PAGE_UNAVAILABLE"
