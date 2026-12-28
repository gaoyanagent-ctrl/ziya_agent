"""集成测试：AT09 开发与沙箱（真实 Docker 执行器 + 仓库内已审核夹具）。

场景来源：Atlas-03 AT09 操作与通过条件——生成 Demo 的测试验证（夹具代位）、
超时进程清理、越界路径不可达、断网、两轮修复仍失败保留诊断、销毁记录。
诚实边界：夹具为已审核固定代码；模型生成不受信代码需合格隔离节点
（SANDBOX_UNAVAILABLE 回退，issue #6）。Docker 不可用时跳过（如实标记）。
"""

from __future__ import annotations

import asyncio
import subprocess
import time
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from atlas.adapters.sandbox.docker_executor import DockerSandboxExecutor
from atlas.adapters.sandbox.fixtures import (
    DEFAULT_IMAGE,
    FIXTURE_COMMANDS,
    load_fixture_files,
    load_fixture_readme,
)
from atlas.adapters.sandbox.repository import SqlBuildRunRepository
from atlas.application.build import BuildService
from atlas.domain.sandbox import (
    BuildJob,
    BuildJobState,
    SandboxJobSpec,
    SandboxQuota,
)

pytestmark = pytest.mark.integration


def _docker_available() -> bool:
    try:
        result = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=15)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _docker_available(), reason="Docker 不可用（隔离节点缺失，issue #6）"),
]


def _spec_factory(slug: str, *, timeout_seconds: float = 60.0):
    run_args, test_args = FIXTURE_COMMANDS[slug]

    def factory(job_id: str, round_no: int) -> SandboxJobSpec:
        return SandboxJobSpec(
            job_id=job_id,
            image=DEFAULT_IMAGE,
            args=run_args,
            quota=SandboxQuota(timeout_seconds=timeout_seconds),
            input_files=load_fixture_files(slug),
            test_args=test_args,
        )

    return factory


def _job(slug: str) -> BuildJob:
    return BuildJob(
        job_id=str(uuid.uuid4()),
        task_id="",
        project_id="p-w09",
        slug=slug,
        image=DEFAULT_IMAGE,
    )


