"""沙箱与构建单元测试（W09 / M09）：配额、状态机、修复轮次、诚实拒绝。

对照 §M09 冻结口径与 AT09 通过条件：越界不可达、超时清理、修复最多两轮、
失败保留诊断、无合格节点 SANDBOX_UNAVAILABLE。
"""

from __future__ import annotations

import asyncio

import pytest

from atlas.adapters.sandbox.unavailable import UnavailableSandboxExecutor
from atlas.application.build import BuildService
from atlas.domain.sandbox import (
    MAX_REPAIR_ROUNDS,
    BuildJob,
    BuildJobState,
    DisposalRecord,
    InvalidBuildTransitionError,
    SandboxJobResult,
    SandboxJobSpec,
    SandboxQuota,
    SandboxUnavailableError,
    valid_transition,
)


class FakeExecutor:
    """脚本化执行器替身：按 job_id 后缀裁决阶段结果。"""

    kind = "fake"

    def __init__(
        self,
        *,
        run_status: str = "exited:0",
        test_statuses: list[str] | None = None,
        unavailable: bool = False,
    ):
        self.run_status = run_status
        self.test_statuses = test_statuses or ["exited:0"]
        self.unavailable = unavailable
        self.submitted: list[SandboxJobSpec] = []
        self.killed: list[str] = []
        self._disposals: list[DisposalRecord] = []

    def submit(self, spec: SandboxJobSpec) -> str:
        if self.unavailable:
            raise SandboxUnavailableError()
        self.submitted.append(spec)
        return spec.job_id

    def status(self, job_id: str) -> str:
        if "-test-" in job_id:
            round_no = int(job_id.split("-r")[-1])
            index = min(round_no, len(self.test_statuses) - 1)
            return self.test_statuses[index]
        return self.run_status

    def cancel(self, job_id: str) -> bool:
        self.killed.append(job_id)
        self._disposals.append(
            DisposalRecord(job_id=job_id, container="fake", action="CANCEL_KILL", reason="测试取消")
        )
        return True

    def collect(self, job_id: str) -> SandboxJobResult:
        stdout = "Ran 4 tests\nOK" if "-test-" in job_id else "run ok"
        return SandboxJobResult(job_id=job_id, exit_code=0, stdout=stdout, destroyed=True)

    def disposal_records(self) -> list[DisposalRecord]:
        return list(self._disposals)

    def destroy_workspace(self, workspace_key: str) -> None:
        return None


def _spec_factory(
    *,
    test_args: tuple[str, ...] | None = ("python", "-m", "unittest", "discover"),
    dependencies: tuple[str, ...] = (),
):
    def factory(job_id: str, round_no: int) -> SandboxJobSpec:
        return SandboxJobSpec(
            job_id=job_id,
            image="python:3.12-slim",
            args=("python", "app.py"),
            input_files={"app.py": "print('ok')\n"},
            dependencies=dependencies,
            test_args=test_args,
        )

    return factory


def _job(**overrides) -> BuildJob:
    base = dict(
        job_id="11111111-1111-1111-1111-111111111111",
        task_id="",
        project_id="p1",
        slug="repair-demo",
    )
    base.update(overrides)
    return BuildJob(**base)


# -- 配额与状态机 -----------------------------------------------------------


def test_default_quota_passes() -> None:
    assert SandboxQuota().validate() == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("cpu", 2.0),
        ("memory_mb", 2048),
        ("pids", 129),
        ("tmp_disk_mb", 2048),
        ("timeout_seconds", 121.0),
        ("timeout_seconds", 0.0),
        ("output_limit_bytes", 2 * 1024 * 1024),
    ],
)
def test_quota_violations(field: str, value: object) -> None:
    quota = SandboxQuota(**{field: value})  # type: ignore[arg-type]
    assert quota.validate()


def test_state_machine_valid_chain() -> None:
    assert valid_transition(BuildJobState.SUBMITTED, BuildJobState.PREPARING)
    assert valid_transition(BuildJobState.PREPARING, BuildJobState.RUNNING)
    assert valid_transition(BuildJobState.RUNNING, BuildJobState.TESTING)
    assert valid_transition(BuildJobState.TESTING, BuildJobState.REPAIRING)
    assert valid_transition(BuildJobState.REPAIRING, BuildJobState.RUNNING)
    assert valid_transition(BuildJobState.RUNNING, BuildJobState.SUCCEEDED)
    assert not valid_transition(BuildJobState.SUCCEEDED, BuildJobState.RUNNING)
    assert not valid_transition(BuildJobState.SUBMITTED, BuildJobState.SUCCEEDED)


def test_invalid_transition_raises() -> None:
    job = _job()
    with pytest.raises(InvalidBuildTransitionError):
        job.transition(BuildJobState.SUCCEEDED)


# -- 构建流程 ---------------------------------------------------------------


def test_build_success_with_tests() -> None:
    executor = FakeExecutor()
    service = BuildService(executor, poll_interval=0.0)
    job = _job()
    result = asyncio.run(service.run_build(job, _spec_factory()))
    assert result.state is BuildJobState.SUCCEEDED
    assert result.repair_round == 0
    assert "Ran 4 tests" in result.test_report
    phases = [spec.job_id for spec in executor.submitted]
    assert any("-run-r0" in phase for phase in phases)
    assert any("-test-r0" in phase for phase in phases)


