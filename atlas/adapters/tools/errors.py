"""工具适配器异常：注册违规与「写效果未知」。"""

from __future__ import annotations


class ToolRegistrationError(Exception):
    """注册违规（重名/缺 schema/未知风险/非法超时）：任何路径下无法进入可调用状态。"""

    def __init__(self, violations: list[str], name: str):
        super().__init__(f"工具注册被拒（{name}）：{', '.join(violations)}")
        self.violations = violations
        self.name = name


class ToolUnknownEffectError(Exception):
    """写操作已发出但结果未知：不得重试，进入核查（NEEDS_REVIEW，与 W03/W05 一致）。"""

    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after
