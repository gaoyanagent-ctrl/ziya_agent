"""集成测试：AT03 持久化执行（双 Worker、强停恢复、旧提交被拒、重任务槽位、暂停/恢复）。

场景来源：Atlas-03 AT03 操作与通过条件；Atlas-02 §3.2。
诚实标记：工具执行为确定性假工具（模拟执行）；审批外发为模拟回执（simulated=True）；
真实工具网关与回执查询随 W07 落地；重任务槽位的真实隔离实例确认随 W09 落地。
重取得时序用短租约参数做等价验证（租约 60 + 扫描 15 < 120 秒为冻结配置）。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from apps.worker.reclaimer import Reclaimer
from atlas.adapters.clock import SystemClock
from atlas.adapters.repositories import (
    SqlApprovalRepository,
    SqlAuditSink,
    SqlHeavySlotRepository,
    SqlIdempotencyRepository,
    SqlOperationRepository,
    SqlProjectRepository,
    SqlRunRepository,
    SqlTaskEventRepository,
    SqlTaskRepository,
)
from atlas.application.approval import ApprovalService
from atlas.application.execution import (
    GRAPH_VERSION,
    HEAVY_SLOT_NAME,
    LEASE_SECONDS,
    RECLAIM_SCAN_SECONDS,
    SLOT_RETRY_DELAY_SECONDS,
    ExecutionService,
    HeavySlotService,
    LeaseLostError,
)
from atlas.application.task import TaskService
from atlas.domain.policy import (
    POLICY_VERSION,
    ActionEffect,
    ActionProposal,
    DataLevel,
    OperationState,
    RiskLevel,
)
from atlas.domain.task import TaskCommand, TaskStatus
from atlas.graphs.checkpoints import close_checkpointer, make_checkpointer
from atlas.graphs.graph import build_graph
from atlas.graphs.limits import DEFAULT_LIMITS
from atlas.graphs.runtime import CONTROL_OK, GraphRuntime
from atlas.graphs.tools import TOOLS
from atlas.ports.execution import LeaseClaim
from atlas.ports.task import TaskRecord
from tests.integration.conftest import ADMIN_LOGIN, TEST_DB_URL

pytestmark = pytest.mark.integration


@dataclass
class Harness:
    db: Session
    tasks: SqlTaskRepository
    runs: SqlRunRepository
    events: SqlTaskEventRepository
    operations: SqlOperationRepository
    approvals_repo: SqlApprovalRepository
    execution: ExecutionService
    slots: HeavySlotService
    approvals: ApprovalService
    task_service: TaskService
    owner_id: str


def make_harness(engine: Engine, owner_id: str) -> Harness:
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    tasks = SqlTaskRepository(db)
    runs = SqlRunRepository(db)
    events = SqlTaskEventRepository(db)
    operations = SqlOperationRepository(db)
    approvals_repo = SqlApprovalRepository(db)
    task_service = TaskService(
        tasks=tasks,
        events=events,
        idempotency=SqlIdempotencyRepository(db),
        projects=SqlProjectRepository(db),
        runs=runs,
        clock=SystemClock(),
        db=db,
    )
    approvals = ApprovalService(
        tasks=tasks,
        approvals=approvals_repo,
        operations=operations,
        task_service=task_service,
        audit=SqlAuditSink(db),
        clock=SystemClock(),
        db=db,
    )
    execution = ExecutionService(
        tasks=tasks,
        runs=runs,
        events=events,
        operations=operations,
        clock=SystemClock(),
        db=db,
    )
    slots = HeavySlotService(slots=SqlHeavySlotRepository(db), clock=SystemClock(), db=db)
    h = Harness(
        db=db,
        tasks=tasks,
        runs=runs,
        events=events,
        operations=operations,
        approvals_repo=approvals_repo,
        execution=execution,
        slots=slots,
        approvals=approvals,
        task_service=task_service,
        owner_id=owner_id,
    )
    _OPEN_HARNESSES.append(h)
    return h


#: 本文件创建的 harness 会话登记处；autouse 夹具在每个测试结束后统一关闭，
#: 避免未提交事务持有的 ACCESS SHARE / 行锁阻塞下一个测试的 TRUNCATE。
_OPEN_HARNESSES: list[Harness] = []


@pytest.fixture(autouse=True)
def close_harness_sessions() -> None:
    yield
    while _OPEN_HARNESSES:
        h = _OPEN_HARNESSES.pop()
        # 清理路径不抛出，避免掩盖测试本身的失败
        with contextlib.suppress(Exception):
            h.db.close()


def admin_owner_id(engine: Engine) -> str:
    from sqlalchemy import text

    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT id FROM app.users WHERE login = :login"), {"login": ADMIN_LOGIN}
        ).scalar()
    return str(row)


async def create_task(
    h: Harness,
    goal: str,
    *,
    kind: str = "research",
    priority: int = 0,
    status: TaskStatus = TaskStatus.QUEUED,
) -> TaskRecord:
    now = datetime.now(UTC)
    project = await SqlProjectRepository(h.db).ensure_default(h.owner_id)
    task = TaskRecord(
        id=str(uuid.uuid4()),
        owner_id=h.owner_id,
        project_id=project.id,
        kind=kind,
        goal=goal,
        status=status,
        version=1,
        privacy="private",
        priority=priority,
        available_at=now,
        parent_id=None,
        created_at=now,
        updated_at=now,
    )
    await h.tasks.add(task)
    h.db.commit()
    return task


def plan_goal(*steps: dict) -> str:
    return json.dumps({"plan": list(steps)}, ensure_ascii=False)


class CrashSignal(Exception):
    """测试用：模拟进程强停（异常传出图外，不写任何状态、不释放租约）。"""


@dataclass
class RuntimeTrace:
    calls: list = field(default_factory=list)
    control_script: list = field(default_factory=list)
    boundary_hook: object = None
    sleeps: list = field(default_factory=list)
    check_real_status: bool = True


def fake_proposal(
    *, owner_id: str, task_id: str, step_id: str, tool: str, effect: str, args: dict
) -> ActionProposal:
    return ActionProposal(
        tool=tool,
        tool_version="w03-fake-1",
        effect=ActionEffect(effect),
        risk=RiskLevel.L3,
        target="workspace:" + task_id,
        data_level=DataLevel.PERSONAL,
        params={"step_id": step_id, **args},
    )


def build_test_runtime(
    h: Harness, claim: LeaseClaim, tr: RuntimeTrace, *, use_slots: bool = True
) -> tuple[GraphRuntime, dict]:
    heavy_held = {"value": False}
    control_count = {"n": 0}

    async def emit_step(event: dict) -> None:
        tr.calls.append("emit:" + str(event.get("step_id")))
        await h.execution.save_progress(
            claim,
            checkpoint_ref="langgraph:" + claim.run.id,
            remaining_steps=event.get("remaining_steps"),
            step_event=event,
        )

    async def check_control() -> str:
        control_count["n"] += 1
        if tr.boundary_hook is not None:
            await tr.boundary_hook(control_count["n"])
        if tr.control_script:
            return tr.control_script.pop(0)
        if not tr.check_real_status:
            return CONTROL_OK
        task = await h.tasks.lock_by_id(claim.task.id)
        h.db.rollback()
        if task is None:
            from atlas.graphs.runtime import CONTROL_CANCEL

            return CONTROL_CANCEL
        if task.status is TaskStatus.PAUSING:
            from atlas.graphs.runtime import CONTROL_PAUSE

            return CONTROL_PAUSE
        if task.status is TaskStatus.CANCELLING:
            from atlas.graphs.runtime import CONTROL_CANCEL

            return CONTROL_CANCEL
        return CONTROL_OK

    async def slot_acquire(name: str) -> bool:
        ok = await h.slots.try_acquire(
            name,
            run_id=claim.run.id,
            task_id=claim.task.id,
            worker_id=claim.worker_id,
            lease_seconds=claim.lease_seconds,
        )
        heavy_held["value"] = ok
        tr.calls.append("slot:" + ("acquired" if ok else "denied"))
        return ok

    async def slot_release(name: str) -> bool:
        heavy_held["value"] = False
        return await h.slots.release(name, claim.run.id)

    async def sleep_recorder(seconds: float) -> None:
        tr.sleeps.append(seconds)

    async def request_approval(*, task_id, owner_id, step_id, tool, effect, args):
        proposal = fake_proposal(
            owner_id=owner_id, task_id=task_id, step_id=step_id, tool=tool, effect=effect, args=args
        )
        record = await h.approvals.request_approval(
            owner_id=owner_id,
            task_id=task_id,
            proposal=proposal,
            logical_step=step_id,
            allowed_tools=frozenset(TOOLS),
            intent_version="w03-1",
        )
        tr.calls.append("approval:" + step_id)
        return {"approval_id": record.id, "state": record.status.value}

    async def get_approval(approval_id: str):
        record = await h.approvals_repo.get(approval_id)
        h.db.rollback()
        if record is None:
            return None
        return {"id": record.id, "state": record.status.value}

    async def execute_approved(approval_id: str, context: dict):
        owner_id = str(context.get("owner_id", ""))
        task_id = str(context.get("task_id", ""))
        step_id = str(context.get("step_id", ""))
        proposal = fake_proposal(
            owner_id=owner_id,
            task_id=task_id,
            step_id=step_id,
            tool=str(context.get("tool", "")),
            effect=str(context.get("effect", "")),
            args=dict(context.get("args") or {}),
        )
        result = await h.approvals.execute_approved(
            owner_id=owner_id,
            task_id=task_id,
            approval_id=approval_id,
            proposal=proposal,
            logical_step=step_id,
            intent_version="w03-1",
        )
        operation = result.operation
        await h.approvals.mark_dispatched(
            owner_id=owner_id, task_id=task_id, op_key=operation.op_key
        )
        receipt = {
            "status": "sent",
            "external_id": "w03-fake-" + operation.op_key[:12],
            "simulated": True,
        }
        await h.approvals.confirm(
            owner_id=owner_id, task_id=task_id, op_key=operation.op_key, receipt=receipt
        )
        tr.calls.append("execute-external:" + step_id)
        return {
            "tool": operation.tool,
            "operation_id": operation.id,
            "operation_state": "CONFIRMED",
            "created": result.created,
            "simulated": True,
        }

    runtime = GraphRuntime(
        emit_step=emit_step,
        check_control=check_control,
        now=datetime.now,
        slot_acquire=slot_acquire if use_slots else None,
        slot_release=slot_release if use_slots else None,
        request_approval=request_approval,
        get_approval=get_approval,
        execute_approved=execute_approved,
        sleep=sleep_recorder,
    )
    return runtime, heavy_held


def initial_state(claim: LeaseClaim, plan: list) -> dict:
    return {
        "task_id": claim.task.id,
        "run_id": claim.run.id,
        "graph_version": claim.run.graph_version,
        "owner_id": claim.task.owner_id,
        "project_id": claim.task.project_id,
        "kind": claim.task.kind,
        "goal": claim.task.goal,
        "policy_version": POLICY_VERSION,
        "plan": plan,
        "cursor": 0,
        "context_refs": [],
        "tool_result_refs": [],
        "errors": [],
        "deadline": time.time() + DEFAULT_LIMITS.max_active_seconds,
    }


# -- 领取与排序 --


def test_claim_priority_order(engine: Engine, seeded_admin: dict) -> None:
    """领取按 priority 降序、available_at 与 id 升序。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        h1 = make_harness(engine, owner)
        h2 = make_harness(engine, owner)
        low = await create_task(h1, "低优先级", priority=1)
        high = await create_task(h1, "高优先级", priority=5)
        first = await h1.execution.claim_next("worker-a", lease_seconds=30)
        assert first is not None and first.task.id == high.id
        second = await h2.execution.claim_next("worker-b", lease_seconds=30)
        assert second is not None and second.task.id == low.id
        third = await h1.execution.claim_next("worker-c", lease_seconds=30)
        assert third is None

    asyncio.run(scenario())


