"""不可用执行器（W09）：无合格隔离节点时的诚实回退（SANDBOX_UNAVAILABLE）。

build 任务功能开关关闭或 Docker 执行器未配置时使用；submit 抛
SandboxUnavailableError，BuildService 据此将作业置为 SANDBOX_UNAVAILABLE，
绝不降级到不受隔离的执行路径。
"""

from __future__ import annotations

from atlas.domain.sandbox import (
    DisposalRecord,
    SandboxJobResult,
    SandboxJobSpec,
    SandboxUnavailableError,
)


class UnavailableSandboxExecutor:
    kind = "unavailable"

    def submit(self, spec: SandboxJobSpec) -> str:
        raise SandboxUnavailableError()

    def status(self, job_id: str) -> str:
        return "missing"

    def cancel(self, job_id: str) -> bool:
        return False

    def collect(self, job_id: str) -> SandboxJobResult:
        return SandboxJobResult(
            job_id=job_id,
            destroyed=False,
            error_code="SANDBOX_UNAVAILABLE",
            error_message="无合格隔离执行节点，未执行",
        )

    def disposal_records(self) -> list[DisposalRecord]:
        return []

    def destroy_workspace(self, workspace_key: str) -> None:
        """无工作区可销毁（未创建任何临时环境）。"""
        return None
