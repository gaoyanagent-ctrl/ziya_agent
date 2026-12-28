"""构建服务（W09 应用层）：build 作业编排——准备、运行、测试、修复与成果采集。

流程（§M09）：SUBMITTED → PREPARING（依赖准备，独立受限阶段）→ RUNNING →
TESTING（预置测试）→（失败且轮次未尽）REPAIRING → RUNNING …… →
SUCCEEDED / FAILED（修复用尽，保留诊断）/ TIMED_OUT / CANCELLED /
SANDBOX_UNAVAILABLE（无合格执行节点，诚实拒绝）。

修复语义：两轮修复后仍失败保留失败记录（diagnostics + 测试报告）；
夹具的「修复」为带状态卷的重跑（flaky-demo 演示两轮内成功路径）；
模型驱动的自动代码修复随 E04 旅程接入（如实标记）。

成果采集：源码清单、测试报告、运行说明；artifact_sink 可注入
（E04 接线 LocalObjectStore + ArtifactRepository；测试用内存 sink）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from enum import Enum, auto

from atlas.domain.sandbox import (
    MAX_REPAIR_ROUNDS,
    BuildJob,
    BuildJobState,
    SandboxJobSpec,
    SandboxUnavailableError,
)
from atlas.ports.sandbox import SandboxExecutorPort

# 依赖准备：首版夹具仅允许标准库（dependencies 为空）；
# 批准源 + 锁文件的独立受限准备阶段随生成项目落地（如实标记）。
_DEPENDENCY_PREPARATION_UNAVAILABLE = "DEPENDENCY_PREPARATION_UNAVAILABLE"

ArtifactSink = Callable[[str, bytes], str]  # (filename, content) -> object_key


class _PhaseOutcome(Enum):
    """单阶段执行结果（应用层内部裁决）。"""

    OK = auto()  # 退出码 0
    RUN_FAILED = auto()  # 运行阶段非零退出
    TEST_FAILED = auto()  # 测试阶段非零退出（进入修复裁决）
    TERMINAL = auto()  # 终态已由执行器裁决定义（job.state 已迁移）


class BuildService:
    def __init__(
        self,
        executor: SandboxExecutorPort,
        *,
        poll_interval: float = 0.05,
        artifact_sink: ArtifactSink | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self._executor = executor
        self._poll_interval = poll_interval
        self._artifact_sink = artifact_sink
        self._clock = clock or (lambda: datetime.now(UTC))

    async def run_build(
        self,
        job: BuildJob,
        spec_factory: Callable[[str, int], SandboxJobSpec],
    ) -> BuildJob:
        """执行构建作业。spec_factory(job_id, repair_round) 生成基础作业规格。"""

        quota_violations = job.quota.validate()
        if quota_violations:
            job.add_diagnostic("配额违规：" + "；".join(quota_violations))
            job.transition(BuildJobState.FAILED)
            job.finished_at = self._clock()
            return job

        # 1. 准备阶段：依赖准备（首版仅标准库夹具）
        job.transition(BuildJobState.PREPARING)
        job.started_at = self._clock()
        base_spec = spec_factory(job.job_id, job.repair_round)
        if base_spec.dependencies:
            job.add_diagnostic(
                f"{_DEPENDENCY_PREPARATION_UNAVAILABLE}：依赖 {list(base_spec.dependencies)} 需要"
                "批准源 + 锁文件的独立受限准备阶段（未落地），拒绝运行"
            )
            job.transition(BuildJobState.FAILED)
            job.finished_at = self._clock()
            return job

        # 2. 运行 + 测试阶段（修复轮次内重跑）；工作区按作业共享，finally 统一销毁
        try:
            while True:
                run_outcome = await self._execute_phase(job, base_spec, phase="run")
                if run_outcome is _PhaseOutcome.TERMINAL:
                    job.finished_at = self._clock()
                    return job
                if run_outcome is _PhaseOutcome.RUN_FAILED:
                    job.transition(BuildJobState.FAILED)
                    job.finished_at = self._clock()
                    return job
                # 运行验证通过（退出码 0）
                if base_spec.test_args is None:
                    # 仅运行夹具：验证以退出码为准（§M09）
                    job.transition(BuildJobState.SUCCEEDED)
                    job.finished_at = self._clock()
                    return job
                job.transition(BuildJobState.TESTING)
                test_outcome = await self._execute_phase(job, base_spec, phase="test")
                if test_outcome is _PhaseOutcome.TERMINAL:
                    job.finished_at = self._clock()
                    return job
                if test_outcome is _PhaseOutcome.OK:
                    job.transition(BuildJobState.SUCCEEDED)
                    job.finished_at = self._clock()
                    return job

                # 测试失败：修复轮次裁决（两轮后仍失败保留失败记录）
                if job.repair_round >= MAX_REPAIR_ROUNDS:
                    job.add_diagnostic(
                        f"修复 {MAX_REPAIR_ROUNDS} 轮后仍失败，"
                        "保留失败记录（diagnostics + 测试报告）"
                    )
                    job.transition(BuildJobState.FAILED)
                    job.finished_at = self._clock()
                    return job
                job.repair_round += 1
                job.transition(BuildJobState.REPAIRING)
                job.add_diagnostic(f"进入修复轮次 {job.repair_round}/{MAX_REPAIR_ROUNDS}")
        finally:
            # 无论成功/失败/取消/超时/不可用：临时环境（工作区）必须销毁
            self._executor.destroy_workspace(job.job_id)

    async def _execute_phase(
        self, job: BuildJob, base_spec: SandboxJobSpec, *, phase: str
    ) -> _PhaseOutcome:
        """执行单一阶段；TERMINAL 时 job.state 已迁移。"""

        # RUNNING 语义：运行阶段自 PREPARING/REPAIRING 进入；测试阶段自 TESTING 保持
        if job.state in (BuildJobState.PREPARING, BuildJobState.REPAIRING):
            job.transition(BuildJobState.RUNNING)
        phase_job_id = f"{base_spec.job_id}-{phase}-r{job.repair_round}"
        spec = SandboxJobSpec(
            job_id=phase_job_id,
            image=base_spec.image,
            args=base_spec.args if phase == "run" else (base_spec.test_args or ()),
            quota=base_spec.quota,
            input_files=base_spec.input_files,
            dependencies=base_spec.dependencies,
            test_args=base_spec.test_args,
            workspace_key=base_spec.job_id,
        )
        try:
            executor_job_id = self._executor.submit(spec)
        except SandboxUnavailableError as exc:
            job.add_diagnostic(str(exc))
            job.transition(BuildJobState.SANDBOX_UNAVAILABLE)
            return _PhaseOutcome.TERMINAL
        except ValueError as exc:
            job.add_diagnostic(f"阶段 {phase} 作业规格非法：{exc}")
            job.transition(BuildJobState.FAILED)
            return _PhaseOutcome.TERMINAL
        except RuntimeError as exc:
            # 执行端异常（如 Docker 不可达）：诚实失败，不降级到不受隔离的执行路径
            job.add_diagnostic(f"阶段 {phase} 提交失败：{exc}")
            job.transition(BuildJobState.FAILED)
            return _PhaseOutcome.TERMINAL

        # 轮询状态（超时由执行器裁决：kill 进程树 + 销毁临时环境）
        while True:
            state = self._executor.status(executor_job_id)
            if state == "running":
                await asyncio.sleep(self._poll_interval)
                continue
            if state == "timeout":
                job.add_diagnostic(f"阶段 {phase} 执行超时：进程树已终止、临时环境已销毁")
                job.transition(BuildJobState.TIMED_OUT)
                return _PhaseOutcome.TERMINAL
            if state.startswith("exited:"):
                raw_code = state.split(":", 1)[1]
                exit_code = int(raw_code) if raw_code.lstrip("-").isdigit() else -1
                result = self._executor.collect(executor_job_id)
                if exit_code == 0:
                    if phase == "test":
                        # unittest -v 输出走 stderr：测试报告合并两路输出
                        job.test_report = "\n".join(
                            part for part in (result.stdout, result.stderr) if part.strip()
                        )
                    return _PhaseOutcome.OK
                job.add_diagnostic(
                    f"阶段 {phase} 退出码 {exit_code}：{_excerpt(result.stderr or result.stdout)}"
                )
                return _PhaseOutcome.RUN_FAILED if phase == "run" else _PhaseOutcome.TEST_FAILED
            # missing：作业丢失（执行器异常）——诚实失败
            job.add_diagnostic(f"阶段 {phase} 作业状态丢失（{state}）")
            job.transition(BuildJobState.FAILED)
            return _PhaseOutcome.TERMINAL

    async def cancel_build(self, job: BuildJob) -> BuildJob:
        """取消：终止进程树并销毁临时环境（执行器负责），作业置 CANCELLED。"""

        self._executor.cancel(job.job_id)
        self._executor.destroy_workspace(job.job_id)
        if job.state not in (
            BuildJobState.SUCCEEDED,
            BuildJobState.FAILED,
            BuildJobState.CANCELLED,
            BuildJobState.TIMED_OUT,
            BuildJobState.SANDBOX_UNAVAILABLE,
        ):
            job.transition(BuildJobState.CANCELLED)
            job.finished_at = self._clock()
        return job

    def collect_artifacts(self, job: BuildJob, files: Mapping[str, str], readme: str) -> list[str]:
        """成果采集：源码清单、测试报告、运行说明；返回 object_key 列表。"""

        if self._artifact_sink is None:
            return []
        keys: list[str] = []
        source_payload = "\n".join(
            f"# ===== {name} =====\n{content}" for name, content in sorted(files.items())
        )
        keys.append(
            self._artifact_sink(f"build-{job.job_id}-source.txt", source_payload.encode("utf-8"))
        )
        if job.test_report:
            keys.append(
                self._artifact_sink(
                    f"build-{job.job_id}-test-report.txt", job.test_report.encode("utf-8")
                )
            )
        keys.append(
            self._artifact_sink(f"build-{job.job_id}-run-instructions.md", readme.encode("utf-8"))
        )
        return keys


def _excerpt(text: str, limit: int = 400) -> str:
    cleaned = text.strip()
    return cleaned if len(cleaned) <= limit else cleaned[:limit] + "…"
