"""对象存储端口（M10 / W10）。

上传纪律（Atlas-02 §4 M10）：先写临时文件并计算 SHA-256，原子移动后登记清单；
数据库提交失败的孤立文件由延迟回收作业核对。禁止直接映射文件卷到 HTTP 层。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class TempObject:
    """临时文件句柄：路径 + 已计算的内容摘要。"""

    path: str
    sha256: str
    size: int


@dataclass(frozen=True)
class StoreEntry:
    """存储卷中的文件条目（回收作业用）。"""

    key: str
    mtime: datetime
    size: int


class ObjectStore(Protocol):
    async def write_temp(self, data: bytes) -> TempObject: ...

    async def finalize(self, temp: TempObject, key: str) -> None: ...

    async def read(self, key: str) -> bytes: ...

    async def delete(self, key: str) -> None: ...

    async def delete_temp(self, temp_name: str) -> None: ...

    async def exists(self, key: str) -> bool: ...

    async def iter_entries(self) -> list[StoreEntry]: ...

    async def iter_temp_entries(self) -> list[StoreEntry]: ...
