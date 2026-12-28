"""沙箱执行端口（M09 / W09）：submit / status / cancel / collect（§M09 冻结）。

实现要求：取消或超时终止进程树并销毁临时环境；输出受限（1 MiB）；
无合格执行节点的实现抛 SandboxUnavailableError（诚实拒绝）。
"""

from __future__ import annotations

from typing import Protocol

from atlas.domain.sandbox import DisposalRecord, SandboxJobResult, SandboxJobSpec


class SandboxExecutorPort(Protocol):
    """隔离执行节点端口。"""

    kind: str  # 执行器种类（docker / unavailable），审计用

    def submit(self, spec: SandboxJobSpec) -> str:
        """提交作业：返回 job_id。无合格节点 → SandboxUnavailableError。"""
        ...

    def status(self, job_id: str) -> str:
        """作业状态：running / exited:<code> / missing / timeout。"""
        ...

    def cancel(self, job_id: str) -> bool:
        """取消：终止进程树并销毁临时环境；返回是否成功。"""
        ...

    def collect(self, job_id: str) -> SandboxJobResult:
        """采集：受限输出 + 销毁状态；采集后临时环境必须已销毁。"""
        ...

    def disposal_records(self) -> list[DisposalRecord]:
        """销毁记录（交付物）：本执行器生命周期内的全部销毁审计条目。"""
        ...

    def destroy_workspace(self, workspace_key: str) -> None:
        """销毁构建工作区（输入 + 状态卷）；同一作业的全部阶段共享工作区，
        作业终结（成功/失败/取消/超时）后必须调用，保证无残留。"""
        ...
