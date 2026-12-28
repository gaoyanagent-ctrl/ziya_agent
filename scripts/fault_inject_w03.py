"""W03 故障注入脚本：AT03 场景验证（dev 库；回收器与 Worker 为真实子进程）。

用法：
    uv run python scripts/fault_inject_w03.py [--no-dump]

场景对应 Atlas-03 AT03 操作：
  阶段 1  模拟强停：进程内 Worker-1 领取任务 A（3 步），第一步事件入库后
          异常传出图（等价 SIGKILL：不写状态、不释放租约）。
  阶段 2  提交重任务 B；真实回收器子进程处置 A 的过期租约；
          真实 Worker-2 子进程重新领取 A → 检查点恢复（s1 不重做），再执行 B。
  阶段 3  旧执行器（epoch=1）尝试提交进度 → fencing 拒绝。
  阶段 4  暂停/恢复：真实 Worker-4 领取 C，在只读重试退避窗口内 PAUSE →
          不启动新工具 → PAUSED；RESUME 后 Worker-5 从检查点完成。

诚实标记：
  - 强停为进程内模拟（异常语义等价 SIGKILL）；回收器与全部恢复/暂停
    Worker 均为真实子进程，所有提交均经真实数据库。
  - 阶段 1 使用 3 秒短租约加速演示；生产冻结配置为租约 60 秒 + 扫描 15 秒
    < 120 秒（集成测试断言）。阶段 2 实测上报「崩溃 → 可重领取」耗时。
  - 工具执行为确定性假工具（模拟执行）；真实工具网关与回执随 W07 接入。

节点事件：结束时将三个任务的 task_events 导出到
docs/examples/w03-node-events.jsonl（真实运行数据；--no-dump 关闭）。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from atlas.adapters.clock import SystemClock
from atlas.adapters.db import make_engine
from atlas.adapters.repositories import (
    SqlIdempotencyRepository,
    SqlOperationRepository,
    SqlProjectRepository,
    SqlRunRepository,
    SqlTaskEventRepository,
    SqlTaskRepository,
)
from atlas.application.execution import ExecutionService, LeaseLostError
from atlas.application.task import TaskService
from atlas.domain.policy import POLICY_VERSION
from atlas.domain.task import TaskCommand, TaskStatus
from atlas.graphs.checkpoints import close_checkpointer, make_checkpointer
from atlas.graphs.graph import build_graph
from atlas.graphs.runtime import CONTROL_OK, GraphRuntime
from atlas.ports.execution import LeaseClaim
from atlas.ports.task import TaskRecord

PY = sys.executable
#: 演示短租约（秒）；生产冻结配置为 60 秒（Atlas-02 §3.2 第 1 条）
LEASE_DEMO_SECONDS = 3
OWNER_LOGIN = "gaoyan"


class CrashSignal(Exception):
    """模拟进程强停：异常传出图，不写状态、不释放租约。"""


class Report:
    """阶段结果记录：打印 ✓/✗，存在失败项时退出码非零。"""

    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def record(self, name: str, ok: bool, detail: str = "") -> None:
        self.rows.append((name, ok, detail))
        mark = "✓" if ok else "✗"
        line = f"[{mark}] {name}"
        if detail:
            line += " — " + detail
        print(line, flush=True)

    @property
    def failed(self) -> bool:
        return any(not ok for _, ok, _ in self.rows)

    def summary(self) -> None:
        print()
        print("=" * 62)
        total = len(self.rows)
        passed = sum(1 for _, ok, _ in self.rows if ok)
        print(f"W03 故障注入：{passed}/{total} 项通过")
        if self.failed:
            print("结果：失败（见上方 ✗ 项）")
        else:
            print("结果：全部通过（模拟/真实标记见脚本 docstring 诚实标记）")


def scalar(engine: Any, sql: str, params: dict) -> Any:
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def task_status(engine: Any, task_id: str) -> str:
    return str(scalar(engine, "SELECT status FROM app.tasks WHERE id = :id", {"id": task_id}))


def task_version(engine: Any, task_id: str) -> int:
    return int(scalar(engine, "SELECT version FROM app.tasks WHERE id = :id", {"id": task_id}))


def step_events(engine: Any, task_id: str) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT payload FROM app.task_events "
                "WHERE task_id = :id AND type = 'step' ORDER BY seq",
            ),
            {"id": task_id},
        ).all()
    out: list[dict] = []
    for (payload,) in rows:
        out.append(payload if isinstance(payload, dict) else json.loads(payload))
    return out


async def wait_for(predicate: Callable[[], bool], *, timeout: float, interval: float = 0.1) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return predicate()


@dataclass
class Services:
    """脚本进程内服务束（与 Worker 同构的事务纪律）。"""

    engine: Any
    owner_id: str

    def __post_init__(self) -> None:
        self.db = sessionmaker(bind=self.engine, expire_on_commit=False)()
        self.tasks = SqlTaskRepository(self.db)
        self.runs = SqlRunRepository(self.db)
        self.events = SqlTaskEventRepository(self.db)
        self.task_service = TaskService(
            tasks=self.tasks,
            events=self.events,
            idempotency=SqlIdempotencyRepository(self.db),
            projects=SqlProjectRepository(self.db),
            runs=self.runs,
            clock=SystemClock(),
            db=self.db,
        )
        self.execution = ExecutionService(
            tasks=self.tasks,
            runs=self.runs,
            events=self.events,
            operations=SqlOperationRepository(self.db),
            clock=SystemClock(),
            db=self.db,
        )

    def close(self) -> None:
        self.db.close()


def plan_goal(*steps: dict) -> str:
    return json.dumps({"plan": list(steps)}, ensure_ascii=False)


async def create_task(svc: Services, goal: str, *, kind: str = "research") -> TaskRecord:
    now = datetime.now(UTC)
    project = await SqlProjectRepository(svc.db).ensure_default(svc.owner_id)
    task = TaskRecord(
        id=str(uuid.uuid4()),
        owner_id=svc.owner_id,
        project_id=project.id,
        kind=kind,
        goal=goal,
        status=TaskStatus.QUEUED,
        version=1,
        privacy="private",
        priority=0,
        available_at=now,
        parent_id=None,
        created_at=now,
        updated_at=now,
    )
    await svc.tasks.add(task)
    svc.db.commit()
    return task


async def spawn(env: dict, *argv: str) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        *argv,
        cwd=REPO_ROOT,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )


async def phase1_crash(database_url: str, engine: Any, svc: Services, report: Report) -> dict:
    """模拟强停：领取 A → s1 事件入库后异常传出图（不写状态、不释放租约）。"""
    plan = [
        {"step_id": "s1", "tool": "fake.echo", "args": {"text": "one"}},
        {"step_id": "s2", "tool": "fake.echo", "args": {"text": "two"}},
        {"step_id": "s3", "tool": "fake.echo", "args": {"text": "three"}},
    ]
    task_a = await create_task(svc, plan_goal(*plan))
    saver = await make_checkpointer(database_url)
    try:
        claim = await svc.execution.claim_next("fault-worker-1", lease_seconds=LEASE_DEMO_SECONDS)
        if claim is None:
            report.record("阶段 1：Worker-1 领取任务 A", False, "无候选任务")
            return {}
        report.record(
            "阶段 1：Worker-1 领取任务 A",
            claim.task.id == task_a.id,
            f"短租约 {LEASE_DEMO_SECONDS}s（演示加速；生产冻结 60s）",
        )
        count = {"n": 0}

        async def emit_step(event: dict) -> None:
            await svc.execution.save_progress(
                claim,
                checkpoint_ref="langgraph:" + claim.run.id,
                remaining_steps=event.get("remaining_steps"),
                step_event=event,
            )

        async def check_control() -> str:
            count["n"] += 1
            if count["n"] >= 2:
                raise CrashSignal()  # 第一步完成后强停
            return CONTROL_OK

        runtime = GraphRuntime(emit_step=emit_step, check_control=check_control, now=datetime.now)
        graph = build_graph(runtime, checkpointer=saver)
        config = {"configurable": {"thread_id": claim.run.id}, "recursion_limit": 160}
        initial = {
            "task_id": task_a.id,
            "run_id": claim.run.id,
            "graph_version": claim.run.graph_version,
            "owner_id": svc.owner_id,
            "project_id": task_a.project_id,
            "kind": task_a.kind,
            "goal": task_a.goal,
            "policy_version": POLICY_VERSION,
            "plan": plan,
            "cursor": 0,
            "context_refs": [],
            "tool_result_refs": [],
            "errors": [],
            "deadline": time.time() + 1800,
        }
        crashed = False
        try:
            await graph.ainvoke(initial, config)
        except CrashSignal:
            crashed = True
        evs = step_events(engine, task_a.id)
        s1_saved = any(e.get("step_id") == "s1" for e in evs)
        status = task_status(engine, task_a.id)
        report.record(
            "阶段 1：第一步完成后异常传出图（模拟 SIGKILL）",
            crashed and s1_saved,
            f"s1 事件入库={s1_saved}，任务状态={status}",
        )
        report.record(
            "阶段 1：任务保持 RUNNING（租约由已死执行器持有）",
            status == "RUNNING",
        )
        return {
            "task_a": task_a,
            "run_id": claim.run.id,
            "crash_at": time.monotonic(),
        }
    finally:
        await close_checkpointer(saver)


async def phase2_recover(env: dict, engine: Any, svc: Services, report: Report, info: dict) -> None:
    """真实回收器 + 真实 Worker-2：A 检查点恢复（s1 不重做）；重任务 B 执行。"""
    plan_b = [{"step_id": "h1", "tool": "fake.heavy_build", "args": {"target": "demo"}}]
    task_b = await create_task(svc, plan_goal(*plan_b), kind="build")
    report.record("阶段 2：重任务 B 已提交（QUEUED）", task_b.status is TaskStatus.QUEUED)
    info["task_b"] = task_b

    # 等待 A 的演示短租约过期
    await asyncio.sleep(LEASE_DEMO_SECONDS + 0.7)

    # 真实回收器子进程
    proc = await spawn(env, PY, "-m", "apps.worker.reclaimer", "--once")
    stdout, _ = await proc.communicate()
    report.record(
        "阶段 2：回收器子进程正常退出",
        proc.returncode == 0,
        stdout.decode(errors="replace").strip().splitlines()[-1][:100] if stdout else "",
    )
    status_a = task_status(engine, info["task_a"].id)
    elapsed_requeue = time.monotonic() - info["crash_at"]
    report.record(
        "阶段 2：A 租约被回收后重新入队（RETRY_WAIT）",
        status_a == "RETRY_WAIT",
        f"状态={status_a}",
    )
    report.record(
        "阶段 2：120 秒内重新取得可恢复任务（AT03 通过条件）",
        elapsed_requeue < 120,
        f"崩溃 → 可重领取实测 {elapsed_requeue:.1f}s（演示短租约；生产 60+15<120）",
    )

    # 真实 Worker-2：恢复 A（epoch=2）+ 执行 B
    proc2 = await spawn(
        env, PY, "-m", "apps.worker.worker", "--worker-id", "fault-worker-2", "--max-runs", "2"
    )
    stdout2, _ = await proc2.communicate()
    status_a2 = task_status(engine, info["task_a"].id)
    evs = step_events(engine, info["task_a"].id)
    ids = sorted({str(e.get("step_id")) for e in evs})
    s1_count = sum(1 for e in evs if e.get("step_id") == "s1")
    report.record(
        "阶段 2：Worker-2 恢复执行 A 成功（SUCCEEDED）",
        status_a2 == "SUCCEEDED",
        f"状态={status_a2}",
    )
    report.record(
        "阶段 2：已完成动作不重做（s1 事件恰一次）",
        s1_count == 1,
        f"s1 事件数={s1_count}",
    )
    report.record(
        "阶段 2：恢复自检查点继续（s2/s3 执行）",
        ids == ["s1", "s2", "s3"],
        f"步骤事件={ids}",
    )
    status_b = task_status(engine, task_b.id)
    report.record(
        "阶段 2：重任务 B 执行成功（heavy 槽位获取/释放）",
        status_b == "SUCCEEDED",
        f"状态={status_b}",
    )


async def phase3_fencing(engine: Any, svc: Services, report: Report, info: dict) -> None:
    """旧执行器（epoch=1）尝试提交进度 → fencing 拒绝（旧提交被拒）。"""
    run_now = await svc.runs.get_by_id(info["run_id"])
    task_now = await svc.tasks.get_for_owner(info["task_a"].id, svc.owner_id)
    if run_now is None or task_now is None:
        report.record("阶段 3：旧提交被拒", False, "run/task 缺失")
        return
    old_run = replace(run_now, epoch=1, lease_owner="fault-worker-1")
    old_claim = LeaseClaim(
        task=task_now,
        run=old_run,
        worker_id="fault-worker-1",
        lease_until=datetime.now(UTC),
        lease_seconds=LEASE_DEMO_SECONDS,
    )
    rejected = False
    try:
        await svc.execution.save_progress(
            old_claim, checkpoint_ref="stale", step_event={"step_id": "stale"}
        )
    except LeaseLostError:
        rejected = True
    svc.db.rollback()
    report.record(
        "阶段 3：旧执行器提交被 fencing 拒绝（epoch 不匹配）",
        rejected,
        "LeaseLostError" if rejected else "未被拒绝（异常！）",
    )


async def phase4_pause_resume(env: dict, engine: Any, svc: Services, report: Report) -> str:
    """暂停/恢复：退避窗口内 PAUSE → 不启动新工具 → PAUSED；RESUME 后完成。"""
    plan_c = [
        {"step_id": "s1", "tool": "fake.flaky_read", "args": {"fail_times": 1}},
        {"step_id": "s2", "tool": "fake.echo", "args": {"text": "2"}},
        {"step_id": "s3", "tool": "fake.echo", "args": {"text": "3"}},
    ]
    task_c = await create_task(svc, plan_goal(*plan_c))

    # 真实 Worker-4：s1 首次尝试失败 → 进入 2.5s 退避睡眠；脚本在窗口内 PAUSE
    proc4 = await spawn(
        env, PY, "-m", "apps.worker.worker", "--worker-id", "fault-worker-4", "--idle-exit", "6"
    )
    # 领取判定：状态离开 QUEUED（异常路径下 RUNNING 可能极快穿过）
    claimed = await wait_for(lambda: task_status(engine, task_c.id) != "QUEUED", timeout=30)
    report.record("阶段 4：Worker-4 领取任务 C", claimed)
    await asyncio.sleep(0.5)  # s1 首次尝试已失败，处于退避睡眠窗口
    status_before = task_status(engine, task_c.id)
    if status_before != "RUNNING":
        report.record(
            "阶段 4：退避窗口内下发 PAUSE",
            False,
            f"意外状态={status_before}（Worker 可能已失败退出）",
        )
        return task_c.id
    version = task_version(engine, task_c.id)
    await svc.task_service.apply_command(
        owner_id=svc.owner_id,
        task_id=task_c.id,
        command=TaskCommand.PAUSE,
        expected_version=version,
        trace_id="fault-inject-w03",
    )
    paused = await wait_for(lambda: task_status(engine, task_c.id) == "PAUSED", timeout=30)
    evs = step_events(engine, task_c.id)
    started = sorted({str(e.get("step_id")) for e in evs})
    report.record(
        "阶段 4：暂停生效（PAUSED，检查点保留位置）",
        paused,
        f"状态={task_status(engine, task_c.id)}",
    )
    report.record(
        "阶段 4：暂停时不启动新工具（无 s2/s3 事件）",
        not ({"s2", "s3"} & set(started)),
        f"步骤事件={started}",
    )
    with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
        await asyncio.wait_for(proc4.wait(), timeout=60)

    # RESUME → 真实 Worker-5 从检查点恢复完成
    version2 = task_version(engine, task_c.id)
    await svc.task_service.apply_command(
        owner_id=svc.owner_id,
        task_id=task_c.id,
        command=TaskCommand.RESUME,
        expected_version=version2,
        trace_id="fault-inject-w03",
    )
    proc5 = await spawn(
        env, PY, "-m", "apps.worker.worker", "--worker-id", "fault-worker-5", "--max-runs", "1"
    )
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(proc5.communicate(), timeout=120)
    status_c = task_status(engine, task_c.id)
    evs2 = step_events(engine, task_c.id)
    done = sorted({str(e.get("step_id")) for e in evs2})
    report.record(
        "阶段 4：恢复后从检查点完成（SUCCEEDED）",
        status_c == "SUCCEEDED",
        f"状态={status_c}",
    )
    report.record(
        "阶段 4：全部步骤完成（s1/s2/s3）",
        done == ["s1", "s2", "s3"],
        f"步骤事件={done}",
    )
    return task_c.id


def dump_events(engine: Any, task_ids: list[str], path: Path) -> int:
    """导出任务事件为 JSONL（节点事件示例，真实运行数据）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    ph = ", ".join(f":id{i}" for i in range(len(task_ids)))
    params = {f"id{i}": tid for i, tid in enumerate(task_ids)}
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT task_id, seq, type, payload, trace_id, created_at "
                f"FROM app.task_events WHERE task_id IN ({ph}) ORDER BY task_id, seq",
            ),
            params,
        ).all()
    count = 0
    with path.open("w", encoding="utf-8") as fh:
        for task_id, seq, type_, payload, trace_id, created_at in rows:
            data = payload if isinstance(payload, dict) else json.loads(payload)
            record = {
                "task_id": str(task_id),
                "seq": seq,
                "type": type_,
                "payload": data,
                "trace_id": trace_id,
                "created_at": created_at.isoformat() if created_at else None,
            }
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            count += 1
    return count


