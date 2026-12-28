"""沙箱与构建领域（M09 / W09）：隔离配额、构建作业状态机、修复轮次。

Atlas-02 §M09 冻结口径：
- 初始配额：1 vCPU、1 GiB 内存、128 进程、1 GiB 临时磁盘、单次执行 120 秒、
  输出各限 1 MiB。
- 默认断网；依赖在独立受限阶段从批准源按锁文件准备。
- 验证以退出码、预置测试、产物存在性和浏览器断言为准。
- 两轮修复后仍失败，保留失败记录（诊断）。
- 取消或超时终止进程树并销毁临时环境（销毁记录入审计）。
- 无合格执行节点 → SANDBOX_UNAVAILABLE（诚实拒绝，不降级执行）。
- 普通容器单独使用不作为运行不受信代码的充分隔离（§M09）：Docker 执行器
  仅承载已审核固定夹具；build 任务功能开关默认关闭（W00 回退路径）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

# 默认配额（§M09 初始配额，冻结）
DEFAULT_QUOTA_CPU = 1.0
DEFAULT_QUOTA_MEMORY_MB = 1024
DEFAULT_QUOTA_PIDS = 128
DEFAULT_QUOTA_TMP_DISK_MB = 1024
DEFAULT_QUOTA_TIMEOUT_SECONDS = 120.0
DEFAULT_QUOTA_OUTPUT_LIMIT_BYTES = 1024 * 1024  # 输出各限 1 MiB

# 修复轮次上限（§M09：两轮修复后仍失败，保留失败记录）
MAX_REPAIR_ROUNDS = 2


class BuildJobState(StrEnum):
    SUBMITTED = "SUBMITTED"
    PREPARING = "PREPARING"  # 依赖准备（独立受限阶段）
    RUNNING = "RUNNING"
    TESTING = "TESTING"  # 预置测试验证
    REPAIRING = "REPAIRING"  # 修复轮次（≤ MAX_REPAIR_ROUNDS）
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"  # 修复用尽仍失败：保留诊断
    CANCELLED = "CANCELLED"
    TIMED_OUT = "TIMED_OUT"  # 超时：进程树已终止、环境已销毁
    SANDBOX_UNAVAILABLE = "SANDBOX_UNAVAILABLE"  # 无合格执行节点：诚实拒绝


# 状态机合法迁移（冻结；非法迁移由领域层拒绝）
_TRANSITIONS: dict[BuildJobState, frozenset[BuildJobState]] = {
    BuildJobState.SUBMITTED: frozenset(
        {
            BuildJobState.PREPARING,
            BuildJobState.SANDBOX_UNAVAILABLE,
            BuildJobState.CANCELLED,
            BuildJobState.FAILED,  # 提交即校验失败（配额违规等）：保留诊断
        }
    ),
    BuildJobState.PREPARING: frozenset(
        {
            BuildJobState.RUNNING,
            BuildJobState.FAILED,
            BuildJobState.CANCELLED,
            BuildJobState.SANDBOX_UNAVAILABLE,
        }
    ),
    BuildJobState.RUNNING: frozenset(
        {
            BuildJobState.TESTING,
            BuildJobState.SUCCEEDED,  # 仅运行夹具：验证以退出码为准（§M09）
            BuildJobState.TIMED_OUT,
            BuildJobState.CANCELLED,
            BuildJobState.FAILED,
            BuildJobState.SANDBOX_UNAVAILABLE,
        }
    ),
    BuildJobState.TESTING: frozenset(
        {
            BuildJobState.SUCCEEDED,
            BuildJobState.REPAIRING,
            BuildJobState.FAILED,
            BuildJobState.TIMED_OUT,
            BuildJobState.CANCELLED,
            BuildJobState.SANDBOX_UNAVAILABLE,
        }
    ),
    BuildJobState.REPAIRING: frozenset(
        {
            BuildJobState.RUNNING,
            BuildJobState.FAILED,  # 修复轮次用尽：保留失败记录
            BuildJobState.TIMED_OUT,
            BuildJobState.CANCELLED,
        }
    ),
}


class InvalidBuildTransitionError(Exception):
    """非法状态迁移：领域层拒绝（不得绕过状态机）。"""

    def __init__(self, from_state: BuildJobState, to_state: BuildJobState):
        super().__init__(f"非法构建状态迁移：{from_state} → {to_state}")


def valid_transition(from_state: BuildJobState, to_state: BuildJobState) -> bool:
    return to_state in _TRANSITIONS.get(from_state, frozenset())


class SandboxUnavailableError(Exception):
    """无合格执行节点：诚实拒绝（SANDBOX_UNAVAILABLE），不降级执行。"""

    def __init__(self, message: str = "无合格隔离执行节点（SANDBOX_UNAVAILABLE）"):
        super().__init__(message)


@dataclass(frozen=True)
class SandboxQuota:
    """隔离资源配额（§M09 初始配额；超过冻结上限的声明在准备阶段拒绝）。"""

    cpu: float = DEFAULT_QUOTA_CPU
    memory_mb: int = DEFAULT_QUOTA_MEMORY_MB
    pids: int = DEFAULT_QUOTA_PIDS
    tmp_disk_mb: int = DEFAULT_QUOTA_TMP_DISK_MB
    timeout_seconds: float = DEFAULT_QUOTA_TIMEOUT_SECONDS
    output_limit_bytes: int = DEFAULT_QUOTA_OUTPUT_LIMIT_BYTES

    def validate(self) -> list[str]:
        """配额校验：返回违规说明列表（空 = 通过）。"""
        violations: list[str] = []
        if not (0 < self.cpu <= DEFAULT_QUOTA_CPU):
            violations.append(f"cpu 必须在 (0, {DEFAULT_QUOTA_CPU}] 内")
        if not (0 < self.memory_mb <= DEFAULT_QUOTA_MEMORY_MB):
            violations.append(f"memory_mb 必须在 (0, {DEFAULT_QUOTA_MEMORY_MB}] 内")
        if not (0 < self.pids <= DEFAULT_QUOTA_PIDS):
            violations.append(f"pids 必须在 (0, {DEFAULT_QUOTA_PIDS}] 内")
        if not (0 < self.tmp_disk_mb <= DEFAULT_QUOTA_TMP_DISK_MB):
            violations.append(f"tmp_disk_mb 必须在 (0, {DEFAULT_QUOTA_TMP_DISK_MB}] 内")
        if not (0 < self.timeout_seconds <= DEFAULT_QUOTA_TIMEOUT_SECONDS):
            violations.append(f"timeout_seconds 必须在 (0, {DEFAULT_QUOTA_TIMEOUT_SECONDS}] 内")
        if not (0 < self.output_limit_bytes <= DEFAULT_QUOTA_OUTPUT_LIMIT_BYTES):
            violations.append("output_limit_bytes 必须在 (0, 1 MiB] 内")
        return violations


@dataclass(frozen=True)
class SandboxJobSpec:
    """执行端口输入（§M09）：短期任务凭证占位、只读输入清单、允许的运行镜像、
    参数数组与资源限额。禁止向生成代码暴露宿主 shell、Docker socket、数据库、
    用户目录或云端凭据——输入清单只含夹具文件。"""

    job_id: str
    image: str
    args: tuple[str, ...] = ()
    quota: SandboxQuota = field(default_factory=SandboxQuota)
    # 只读输入清单：容器内路径 → 宿主内容（UTF-8 文本夹具；二进制随 W10 联动）
    input_files: dict[str, str] = field(default_factory=dict)
    # 依赖准备结果：夹具声明的依赖（首版仅标准库；批准源+锁文件准备随生成项目）
    dependencies: tuple[str, ...] = ()
    # 测试阶段命令（预置测试）；None = 仅运行夹具（验证以退出码为准）
    test_args: tuple[str, ...] | None = None
    # 工作区键：同一构建作业的所有阶段/修复轮次共享输入与状态卷；空则退化为 job_id
    workspace_key: str = ""


@dataclass(frozen=True)
class DisposalRecord:
    """销毁记录（交付物之一）：临时环境销毁的审计条目。"""

    job_id: str
    container: str
    action: str  # DESTROYED / TIMEOUT_KILL / CANCEL_KILL / FAILURE_KILL
    reason: str
    at: datetime | None = None


@dataclass(frozen=True)
class SandboxJobResult:
    """执行端口 collect 输出：退出码、受限输出、产物与销毁状态。"""

    job_id: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    destroyed: bool = False
    error_code: str = ""  # 如 TIMEOUT / CANCELLED / SANDBOX_UNAVAILABLE
    error_message: str = ""


@dataclass
class BuildJob:
    """构建作业（应用层持有；状态迁移经 transition 校验）。"""

    job_id: str
    task_id: str
    project_id: str
    slug: str  # 夹具或生成项目标识
    owner_id: str = ""
    state: BuildJobState = BuildJobState.SUBMITTED
    repair_round: int = 0
    quota: SandboxQuota = field(default_factory=SandboxQuota)
    image: str = ""
    diagnostics: list[str] = field(default_factory=list)
    test_report: str = ""
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def transition(self, to_state: BuildJobState) -> None:
        if not valid_transition(self.state, to_state):
            raise InvalidBuildTransitionError(self.state, to_state)
        self.state = to_state

    def add_diagnostic(self, entry: str) -> None:
        self.diagnostics.append(entry)
