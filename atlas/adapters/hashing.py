"""Argon2id 口令哈希（M01）。

argon2-cffi 的 PasswordHasher 默认即 Argon2id；此处显式声明参数以便审计。
"""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError


class Argon2PasswordHasher:
    def __init__(self) -> None:
        # 显式参数：m=64MiB t=3 p=4（OWASP 基线附近），类型 Argon2id
        self._hasher = PasswordHasher(memory_cost=65536, time_cost=3, parallelism=4)

    def hash(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify(self, password: str, password_hash: str) -> bool:
        try:
            return self._hasher.verify(password_hash, password)
        except VerifyMismatchError:
            return False
        except (VerificationError, InvalidHashError):
            # 其他校验失败（含畸形哈希，InvalidHashError 为 ValueError 子类）：一律返回 False
            return False
