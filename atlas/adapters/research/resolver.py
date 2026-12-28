"""DNS 解析适配器：系统解析（真实）与映射解析（测试替身）。

出口守卫在解析阶段拦截回环/内网/链路本地/云元数据（§M08）。
"""

from __future__ import annotations

import asyncio
import socket


class SystemResolver:
    """真实系统解析（getaddrinfo）；解析失败返回空列表（调用方记 dead）。"""

    async def resolve(self, host: str) -> list[str]:
        return await asyncio.to_thread(self._resolve_sync, host)

    @staticmethod
    def _resolve_sync(host: str) -> list[str]:
        try:
            infos = socket.getaddrinfo(host, None)
        except (socket.gaierror, UnicodeError):
            return []
        return sorted({str(info[4][0]) for info in infos})


class MappingResolver:
    """测试替身：host → 固定地址表；未收录主机视为解析失败。"""

    def __init__(self, mapping: dict[str, list[str]]):
        self._mapping = {key.lower(): list(values) for key, values in mapping.items()}

    async def resolve(self, host: str) -> list[str]:
        return list(self._mapping.get(host.lower(), []))
