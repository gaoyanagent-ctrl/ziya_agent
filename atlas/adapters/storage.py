"""本地文件卷对象存储适配器（M10 / W10）。

安全边界（Atlas-02 §4 M10）：object_key 白名单校验 + 根目录解析防逃逸；
禁止符号链接逃逸；临时文件与正式对象分目录。方法为 async 签名但内部为
阻塞 IO（本地卷场景可接受；线程化与容量压测见 W13）。
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

from atlas.domain.artifact import validate_object_key
from atlas.ports.storage import StoreEntry, TempObject


class InvalidObjectKey(ValueError):
    """object_key 未通过白名单校验。"""


class LocalObjectStore:
    def __init__(self, root: str | Path):
        self._root = Path(root)
        self._tmp = self._root / ".tmp"
        self._root.mkdir(parents=True, exist_ok=True)
        self._tmp.mkdir(parents=True, exist_ok=True)

    # -- 内部 --

    def _resolve(self, key: str) -> Path:
        if not validate_object_key(key):
            raise InvalidObjectKey(f"非法对象键: {key!r}")
        path = (self._root / key).resolve()
        root_resolved = self._root.resolve()
        if path.parent != root_resolved:
            # 防御性校验：解析后必须仍位于根目录内
            raise InvalidObjectKey(f"对象键逃逸根目录: {key!r}")
        return path

    # -- 端口实现 --

    async def write_temp(self, data: bytes) -> TempObject:
        temp_path = self._tmp / f"{uuid.uuid4().hex}.bin"
        digest = hashlib.sha256(data).hexdigest()
        temp_path.write_bytes(data)
        return TempObject(path=str(temp_path), sha256=digest, size=len(data))

    async def finalize(self, temp: TempObject, key: str) -> None:
        target = self._resolve(key)
        src = Path(temp.path)
        if not src.exists():
            raise FileNotFoundError(f"临时文件不存在: {temp.path}")
        if target.exists():
            raise FileExistsError(f"对象键已存在: {key}")
        os.replace(src, target)

    async def read(self, key: str) -> bytes:
        path = self._resolve(key)
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError(f"对象不存在: {key}")
        return path.read_bytes()

    async def delete(self, key: str) -> None:
        path = self._resolve(key)
        path.unlink(missing_ok=True)

    async def delete_temp(self, temp_name: str) -> None:
        # temp_name 为 .tmp 目录内的文件名（回收作业传入），同样做名字白名单
        if not temp_name.endswith(".bin") or "/" in temp_name or ".." in temp_name:
            raise InvalidObjectKey(f"非法临时文件名: {temp_name!r}")
        path = self._tmp / temp_name
        path.unlink(missing_ok=True)

    async def exists(self, key: str) -> bool:
        path = self._resolve(key)
        return path.is_file() and not path.is_symlink()

    async def iter_entries(self) -> list[StoreEntry]:
        entries: list[StoreEntry] = []
        for path in self._root.iterdir():
            if not path.is_file() or path.is_symlink():
                continue
            stat = path.stat()
            entries.append(
                StoreEntry(
                    key=path.name,
                    mtime=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
                    size=stat.st_size,
                )
            )
        return entries

    async def iter_temp_entries(self) -> list[StoreEntry]:
        entries: list[StoreEntry] = []
        for path in self._tmp.iterdir():
            if not path.is_file() or path.is_symlink():
                continue
            stat = path.stat()
            entries.append(
                StoreEntry(
                    key=path.name,
                    mtime=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
                    size=stat.st_size,
                )
            )
        return entries