def test_claim_skip_locked(engine: Engine, seeded_admin: dict) -> None:
    """FOR UPDATE SKIP LOCKED：并发领取不重复分配同一任务（AT03 双 Worker）。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        h1 = make_harness(engine, owner)
        h2 = make_harness(engine, owner)
        await create_task(h1, "任务一", priority=5)
        await create_task(h1, "任务二", priority=1)
        # A 领取事务未提交（持有行锁）
        locked = await h1.tasks.claim_candidate(datetime.now(UTC))
        assert locked is not None
        # B 的领取跳过被锁行，拿到另一任务
        other = await h2.tasks.claim_candidate(datetime.now(UTC))
        assert other is not None and other.id != locked.id
        h1.db.rollback()
        h2.db.rollback()

    asyncio.run(scenario())


def test_claim_epoch_and_run_reuse(engine: Engine, seeded_admin: dict) -> None:
    """同一任务复用同一 run 行并递增 epoch（运行世代 = fencing token）。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        h = make_harness(engine, owner)
        await create_task(h, "世代测试")
        claim1 = await h.execution.claim_next("worker-a", lease_seconds=30)
        assert claim1 is not None and claim1.run.epoch == 1
        run_id = claim1.run.id
        # 模拟租约丢失后回收再领取
        await h.execution.reclaim_expired_run(run_id)
        claim2 = await h.execution.claim_next("worker-b", lease_seconds=30)
        assert claim2 is not None
        assert claim2.run.id == run_id
        assert claim2.run.epoch == 2

    asyncio.run(scenario())


