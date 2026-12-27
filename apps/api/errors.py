"""契约错误体（Atlas-02 §6）。

错误体：code、message、trace_id、retryable、details。
禁止向客户端返回堆栈或原始供应商错误正文。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ApiError(Exception):
    status: int
    code: str
    message: str
    retryable: bool = False
    details: dict = field(default_factory=dict)
    headers: dict[str, str] | None = None

    def body(self, trace_id: str) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "trace_id": trace_id,
            "retryable": self.retryable,
            "details": self.details,
        }
