"""调研端口（M08 / W08）：搜索、HTTP 抓取、浏览器、DNS 解析。

搜索 API 未授权（issue #7）：SearchPort 以录制夹具模拟先行（结论标记
simulated，绝不冒充真实搜索）。浏览器接口优先：首版以夹具模拟交付
（点击/翻页/截图），真实 Playwright 隔离浏览器待后续验证（如实标记）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from atlas.domain.research import FetchStatus


@dataclass
class SearchResult:
    """搜索结果（录制夹具或真实搜索 API）；dynamic 标记动态页面。"""

    url: str
    title: str
    snippet: str = ""
    dynamic: bool = False
    simulated: bool = True  # 诚实标记：录制夹具来源


@dataclass
class FetchOutcome:
    """HTTP 抓取结果：正文、摘要、标题、发布日期（可空）与失败原因。"""

    url: str  # 规范化后（最终落点 URL）
    status: FetchStatus
    body: str = ""
    digest: str = ""
    title: str | None = None
    published_at: str | None = None
    redirected: int = 0  # 跟随的重定向次数
    truncated: bool = False  # 超过正文上限被截断
    note: str = ""
    fetched_at: datetime | None = None


@dataclass
class BrowserPage:
    """浏览器当前页面状态（隔离浏览器 / 夹具模拟共用契约）。"""

    url: str
    title: str | None
    html: str
    page_index: int = 0
    actions_taken: list[str] = field(default_factory=list)


class SearchPort(Protocol):
    async def search(self, query: str, *, limit: int = 8) -> list[SearchResult]: ...


class FetchPort(Protocol):
    async def fetch(self, url: str) -> FetchOutcome: ...


class BrowserPort(Protocol):
    """首版自动化限公开页面的读取、搜索、翻页、截图；写入动作走单独策略。"""

    async def navigate(self, url: str) -> BrowserPage: ...

    async def click(self, selector: str) -> BrowserPage: ...

    async def paginate(self, selector: str | None = None) -> BrowserPage: ...

    async def screenshot(self) -> bytes: ...

    async def close(self) -> None: ...


class ResolverPort(Protocol):
    """DNS 解析（出口守卫在解析阶段拦截回环/内网/链路本地/云元数据）。"""

    async def resolve(self, host: str) -> list[str]: ...