# -- AT03 核心：强停恢复、旧提交被拒、已完成动作不重做 --


def test_at03_crash_reacquire_no_redo_and_fencing(engine: Engine, seeded_admin: dict) -> None:
    """AT03：第一步完成后强停领任务者；恢复后旧 Worker 写入被拒、已完成动作不重做。

    通过条件映射：120 秒内重新取得（短租约等价验证）、旧提交被拒、已完成动作不重做。
    """
    # 冻结配置满足 120 秒窗口：租约 60 + 回收扫描 15 < 120
    assert LEASE_SECONDS + RECLAIM_SCAN_SECONDS < 120

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        saver = await make_checkpointer(TEST_DB_URL)
        try:
            h = make_harness(engine, owner)
            plan = [
                {"step_id": "s1", "tool": "fake.echo", "args": {"text": "one"}},
                {"step_id": "s2", "tool": "fake.echo", "args": {"text": "two"}},
                {"step_id": "s3", "tool": "fake.echo", "args": {"text": "three"}},
            ]
            task = await create_task(h, plan_goal(*plan))
            # Worker A 领取（短租约），第一步完成后强停（模拟：异常传出，不释放租约）
            claim_a = await h.execution.claim_next("worker-a", lease_seconds=1)
            assert claim_a is not None
            tr_a = RuntimeTrace()

            async def boundary(n: int) -> None:
                if n >= 2:
                    raise CrashSignal()

            tr_a.boundary_hook = boundary
            runtime_a, _ = build_test_runtime(h, claim_a, tr_a)
            graph_a = build_graph(runtime_a, checkpointer=saver)
            config_a = {"configurable": {"thread_id": claim_a.run.id}, "recursion_limit": 160}
            with pytest.raises(CrashSignal):
                await graph_a.ainvoke(initial_state(claim_a, plan), config_a)
            assert tr_a.calls.count("emit:s1") == 1
            assert "emit:s2" not in tr_a.calls

            # 等待租约过期（1 秒）；回收器处置：RUNNING 无未知写 → RETRY_WAIT 立即可再领取
            await asyncio.sleep(1.2)
            factory = sessionmaker(bind=engine, expire_on_commit=False)
            reclaimer = Reclaimer(factory=factory, scan_seconds=RECLAIM_SCAN_SECONDS)
            summary = await reclaimer.reclaim_once()
            assert summary["runs_expired"] == 1
            assert list(summary["actions"].values()) == ["requeued"]
            task_after = await h.tasks.get_for_owner(task.id, owner)
            assert task_after is not None
            assert task_after.status is TaskStatus.RETRY_WAIT

            # Worker B 重新领取（新世代 epoch=2），从检查点恢复：s1 不重做
            h2 = make_harness(engine, owner)
            claim_b = await h2.execution.claim_next("worker-b", lease_seconds=30)
            assert claim_b is not None and claim_b.task.id == task.id
            assert claim_b.run.epoch == 2
            tr_b = RuntimeTrace()
            runtime_b, _ = build_test_runtime(h2, claim_b, tr_b)
            graph_b = build_graph(runtime_b, checkpointer=saver)
            config_b = {"configurable": {"thread_id": claim_b.run.id}, "recursion_limit": 160}
            final = await graph_b.ainvoke(None, config_b)
            assert final.get("outcome") == "succeeded"
            assert "emit:s1" not in tr_b.calls  # 已完成动作不重做
            assert tr_b.calls.count("emit:s2") == 1
            assert tr_b.calls.count("emit:s3") == 1
            await h2.execution.complete(claim_b, outcome=TaskStatus.SUCCEEDED)

            # 旧执行器（epoch=1）的提交被拒（fencing）
            with pytest.raises(LeaseLostError):
                await h.execution.save_progress(
                    claim_a, checkpoint_ref="stale", step_event={"step_id": "stale"}
                )
            assert await h.execution.heartbeat(claim_a) is False
            task_final = await h.tasks.get_for_owner(task.id, owner)
            assert task_final is not None and task_final.status is TaskStatus.SUCCEEDED
        finally:
            await close_checkpointer(saver)

    asyncio.run(scenario())