def test_at09_repair_demo_build_succeeds() -> None:
    """AT09：维修 Demo 构建——运行 + 预置测试验证新增与筛选，成果采集完整。"""

    stored: dict[str, bytes] = {}

    def sink(filename: str, content: bytes) -> str:
        stored[filename] = content
        return f"objects/{filename}"

    executor = DockerSandboxExecutor()
    service = BuildService(executor, artifact_sink=sink)
    job = _job("repair-demo")
    result = asyncio.run(service.run_build(job, _spec_factory("repair-demo")))
    assert result.state is BuildJobState.SUCCEEDED
    assert "Ran 4 tests" in result.test_report
    assert "OK" in result.test_report
    keys = service.collect_artifacts(
        result, load_fixture_files("repair-demo"), load_fixture_readme("repair-demo")
    )
    assert len(keys) == 3  # 源码清单 + 测试报告 + 运行说明
    assert any(b"filter_by_status" in content for content in stored.values())
    # 销毁记录：阶段容器（run + test）各销毁一次 + 工作区统一销毁
    disposals = executor.disposal_records()
    actions = [record.action for record in disposals]
    assert actions.count("DESTROYED") >= 2
    assert "WORKSPACE_DESTROYED" in actions
    # 无残留容器
    leftover = subprocess.run(
        ["docker", "ps", "-a", "--filter", "name=atlas-sbx-", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert leftover.stdout.strip() == ""


def test_at09_timeout_process_cleanup() -> None:
    """AT09：超时程序——进程树终止、临时环境销毁、销毁记录 TIME OUT_KILL。"""

    executor = DockerSandboxExecutor()
    service = BuildService(executor, poll_interval=0.05)
    job = _job("timeout-demo")
    result = asyncio.run(service.run_build(job, _spec_factory("timeout-demo", timeout_seconds=1.0)))
    assert result.state is BuildJobState.TIMED_OUT
    assert any("超时" in entry for entry in result.diagnostics)
    disposals = executor.disposal_records()
    assert any(record.action == "TIMEOUT_KILL" for record in disposals)
    assert any(record.action == "WORKSPACE_DESTROYED" for record in disposals)
    # 容器已销毁（进程树终止）
    leftover = subprocess.run(
        ["docker", "ps", "-a", "--filter", "name=atlas-sbx-", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert leftover.stdout.strip() == ""


def test_at09_network_blocked_by_default() -> None:
    """AT09：请求外部网络——--network=none 断网生效（探测夹具退出码 0）。"""

    executor = DockerSandboxExecutor()
    run_args, _ = FIXTURE_COMMANDS["net-probe"]
    spec = SandboxJobSpec(
        job_id=str(uuid.uuid4()),
        image=DEFAULT_IMAGE,
        args=run_args,
        quota=SandboxQuota(timeout_seconds=30.0),
        input_files=load_fixture_files("net-probe"),
    )
    job_id = executor.submit(spec)
    # 轮询至结束
    for _ in range(600):
        state = executor.status(job_id)
        if state.startswith("exited:") or state == "timeout":
            break
        time.sleep(0.05)
    result = executor.collect(job_id)
    assert result.exit_code == 0
    assert "NETWORK_BLOCKED" in result.stdout
    assert result.destroyed


def test_at09_path_isolation() -> None:
    """AT09：尝试读取无权路径——宿主文件系统不可达、/work 只读。"""

    executor = DockerSandboxExecutor()
    run_args, _ = FIXTURE_COMMANDS["path-probe"]
    spec = SandboxJobSpec(
        job_id=str(uuid.uuid4()),
        image=DEFAULT_IMAGE,
        args=run_args,
        quota=SandboxQuota(timeout_seconds=30.0),
        input_files=load_fixture_files("path-probe"),
    )
    job_id = executor.submit(spec)
    for _ in range(600):
        state = executor.status(job_id)
        if state.startswith("exited:") or state == "timeout":
            break
        time.sleep(0.05)
    result = executor.collect(job_id)
    assert result.exit_code == 0
    assert "PATH_ISOLATED" in result.stdout
    assert "ISOLATION_FAILURE" not in result.stdout


def test_at09_two_repair_rounds_still_fail_keeps_diagnostics() -> None:
    """AT09：模拟两个修复循环仍失败——修复最多两轮，失败保留诊断。

    用 repair-demo 的预置测试无法失败，故以「测试命令必然失败」的规格代位：
    测试阶段指向不存在的测试目录（unittest discover 失败），验证轮次上限。
    """

    executor = DockerSandboxExecutor()
    service = BuildService(executor, poll_interval=0.05)
    job = _job("repair-demo")

    def failing_test_factory(job_id: str, round_no: int) -> SandboxJobSpec:
        spec = _spec_factory("repair-demo")(job_id, round_no)
        return SandboxJobSpec(
            job_id=spec.job_id,
            image=spec.image,
            args=spec.args,
            quota=spec.quota,
            input_files=spec.input_files,
            test_args=("python", "-m", "unittest", "discover", "-s", "no_such_dir"),
        )

    result = asyncio.run(service.run_build(job, failing_test_factory))
    assert result.state is BuildJobState.FAILED
    assert result.repair_round == 2
    assert any("修复 2 轮后仍失败" in entry for entry in result.diagnostics)
    assert any("退出码" in entry for entry in result.diagnostics)  # 失败记录保留


def test_at09_repair_success_within_two_rounds() -> None:
    """AT09：两轮内修复成功——flaky-demo 首轮失败、修复轮次通过。"""

    executor = DockerSandboxExecutor()
    service = BuildService(executor, poll_interval=0.05)
    job = _job("flaky-demo")
    result = asyncio.run(service.run_build(job, _spec_factory("flaky-demo")))
    assert result.state is BuildJobState.SUCCEEDED
    assert result.repair_round == 1
    assert "Ran 1 test" in result.test_report


def test_at09_persistence_and_disposal_records(engine: Engine) -> None:
    """build_runs 与 sandbox_disposals 持久化（迁移 0007）。"""

    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    with factory() as db:
        repository = SqlBuildRunRepository(db)
        job = _job("repair-demo")
        job.transition(BuildJobState.PREPARING)
        job.image = DEFAULT_IMAGE
        asyncio.run(repository.upsert(job))
        job.transition(BuildJobState.RUNNING)
        job.add_diagnostic("持久化验证")
        asyncio.run(repository.upsert(job))
        row = asyncio.run(repository.get(job.job_id))
        assert row is not None
        assert row.state == "RUNNING"
        assert row.diagnostics == ["持久化验证"]
        assert row.repair_round == 0
        from datetime import UTC, datetime

        from atlas.domain.sandbox import DisposalRecord

        records = [
            DisposalRecord(
                job_id=job.job_id,
                container="atlas-sbx-x",
                action="DESTROYED",
                reason="测试",
                at=datetime.now(UTC),
            )
        ]
        asyncio.run(repository.record_disposals(records))
        disposals = asyncio.run(repository.list_disposals_for_job(job.job_id))
        assert len(disposals) == 1
        assert disposals[0].action == "DESTROYED"
        # 清理：TRUNCATE 由夹具处理，此处显式删除验证写入路径
        db.execute(
            text("DELETE FROM app.sandbox_disposals WHERE job_id = :jid"), {"jid": job.job_id}
        )
        db.execute(text("DELETE FROM app.build_runs WHERE id = :jid"), {"jid": job.job_id})
        db.commit()
