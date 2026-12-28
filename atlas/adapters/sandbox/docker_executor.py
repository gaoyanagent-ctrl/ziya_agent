"""Docker 沙箱执行器（W09 交付物：执行端协议实现 + 隔离配置 + 销毁记录）。

隔离原语（§M09 配额与断网冻结）：
- --network=none（默认断网；依赖在独立受限阶段准备，不在运行容器内联网）
- --memory / --cpus / --pids-limit / --tmpfs size（资源限额）
- --cap-drop=ALL、--security-opt=no-new-privileges（最小特权）
- 只读输入挂载（:ro）+ 独立 rw 状态卷；不挂载宿主 shell、Docker socket、
  数据库、用户目录或云端凭据
- 超时/取消：docker kill 终止进程树（容器内全部进程）+ 销毁临时环境 + 销毁记录

诚实边界（§M09 + W00 回退）：普通容器单独使用不作为运行不受信代码的充分
隔离。本执行器仅承载仓库内已审核的固定夹具（fixtures/sandbox/）；
模型生成的不受信代码需要独立隔离虚机或经批准的沙箱节点，合格节点缺位时
BuildService 返回 SANDBOX_UNAVAILABLE（build 任务功能开关默认关闭）。
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

from atlas.domain.sandbox import (
    DisposalRecord,
    SandboxJobResult,
    SandboxJobSpec,
    SandboxQuota,
)

CONTAINER_PREFIX = "atlas-sbx-"


class DockerSandboxExecutor:
    """Docker CLI 执行器：夹具作业的提交、状态、取消、采集与销毁记录。"""

    kind = "docker"

    def __init__(self, *, docker_bin: str = "docker", work_root: Path | None = None):
        self._docker = docker_bin
        self._work_root = (
            Path(work_root) if work_root else Path(tempfile.gettempdir()) / "atlas-sandbox"
        )
        self._jobs: dict[str, _JobContext] = {}
        self._disposals: list[DisposalRecord] = []

    # -- 内部 ---------------------------------------------------------------

    def _run(self, args: list[str], *, check: bool = False) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self._docker, *args], capture_output=True, text=True, check=check, timeout=60
        )

    def _container(self, job_id: str) -> str:
        return CONTAINER_PREFIX + job_id

    def _stage(self, spec: SandboxJobSpec) -> tuple[Path, Path]:
        """只读输入清单与状态卷落宿主工作区目录。

        工作区按 workspace_key（构建作业）共享：输入文件幂等覆写，状态卷跨
        阶段与修复轮次保留（§M09 临时环境语义），由 destroy_workspace 统一销毁。
        """

        base = self._work_root / (spec.workspace_key or spec.job_id)
        read_dir = base / "input"
        state_dir = base / "state"
        read_dir.mkdir(parents=True, exist_ok=True)
        state_dir.mkdir(parents=True, exist_ok=True)  # 状态卷保留：不清空
        # 容器以 --cap-drop=ALL 运行（root 无 DAC_OVERRIDE）：状态卷需宿主可写位，
        # 否则容器内 root 无法写入。工作区为临时目录，作业结束后整体销毁。
        state_dir.chmod(0o777)
        for rel_path, content in spec.input_files.items():
            target = read_dir / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        return read_dir, state_dir

    def destroy_workspace(self, workspace_key: str) -> None:
        """销毁构建作业工作区（临时环境）：构建结束/取消/超时后调用。"""

        base = self._work_root / workspace_key
        existed = base.is_dir()
        if existed:
            shutil.rmtree(base, ignore_errors=True)
        self._disposals.append(
            DisposalRecord(
                job_id=workspace_key,
                container="(workspace)",
                action="WORKSPACE_DESTROYED" if existed else "WORKSPACE_EMPTY",
                reason="构建作业结束，临时环境销毁" if existed else "工作区不存在（未执行）",
                at=datetime.now(UTC),
            )
        )

    def _record_disposal(self, job_id: str, action: str, reason: str) -> None:
        self._disposals.append(
            DisposalRecord(
                job_id=job_id,
                container=self._container(job_id),
                action=action,
                reason=reason,
                at=datetime.now(UTC),
            )
        )

    def _cap(self, text: str, limit: int) -> tuple[str, bool]:
        data = text.encode("utf-8")
        if len(data) <= limit:
            return text, False
        return data[:limit].decode("utf-8", errors="ignore"), True

    # -- 端口实现 -----------------------------------------------------------

    def submit(self, spec: SandboxJobSpec) -> str:
        quota_violations = spec.quota.validate()
        if quota_violations:
            raise ValueError("配额违规：" + "；".join(quota_violations))
        container = self._container(spec.job_id)
        read_dir, state_dir = self._stage(spec)
        quota: SandboxQuota = spec.quota
        command = " ".join(_quote(part) for part in spec.args)
        run_args = [
            "run",
            "-d",
            "--name",
            container,
            "--network=none",
            f"--memory={quota.memory_mb}m",
            f"--cpus={quota.cpu}",
            f"--pids-limit={quota.pids}",
            "--stop-timeout=5",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            f"--tmpfs=/tmp:size={quota.tmp_disk_mb}m,rw",
            "-v",
            f"{read_dir}:/work:ro",
            "-v",
            f"{state_dir}:/state:rw",
            "-w",
            "/work",
            spec.image,
            "sh",
            "-c",
            command,
        ]
        result = self._run(run_args)
        if result.returncode != 0:
            raise RuntimeError(f"沙箱容器启动失败：{result.stderr.strip()}")
        self._jobs[spec.job_id] = _JobContext(
            spec=spec, submitted_at=datetime.now(UTC), read_dir=read_dir, state_dir=state_dir
        )
        return spec.job_id

    def status(self, job_id: str) -> str:
        context = self._jobs.get(job_id)
        if context is None:
            return "missing"
        container = self._container(job_id)
        inspect = self._run(["inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", container])
        if inspect.returncode != 0:
            return "missing"
        state, _, exit_code = inspect.stdout.strip().partition(" ")
        if state == "running":
            elapsed = (datetime.now(UTC) - context.submitted_at).total_seconds()
            if elapsed > context.spec.quota.timeout_seconds:
                self._kill(
                    job_id,
                    "TIMEOUT_KILL",
                    f"执行超时（>{context.spec.quota.timeout_seconds}s），终止进程树",
                )
                return "timeout"
            return "running"
        if state == "exited":
            return f"exited:{exit_code.strip()}"
        return state

    def cancel(self, job_id: str) -> bool:
        return self._kill(job_id, "CANCEL_KILL", "任务取消：终止进程树并销毁临时环境")

    def _kill(self, job_id: str, action: str, reason: str) -> bool:
        container = self._container(job_id)
        result = self._run(["kill", container])
        self._record_disposal(job_id, action, reason)
        self._destroy(job_id)
        return result.returncode == 0

    def _destroy(self, job_id: str) -> None:
        """删除阶段容器（若在）；工作区由 destroy_workspace 统一销毁。"""

        self._run(["rm", "-f", self._container(job_id)])

    def collect(self, job_id: str) -> SandboxJobResult:
        context = self._jobs.pop(job_id, None)
        container = self._container(job_id)
        # 先取退出码与日志，再销毁（采集即销毁）
        existed = self._run(["inspect", container]).returncode == 0
        exit_code: int | None = None
        if existed:
            code_inspect = self._run(["inspect", "-f", "{{.State.ExitCode}}", container])
            raw_code = code_inspect.stdout.strip() if code_inspect.returncode == 0 else ""
            if raw_code.lstrip("-").isdigit():
                exit_code = int(raw_code)
        logs = self._run(["logs", container])
        stdout_raw = logs.stdout if logs.returncode == 0 else ""
        stderr_raw = logs.stderr if logs.returncode == 0 else ""
        quota = context.spec.quota if context else SandboxQuota()
        stdout, stdout_truncated = self._cap(stdout_raw, quota.output_limit_bytes)
        stderr, stderr_truncated = self._cap(stderr_raw, quota.output_limit_bytes)
        self._destroy(job_id)
        if existed:
            self._record_disposal(job_id, "DESTROYED", "作业采集完成，临时环境销毁")
        return SandboxJobResult(
            job_id=job_id,
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            stdout_truncated=stdout_truncated,
            stderr_truncated=stderr_truncated,
            destroyed=True,
        )

    def disposal_records(self) -> list[DisposalRecord]:
        return list(self._disposals)


class _JobContext:
    def __init__(
        self, spec: SandboxJobSpec, submitted_at: datetime, read_dir: Path, state_dir: Path
    ):
        self.spec = spec
        self.submitted_at = submitted_at
        self.read_dir = read_dir
        self.state_dir = state_dir


def _quote(part: str) -> str:
    """参数数组 → shell 安全单引号（禁止注入；M09 参数数组语义）。"""

    return "'" + part.replace("'", "'''") + "'"


def new_job_id() -> str:
    return str(uuid.uuid4())