# -- AT03：重任务槽位（同时最多 1 个） --


def test_at03_heavy_slot_single_concurrent(engine: Engine, seeded_admin: dict) -> None:
    """AT03：重任务同时最多 1 个；无槽位时延迟排队（禁止忙等）。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        saver = await make_checkpointer(TEST_DB_URL)
        try:
            h = make_harness(engine, owner)
            plan = [{"step_id": "s1", "tool": "fake.heavy_build", "args": {"target": "demo"}}]
            task1 = await create_task(h, plan_goal(*plan), kind="build")
            task2 = await create_task(h, plan_goal(*plan), kind="build")

            # 模拟任务 1 的重步骤进行中（持有槽位）
            claim1 = await h.execution.claim_next("worker-a", lease_seconds=30)
            assert claim1 is not None and claim1.task.id == task1.id
            acquired = await h.slots.try_acquire(
                HEAVY_SLOT_NAME,
                run_id=claim1.run.id,
                task_id=task1.id,
                worker_id="worker-a",
                lease_seconds=30,
            )
            assert acquired

            # 任务 2 领取：无槽位 → 延迟排队（RETRY_WAIT + 未来 available_at）
            h2 = make_harness(engine, owner)
            claim2 = await h2.execution.claim_next("worker-b", lease_seconds=30)
            assert claim2 is not None and claim2.task.id == task2.id
            tr = RuntimeTrace()
            runtime, heavy_held = build_test_runtime(h2, claim2, tr)
            graph = build_graph(runtime, checkpointer=saver)
            config = {"configurable": {"thread_id": claim2.run.id}, "recursion_limit": 160}
            final = await graph.ainvoke(initial_state(claim2, plan), config)
            # 延迟 = 图中断：检查点保留位置；Worker 收尾为延迟排队（禁止忙等）
            assert "__interrupt__" in final
            reasons = {str((i.value or {}).get("reason", "")) for i in final["__interrupt__"]}
            assert reasons == {"defer"}
            assert heavy_held["value"] is False
            await h2.execution.defer_to_retry_wait(
                claim2, delay_seconds=SLOT_RETRY_DELAY_SECONDS, reason="no_slot"
            )
            t2 = await h2.tasks.get_for_owner(task2.id, owner)
            assert t2 is not None and t2.status is TaskStatus.RETRY_WAIT
            assert t2.available_at > datetime.now(UTC)  # 延迟而非忙等

            # 槽位持有者完成并释放；任务 2 到期后可执行（全程至多 1 个重任务在跑）
            await h.slots.release(HEAVY_SLOT_NAME, claim1.run.id)
            await h.execution.complete(claim1, outcome=TaskStatus.SUCCEEDED)
            fresh = await h2.tasks.get_for_owner(task2.id, owner)
            assert fresh is not None
            fresh.available_at = datetime.now(UTC)
            await h2.tasks.update(fresh)
            h2.db.commit()
            claim2b = await h2.execution.claim_next("worker-b", lease_seconds=30)
            assert claim2b is not None and claim2b.task.id == task2.id
            tr2 = RuntimeTrace()
            runtime2, _ = build_test_runtime(h2, claim2b, tr2)
            graph2 = build_graph(runtime2, checkpointer=saver)
            config2 = {"configurable": {"thread_id": claim2b.run.id}, "recursion_limit": 160}
            # 恢复：中断节点从头重执行（Worker 恢复消息由服务端生成）
            from langgraph.types import Command

            final2 = await graph2.ainvoke(
                Command(resume={"generated_by": "worker", "reason": "resume"}), config2
            )
            assert final2.get("outcome") == "succeeded"
            assert "slot:acquired" in tr2.calls
            await h2.execution.complete(claim2b, outcome=TaskStatus.SUCCEEDED)
        finally:
            await close_checkpointer(saver)

    asyncio.run(scenario())


def test_heavy_slot_transfer_on_expiry(engine: Engine, seeded_admin: dict) -> None:
    """槽位租约过期后转移给新持有者（W03 以租约过期为停止判据；真实隔离确认随 W09）。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        h = make_harness(engine, owner)
        ok1 = await h.slots.try_acquire(
            HEAVY_SLOT_NAME,
            run_id="run-old",
            task_id="task-old",
            worker_id="w-old",
            lease_seconds=1,
        )
        assert ok1
        ok_same = await h.slots.try_acquire(
            HEAVY_SLOT_NAME,
            run_id="run-old",
            task_id="task-old",
            worker_id="w-old",
            lease_seconds=30,
        )
        assert ok_same  # 同一持有者续占
        await asyncio.sleep(1.2)
        ok2 = await h.slots.try_acquire(
            HEAVY_SLOT_NAME,
            run_id="run-new",
            task_id="task-new",
            worker_id="w-new",
            lease_seconds=30,
        )
        assert ok2  # 过期转移
        slot = await h.slots.get_for_update(HEAVY_SLOT_NAME)
        assert slot is not None and slot.holder_run_id == "run-new"


