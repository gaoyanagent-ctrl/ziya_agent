"""浏览器执行器（夹具模拟）：接口优先的 BrowserPort 契约。

诚实标记：本适配器为夹具模拟——页面模型驱动 navigate/click/paginate/
screenshot，点击与翻页推进页面模型状态；截图为程序生成的最小合法 PNG
（simulated 字节，非真实渲染）。真实 Playwright 隔离浏览器（非特权用户、
浏览器沙箱、每任务独立临时配置、无用户 Cookie、测试网络白名单、子资源
请求同守出口守卫）到位后以同一契约接入并真实验证（issue #26）。
"""

from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path
from urllib.parse import urlsplit

from atlas.domain.research import (
    ResearchError,
    extract_title,
    hostname_blocked_reason,
    normalize_url,
)
from atlas.ports.research import BrowserPage


def _minimal_png() -> bytes:
    """程序生成的 1x1 灰度 PNG（模拟截图字节；确定性可复现）。"""

    def chunk(tag: bytes, data: bytes) -> bytes:
        raw = tag + data
        return struct.pack(">I", len(data)) + raw + struct.pack(">I", zlib.crc32(raw) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)
    idat = zlib.compress(b"\x00\x80")
    png_signature = b"\x89PNG\r\n\x1a\n"
    return png_signature + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


class SimulatedBrowser:
    """页面模型夹具驱动的浏览器模拟（首版自动化限公开页面读取/翻页/截图）。"""

    simulated = True

    def __init__(self, pages: dict[str, dict], *, allowlist: frozenset[str] = frozenset()):
        self._pages = pages
        self._allowlist = frozenset(allowlist)
        self._current_url: str | None = None
        self._page_index = 0
        self._actions: list[str] = []

    @classmethod
    def from_directory(cls, path: str | Path, *, allowlist: frozenset[str] = frozenset()):
        pages: dict[str, dict] = {}
        for file in sorted(Path(path).glob("*.json")):
            data = json.loads(file.read_text(encoding="utf-8"))
            for url, model in data.items():
                pages[normalize_url(url)] = model
        return cls(pages, allowlist=allowlist)

    def _guard(self, url: str) -> str:
        normalized = normalize_url(url)  # 协议白名单 + 规范化（非法即抛）
        host = (urlsplit(normalized).hostname or "").lower()
        if host not in self._allowlist:
            reason = hostname_blocked_reason(host)
            if reason:
                raise ResearchError("BROWSER_EGRESS_BLOCKED", f"浏览器出口守卫拦截：{reason}")
        return normalized

    def _model(self, url: str) -> dict:
        model = self._pages.get(url)
        if model is None:
            raise ResearchError("BROWSER_PAGE_UNKNOWN", f"页面模型未收录：{url}")
        return model

    def _current_page(self) -> BrowserPage:
        assert self._current_url is not None
        model = self._model(self._current_url)
        pages: list[dict] = model.get("pages", [])
        index = min(self._page_index, max(len(pages) - 1, 0))
        page = pages[index] if pages else {"html": "", "title": None}
        html = str(page.get("html") or "")
        title = page.get("title")
        return BrowserPage(
            url=self._current_url,
            title=(str(title) if title else extract_title(html)) or None,
            html=html,
            page_index=index,
            actions_taken=list(self._actions),
        )

    def _advance(self) -> None:
        model = self._model(self._current_url or "")
        total = len(model.get("pages", []))
        if self._page_index + 1 < total:
            self._page_index += 1
        # 无下一页：停留在当前页（动作已记录，如实反映）

    async def navigate(self, url: str) -> BrowserPage:
        self._current_url = self._guard(url)
        self._page_index = 0
        self._actions = [f"navigate:{self._current_url}"]
        return self._current_page()

    async def click(self, selector: str) -> BrowserPage:
        if self._current_url is None:
            raise ResearchError("BROWSER_NO_PAGE", "尚未打开页面")
        self._actions.append(f"click:{selector}")
        self._advance()
        return self._current_page()

    async def paginate(self, selector: str | None = None) -> BrowserPage:
        if self._current_url is None:
            raise ResearchError("BROWSER_NO_PAGE", "尚未打开页面")
        self._actions.append(f"paginate:{selector or 'default'}")
        self._advance()
        return self._current_page()

    async def screenshot(self) -> bytes:
        if self._current_url is None:
            raise ResearchError("BROWSER_NO_PAGE", "尚未打开页面")
        return _minimal_png()

    async def close(self) -> None:
        self._current_url = None
        self._page_index = 0
        self._actions = []
