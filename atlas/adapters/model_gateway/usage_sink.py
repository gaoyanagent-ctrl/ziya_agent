"""用量/路由日志汇（W04）：JSONL 落盘与内存汇。

按请求一条 RoutingLogRecord（ADR-0007 第 9 条）；数据库持久化随可观测性工单。
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

from atlas.domain.model_gateway import RoutingLogRecord


class FileJsonlUsageSink:
    """JSONL 追加落盘：路径来自受信配置，父目录自动创建。"""

    def __init__(self, path: str | Path):
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)

    async def record(self, record: RoutingLogRecord) -> None:
        line = json.dumps(asdict(record), ensure_ascii=False, default=str)
        await asyncio.to_thread(self._append, line)

    def _append(self, line: str) -> None:
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


class InMemoryUsageSink:
    """内存汇：测试与样例生成使用。"""

    def __init__(self) -> None:
        self.records: list[RoutingLogRecord] = []

    async def record(self, record: RoutingLogRecord) -> None:
        self.records.append(record)

    def lines(self) -> list[str]:
        return [json.dumps(asdict(r), ensure_ascii=False, default=str) for r in self.records]