# -- AT03：暂停与恢复（暂停时不启动新工具） --


def test_at03_pause_resume_no_new_tools(engine: Engine, seeded_admin: dict) -> None:
    """AT03：暂停时不启动新工具；恢复后从检查点继续，已完成步骤不重做。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        saver = await make_checkpointer(TEST_DB_URL)
        try:
            h = make_harness(engine, owner)
            plan = [
                {"step_id": "s1", "tool": "fake.echo", "args": {"text": "1"}},
                {"step_id": "s2", "tool": "fake.echo", "args": {"text": "2"}},
                {"step_id": "s3", "tool": "fake.echo", "args": {"text": "3"}},
                {"step_id": "s4", "tool": "fake.echo", "args": {"text": "4"}},
            ]
            task = await create_task(h, plan_goal(*plan))
            claim = await h.execution.claim_next("worker-a", lease_seconds=30)
            assert claim is not None

            tr = RuntimeTrace()
            reached = asyncio.Event()
            pause_allowed = asyncio.Event()

            async def hook(n: int) -> None:
                if n == 3:  # 第三步（s3）开始前：通知测试发起暂停命令
                    reached.set()
                    await pause_allowed.wait()

            tr.boundary_hook = hook
            runtime, _ = build_test_runtime(h, claim, tr)
            graph = build_graph(runtime, checkpointer=saver)
            config = {"configurable": {"thread_id": claim.run.id}, "recursion_limit": 160}
            graph_task = asyncio.create_task(graph.ainvoke(initial_state(claim, plan), config))

            await asyncio.wait_for(reached.wait(), timeout=10)
            # 用户暂停：RUNNING → PAUSING
            fresh = await h.tasks.get_for_owner(task.id, owner)
            assert fresh is not None
            await h.task_service.apply_command(
                owner_id=owner,
                task_id=task.id,
                command=TaskCommand.PAUSE,
                expected_version=fresh.version,
                trace_id="",
            )
            pause_allowed.set()
            final = await asyncio.wait_for(graph_task, timeout=10)
            # 暂停 = 图中断：s3 未被启动（暂停时不启动新工具）
            assert "__interrupt__" in final
            assert tr.calls.count("emit:s1") == 1 and tr.calls.count("emit:s2") == 1
            assert "emit:s3" not in tr.calls

            # Worker 暂停收尾：检查点已保存 → PAUSED，释放租约
            await h.execution.save_pause(
                claim, checkpoint_ref="langgraph:" + claim.run.id + ":test"
            )
            t = await h.tasks.get_for_owner(task.id, owner)
            assert t is not None and t.status is TaskStatus.PAUSED
            run_row = await h.runs.get_by_id(claim.run.id)
            assert run_row is not None and run_row.active is False

            # 恢复：PAUSED → QUEUED → 再领取（epoch=2）→ 从检查点继续（s1/s2 不重做）
            fresh2 = await h.tasks.get_for_owner(task.id, owner)
            assert fresh2 is not None
            await h.task_service.apply_command(
                owner_id=owner,
                task_id=task.id,
                command=TaskCommand.RESUME,
                expected_version=fresh2.version,
                trace_id="",
            )
            h2 = make_harness(engine, owner)
            claim_b = await h2.execution.claim_next("worker-b", lease_seconds=30)
            assert claim_b is not None and claim_b.run.epoch == 2
            tr_b = RuntimeTrace()
            runtime_b, _ = build_test_runtime(h2, claim_b, tr_b)
            graph_b = build_graph(runtime_b, checkpointer=saver)
            config_b = {"configurable": {"thread_id": claim_b.run.id}, "recursion_limit": 160}
            # 恢复消息由服务端生成（暂停中断：节点重执行，依据实时任务状态推进）
            from langgraph.types import Command

            final_b = await graph_b.ainvoke(
                Command(resume={"generated_by": "worker", "reason": "resume"}), config_b
            )
            assert final_b.get("outcome") == "succeeded"
            assert "emit:s1" not in tr_b.calls and "emit:s2" not in tr_b.calls
            assert tr_b.calls.count("emit:s3") == 1 and tr_b.calls.count("emit:s4") == 1
            await h2.execution.complete(claim_b, outcome=TaskStatus.SUCCEEDED)
        finally:
            await close_checkpointer(saver)

    asyncio.run(scenario())


# -- 取消与核查 --


def test_cancel_inflight_to_cancelled(engine: Engine, seeded_admin: dict) -> None:
    """在途取消：CANCELLING → 在途动作处理完 → CANCELLED。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        saver = await make_checkpointer(TEST_DB_URL)
        try:
            h = make_harness(engine, owner)
            plan = [
                {"step_id": "s1", "tool": "fake.echo", "args": {"text": "1"}},
                {"step_id": "s2", "tool": "fake.echo", "args": {"text": "2"}},
                {"step_id": "s3", "tool": "fake.echo", "args": {"text": "3"}},
            ]
            task = await create_task(h, plan_goal(*plan))
            claim = await h.execution.claim_next("worker-a", lease_seconds=30)
            tr = RuntimeTrace(control_script=[CONTROL_OK, CONTROL_OK, "cancel"])
            runtime, _ = build_test_runtime(h, claim, tr)
            graph = build_graph(runtime, checkpointer=saver)
            config = {"configurable": {"thread_id": claim.run.id}, "recursion_limit": 160}
            final = await graph.ainvoke(initial_state(claim, plan), config)
            assert final.get("outcome") == "cancelled"
            assert tr.calls.count("emit:s1") == 1 and tr.calls.count("emit:s2") == 1
            assert "emit:s3" not in tr.calls  # 取消后不再启动新工具
            # 用户取消命令已到达：任务 CANCELLING；收尾：账本干净 → CANCELLED
            await h.tasks.update(_with_status(claim.task, TaskStatus.CANCELLING))
            h.db.commit()
            await h.execution.finish_cancel(claim, unknown_effect=False)
            t = await h.tasks.get_for_owner(task.id, owner)
            assert t is not None and t.status is TaskStatus.CANCELLED
        finally:
            await close_checkpointer(saver)

    asyncio.run(scenario())