async def main() -> int:
    parser = argparse.ArgumentParser(description="W03 故障注入（AT03 场景，dev 库）")
    parser.add_argument("--no-dump", action="store_true", help="不导出节点事件示例")
    args = parser.parse_args()

    from apps.api.config import Settings

    settings = Settings()
    engine = make_engine(settings.database_url)
    with engine.connect() as conn:
        owner_row = conn.execute(
            text("SELECT id FROM app.users WHERE login = :login"),
            {"login": OWNER_LOGIN},
        ).scalar()
    if owner_row is None:
        print(f"dev 库缺少用户 {OWNER_LOGIN}，无法运行故障注入", file=sys.stderr)
        return 2
    owner = str(owner_row)
    env = {**os.environ, "DATABASE_URL": settings.database_url}

    report = Report()
    svc = Services(engine=engine, owner_id=owner)
    info: dict = {}
    task_ids: list[str] = []
    try:
        info = await phase1_crash(settings.database_url, engine, svc, report)
        if not info:
            report.summary()
            return 1
        task_ids.append(info["task_a"].id)
        await phase2_recover(env, engine, svc, report, info)
        task_ids.append(info["task_b"].id)
        await phase3_fencing(engine, svc, report, info)
        task_c = await phase4_pause_resume(env, engine, svc, report)
        if task_c is not None:
            task_ids.append(str(task_c))
        if not args.no_dump:
            out = REPO_ROOT / "docs" / "examples" / "w03-node-events.jsonl"
            count = dump_events(engine, task_ids, out)
            report.record(
                "节点事件示例已导出",
                True,
                f"{out.relative_to(REPO_ROOT)}（{count} 条事件，真实运行数据）",
            )
    finally:
        svc.close()
        engine.dispose()
    report.summary()
    return 1 if report.failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