def test_build_run_only_fixture() -> None:
    executor = FakeExecutor()
    service = BuildService(executor, poll_interval=0.0)
    job = _job()
    result = asyncio.run(service.run_build(job, _spec_factory(test_args=None)))
    assert result.state is BuildJobState.SUCCEEDED
    assert len(executor.submitted) == 1  # 仅运行阶段
    assert "-run-" in executor.submitted[0].job_id


def test_repair_rounds_exhausted_keeps_diagnostics() -> None:
    executor = FakeExecutor(test_statuses=["exited:1", "exited:1", "exited:1"])
    service = BuildService(executor, poll_interval=0.0)
    job = _job()
    result = asyncio.run(service.run_build(job, _spec_factory()))
    assert result.state is BuildJobState.FAILED
    assert result.repair_round == MAX_REPAIR_ROUNDS
    test_phases = [spec for spec in executor.submitted if "-test-" in spec.job_id]
    assert len(test_phases) == MAX_REPAIR_ROUNDS + 1  # 初始 + 两轮修复
    assert any("修复" in entry and "保留失败记录" in entry for entry in result.diagnostics)


def test_repair_success_within_two_rounds() -> None:
    executor = FakeExecutor(test_statuses=["exited:1", "exited:0"])
    service = BuildService(executor, poll_interval=0.0)
    job = _job()
    result = asyncio.run(service.run_build(job, _spec_factory()))
    assert result.state is BuildJobState.SUCCEEDED
    assert result.repair_round == 1


def test_timeout_terminal() -> None:
    executor = FakeExecutor(run_status="timeout")
    service = BuildService(executor, poll_interval=0.0)
    job = _job()
    result = asyncio.run(service.run_build(job, _spec_factory()))
    assert result.state is BuildJobState.TIMED_OUT
    assert any("超时" in entry for entry in result.diagnostics)


def test_run_failed() -> None:
    executor = FakeExecutor(run_status="exited:1")
    service = BuildService(executor, poll_interval=0.0)
    job = _job()
    result = asyncio.run(service.run_build(job, _spec_factory()))
    assert result.state is BuildJobState.FAILED
    assert any("退出码 1" in entry for entry in result.diagnostics)


def test_unavailable_executor_honest_rejection() -> None:
    service = BuildService(UnavailableSandboxExecutor(), poll_interval=0.0)
    job = _job()
    result = asyncio.run(service.run_build(job, _spec_factory()))
    assert result.state is BuildJobState.SANDBOX_UNAVAILABLE  # 诚实拒绝，不降级执行
    assert any("SANDBOX_UNAVAILABLE" in entry for entry in result.diagnostics)


def test_dependencies_refused_without_preparation_stage() -> None:
    executor = FakeExecutor()
    service = BuildService(executor, poll_interval=0.0)
    job = _job()
    result = asyncio.run(service.run_build(job, _spec_factory(dependencies=("requests",))))
    assert result.state is BuildJobState.FAILED
    assert any("DEPENDENCY_PREPARATION_UNAVAILABLE" in entry for entry in result.diagnostics)
    assert executor.submitted == []  # 准备阶段即拒绝，未触达执行器


def test_job_quota_violation_fails_before_prepare() -> None:
    executor = FakeExecutor()
    service = BuildService(executor, poll_interval=0.0)
    job = _job(quota=SandboxQuota(cpu=99.0))
    result = asyncio.run(service.run_build(job, _spec_factory()))
    assert result.state is BuildJobState.FAILED
    assert any("配额违规" in entry for entry in result.diagnostics)


def test_cancel_build() -> None:
    executor = FakeExecutor()
    service = BuildService(executor, poll_interval=0.0)
    job = _job()
    job.transition(BuildJobState.PREPARING)
    job.transition(BuildJobState.RUNNING)
    result = asyncio.run(service.cancel_build(job))
    assert result.state is BuildJobState.CANCELLED
    assert executor.killed  # 进程树终止已请求
    assert executor.disposal_records()  # 销毁记录


def test_artifact_collection_with_sink() -> None:
    stored: dict[str, bytes] = {}

    def sink(filename: str, content: bytes) -> str:
        stored[filename] = content
        return f"objects/{filename}"

    executor = FakeExecutor()
    service = BuildService(executor, poll_interval=0.0, artifact_sink=sink)
    job = _job()
    asyncio.run(service.run_build(job, _spec_factory()))
    keys = service.collect_artifacts(job, {"app.py": "print(1)"}, "# 运行说明")
    assert len(keys) == 3  # 源码清单 + 测试报告 + 运行说明
    assert any("test-report" in key for key in keys)
    assert len(stored) == 3


def test_artifact_collection_run_only_has_no_test_report() -> None:
    stored: dict[str, bytes] = {}

    def sink(filename: str, content: bytes) -> str:
        stored[filename] = content
        return f"objects/{filename}"

    executor = FakeExecutor()
    service = BuildService(executor, poll_interval=0.0, artifact_sink=sink)
    job = _job()
    asyncio.run(service.run_build(job, _spec_factory(test_args=None)))
    keys = service.collect_artifacts(job, {"app.py": "print(1)"}, "# 说明")
    assert len(keys) == 2  # 无测试报告
    assert not any("test-report" in key for key in keys)