def test_unknown_write_needs_review(engine: Engine, seeded_admin: dict) -> None:
    """写效果未知：不得重试，任务进入核查（NEEDS_REVIEW）。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        saver = await make_checkpointer(TEST_DB_URL)
        try:
            h = make_harness(engine, owner)
            plan = [
                {"step_id": "s1", "tool": "fake.unknown_write", "args": {"unknown_effect": True}}
            ]
            task = await create_task(h, plan_goal(*plan))
            claim = await h.execution.claim_next("worker-a", lease_seconds=30)
            tr = RuntimeTrace(check_real_status=False)
            runtime, _ = build_test_runtime(h, claim, tr)
            graph = build_graph(runtime, checkpointer=saver)
            config = {"configurable": {"thread_id": claim.run.id}, "recursion_limit": 160}
            final = await graph.ainvoke(initial_state(claim, plan), config)
            assert final.get("outcome") == "needs_review"
            await h.execution.mark_needs_review(claim, reason="TOOL_UNKNOWN_EFFECT")
            t = await h.tasks.get_for_owner(task.id, owner)
            assert t is not None and t.status is TaskStatus.NEEDS_REVIEW
            run_row = await h.runs.get_by_id(claim.run.id)
            assert run_row is not None and run_row.active is False
        finally:
            await close_checkpointer(saver)

    asyncio.run(scenario())


# -- 回收分支（PAUSING / CANCELLING / 未知写） --


def test_reclaim_branches(engine: Engine, seeded_admin: dict) -> None:
    """回收器覆盖 PAUSING、CANCELLING 分支与未知写核查（§3.2 第 7 条）。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        h = make_harness(engine, owner)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        reclaimer = Reclaimer(factory=factory, scan_seconds=RECLAIM_SCAN_SECONDS)

        # 分支 1：PAUSING 且检查点已保存 → PAUSED
        task_p = await create_task(h, "暂停回收")
        claim_p = await h.execution.claim_next("worker-a", lease_seconds=1)
        assert claim_p is not None
        await h.tasks.update(_with_status(claim_p.task, TaskStatus.PAUSING))
        h.db.commit()
        run_p = await h.runs.get_by_id(claim_p.run.id)
        assert run_p is not None
        run_p.checkpoint_ref = "langgraph:saved"
        await h.runs.update(run_p)
        h.db.commit()
        await asyncio.sleep(1.2)
        summary = await reclaimer.reclaim_once()
        assert summary["actions"].get(claim_p.run.id) == "paused"
        t = await h.tasks.get_for_owner(task_p.id, owner)
        assert t is not None and t.status is TaskStatus.PAUSED

        # 分支 2：PAUSING 且检查点未保存 → QUEUED（暂停意图未完成）
        task_q = await create_task(h, "暂停无检查点")
        claim_q = await h.execution.claim_next("worker-b", lease_seconds=1)
        assert claim_q is not None
        await h.tasks.update(_with_status(claim_q.task, TaskStatus.PAUSING))
        h.db.commit()
        await asyncio.sleep(1.2)
        summary = await reclaimer.reclaim_once()
        assert summary["actions"].get(claim_q.run.id) == "requeued"
        t = await h.tasks.get_for_owner(task_q.id, owner)
        assert t is not None and t.status is TaskStatus.QUEUED

        # 分支 3：CANCELLING 且账本干净 → CANCELLED
        # 注意：分支 2 回收后留有 QUEUED 任务，此处用更高优先级确保领取到本分支任务
        task_c = await create_task(h, "取消回收", priority=10)
        claim_c = await h.execution.claim_next("worker-c", lease_seconds=1)
        assert claim_c is not None and claim_c.task.id == task_c.id
        await h.tasks.update(_with_status(claim_c.task, TaskStatus.CANCELLING))
        h.db.commit()
        await asyncio.sleep(1.2)
        summary = await reclaimer.reclaim_once()
        assert summary["actions"].get(claim_c.run.id) == "cancelled"
        t = await h.tasks.get_for_owner(task_c.id, owner)
        assert t is not None and t.status is TaskStatus.CANCELLED

    asyncio.run(scenario())


