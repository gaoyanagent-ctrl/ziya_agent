"""搜索模拟器（issue #7：搜索 API 未授权）。

录制夹具先行：查询 → 固定结果集；结论一律标记 simulated=True（诚实标记，
绝不冒充真实搜索能力）。真实搜索 API 授权后以同一 SearchPort 契约接入。
"""

from __future__ import annotations

import json
from pathlib import Path

from atlas.ports.research import SearchResult


class RecordedSearchSource:
    simulated = True  # 诚实标记：录制夹具，非真实搜索

    def __init__(self, records: dict[str, list[dict]]):
        self._records = records

    @classmethod
    def from_file(cls, path: str | Path) -> RecordedSearchSource:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(records=data)

    async def search(self, query: str, *, limit: int = 8) -> list[SearchResult]:
        items = self._records.get(query, [])
        results: list[SearchResult] = []
        for item in items[:limit]:
            results.append(
                SearchResult(
                    url=item["url"],
                    title=item.get("title", ""),
                    snippet=item.get("snippet", ""),
                    dynamic=bool(item.get("dynamic", False)),
                    simulated=True,
                )
            )
        return results


class UnavailableSearchSource:
    """W18：搜索未授权时的诚实搜索源（issue #7）。

    不以录制夹具或模型常识冒充真实搜索结果——如实报错，由调用方
    （调研图/Worker）转为任务失败原因。
    """

    simulated = False

    async def search(self, query: str, *, limit: int = 8) -> list[SearchResult]:
        from atlas.domain.research import ResearchError

        raise ResearchError(
            "SEARCH_UNAVAILABLE",
            "搜索 API 未授权（issue #7）；可配置录制夹具（research_recordings_path）模拟先行",
            status=503,
        )