def _with_status(task: TaskRecord, status: TaskStatus) -> TaskRecord:
    task.status = status
    task.version += 1
    task.updated_at = datetime.now(UTC)
    return task


# -- 图版本兼容 --


def test_graph_version_compat(engine: Engine, seeded_admin: dict) -> None:
    """图版本兼容：领取记录图版本；复用 run 不覆盖旧版本；未注册版本无构建器（§3.2 第 6 条）。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        h = make_harness(engine, owner)
        await create_task(h, "版本测试")
        claim = await h.execution.claim_next(
            "worker-a", lease_seconds=30, graph_version="w03-legacy"
        )
        assert claim is not None and claim.run.graph_version == "w03-legacy"
        # 回收后再领取：沿用 run 上记录的 graph_version，不覆盖
        await h.execution.reclaim_expired_run(claim.run.id)
        claim2 = await h.execution.claim_next("worker-b", lease_seconds=30)
        assert claim2 is not None
        assert claim2.run.id == claim.run.id
        assert claim2.run.graph_version == "w03-legacy"
        # 注册表：未注册版本无构建器 → Worker 应以 GRAPH_VERSION_UNSUPPORTED 诚实失败
        from atlas.graphs.registry import get_builder, known_versions, register

        register("w03-test-legacy", lambda **kw: None)
        assert get_builder("w03-legacy") is None
        assert get_builder("w03-test-legacy") is not None
        assert GRAPH_VERSION in known_versions()

    asyncio.run(scenario())


# -- 审批中断全链路 --


def test_approval_interrupt_full_flow(engine: Engine, seeded_admin: dict) -> None:
    """审批中断全链路。

    中断 → WAITING_APPROVAL → decide → 再领取 → 恢复 → 账本 CONFIRMED → SUCCEEDED。
    """

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        saver = await make_checkpointer(TEST_DB_URL)
        try:
            h = make_harness(engine, owner)
            plan = [
                {"step_id": "s1", "tool": "fake.approved_write", "args": {"target": "branch-x"}},
                {"step_id": "s2", "tool": "fake.echo", "args": {"text": "done"}},
            ]
            task = await create_task(h, plan_goal(*plan))
            claim = await h.execution.claim_next("worker-a", lease_seconds=30)
            assert claim is not None
            tr = RuntimeTrace()
            runtime, _ = build_test_runtime(h, claim, tr)
            graph = build_graph(runtime, checkpointer=saver)
            config = {"configurable": {"thread_id": claim.run.id}, "recursion_limit": 160}
            final = await graph.ainvoke(initial_state(claim, plan), config)
            # 审批中断：request_approval 已完成 RUNNING → WAITING_APPROVAL 转换
            assert "__interrupt__" in final
            reasons = {str((i.value or {}).get("reason", "")) for i in final["__interrupt__"]}
            assert reasons & {"approval", "approval_pending"}
            assert "approval:s1" in tr.calls
            await h.execution.release_for_waiting(claim)
            t = await h.tasks.get_for_owner(task.id, owner)
            assert t is not None and t.status is TaskStatus.WAITING_APPROVAL
            run_row = await h.runs.get_by_id(claim.run.id)
            assert run_row is not None and run_row.active is False

            # 用户批准（L3 无需重新认证）→ 任务回 QUEUED
            records = await h.approvals_repo.list_for_task(task.id)
            assert len(records) == 1
            approval_id = records[0].id
            await h.approvals.decide(
                owner_id=owner, task_id=task.id, approval_id=approval_id, decision="approve"
            )
            t = await h.tasks.get_for_owner(task.id, owner)
            assert t is not None and t.status is TaskStatus.QUEUED

            # 再领取（epoch=2）→ 恢复消息由服务端生成 → 恢复执行
            claim2 = await h.execution.claim_next("worker-b", lease_seconds=30)
            assert claim2 is not None
            assert claim2.run.id == claim.run.id and claim2.run.epoch == 2
            tr2 = RuntimeTrace()
            runtime2, _ = build_test_runtime(h, claim2, tr2)
            graph2 = build_graph(runtime2, checkpointer=saver)
            config2 = {"configurable": {"thread_id": claim2.run.id}, "recursion_limit": 160}
            from langgraph.types import Command

            final2 = await graph2.ainvoke(
                Command(resume={"approval_id": approval_id, "generated_by": "worker"}),
                config2,
            )
            assert final2.get("outcome") == "succeeded"
            assert "execute-external:s1" in tr2.calls
            # 操作账本：恰一条且已确认（回执为模拟标记，真实回执随 W07 接入）
            ops = await h.operations.list_for_task(task.id)
            assert len(ops) == 1
            assert ops[0].state is OperationState.CONFIRMED
            await h.execution.complete(claim2, outcome=TaskStatus.SUCCEEDED)
            t = await h.tasks.get_for_owner(task.id, owner)
            assert t is not None and t.status is TaskStatus.SUCCEEDED
        finally:
            await close_checkpointer(saver)

    asyncio.run(scenario())


# -- 只读临时错误退避重试 --


def test_retry_backoff_read_only(engine: Engine, seeded_admin: dict) -> None:
    """只读临时错误退避重试：2/8 秒基数加抖动；超出重试上限诚实失败。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        saver = await make_checkpointer(TEST_DB_URL)
        try:
            # 场景一：fail_times=2 → 前两次尝试失败 → 退避（基数 2/8 + 抖动上限 0.5）→ 第三次成功
            h = make_harness(engine, owner)
            plan = [{"step_id": "s1", "tool": "fake.flaky_read", "args": {"fail_times": 2}}]
            await create_task(h, plan_goal(*plan))
            claim = await h.execution.claim_next("worker-a", lease_seconds=30)
            assert claim is not None
            tr = RuntimeTrace()
            runtime, _ = build_test_runtime(h, claim, tr)
            graph = build_graph(runtime, checkpointer=saver)
            config = {"configurable": {"thread_id": claim.run.id}, "recursion_limit": 160}
            final = await graph.ainvoke(initial_state(claim, plan), config)
            assert final.get("outcome") == "succeeded"
            assert tr.sleeps == [2.5, 8.5]
            assert tr.calls.count("emit:s1") == 1  # 步骤事件仅在成功后发出一次
            await h.execution.complete(claim, outcome=TaskStatus.SUCCEEDED)

            # 场景二：fail_times=4 → 超出 read_retry_max=2 → 第三次尝试诚实失败
            plan2 = [{"step_id": "s1", "tool": "fake.flaky_read", "args": {"fail_times": 4}}]
            task2 = await create_task(h, plan_goal(*plan2))
            claim2 = await h.execution.claim_next("worker-b", lease_seconds=30)
            assert claim2 is not None and claim2.task.id == task2.id
            tr2 = RuntimeTrace()
            runtime2, _ = build_test_runtime(h, claim2, tr2)
            graph2 = build_graph(runtime2, checkpointer=saver)
            config2 = {"configurable": {"thread_id": claim2.run.id}, "recursion_limit": 160}
            final2 = await graph2.ainvoke(initial_state(claim2, plan2), config2)
            assert final2.get("outcome") == "failed"
            errors = final2.get("errors") or []
            assert errors and errors[-1].get("code") == "TOOL_TRANSIENT"
            assert tr2.sleeps == [2.5, 8.5]
            await h.execution.complete(
                claim2, outcome=TaskStatus.FAILED, error_code="TOOL_TRANSIENT"
            )
            t2 = await h.tasks.get_for_owner(task2.id, owner)
            assert t2 is not None and t2.status is TaskStatus.FAILED
        finally:
            await close_checkpointer(saver)

    asyncio.run(scenario())
