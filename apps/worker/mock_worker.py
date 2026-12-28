"""模拟 Worker（W02）：把 QUEUED 任务驱动到完成，产生完整事件序列。

诚实声明：这是模拟执行——不调用 LangGraph、真实工具或真实模型，
也不产生真实成果；真实持久化执行（租约、FOR UPDATE SKIP LOCKED、
检查点恢复）在 W03 实现。本脚本用于联调事件流与状态机。

W05 增补：--with-approval 在模拟步骤中发起 L4 外发审批（人工在界面决定），
批准后以 DemoSender 模拟外发并走完整操作账本（PREPARED→DISPATCHED→CONFIRMED）。
DemoSender 为模拟发送端，非真实外部系统；真实工具网关与回执查询在 W07 落地。
注意：审批等待期间任务处于 WAITING_APPROVAL，本脚本假设单实例运行。

用法（仓库根目录）：
    uv run python -m apps.worker.mock_worker --once --steps 3
    uv run python -m apps.worker.mock_worker --interval 5
    uv run python -m apps.worker.mock_worker --with-approval --approve-timeout 300
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy.orm import Session

from apps.api.config import Settings
from atlas.adapters.clock import SystemClock
from atlas.adapters.db import make_engine, make_session_factory
from atlas.adapters.repositories import (
    SqlApprovalRepository,
    SqlAuditSink,
    SqlIdempotencyRepository,
    SqlOperationRepository,
    SqlProjectRepository,
    SqlRunRepository,
    SqlTaskEventRepository,
    SqlTaskRepository,
)
from atlas.application.approval import ApprovalService
from atlas.application.task import TaskService
from atlas.domain.policy import (
    ActionEffect,
    ActionProposal,
    ApprovalState,
    DataLevel,
    RiskLevel,
)
from atlas.domain.task import TaskStatus
from atlas.ports.task import TaskRecord

TRACE_ID = "mock-worker"
MOCK_SENDER_TOOL = "mock.sender"
DEMO_TARGET = "demo:inbox"


class DemoSender:
    """模拟外部发送端（诚实声明：非真实外部系统；W07 接真实工具网关）。"""

    def __init__(self) -> None:
        self._seq = 0

    async def send(self, idempotency_key: str, payload: dict) -> dict:
        await asyncio.sleep(0.1)
        self._seq += 1
        return {
            "idempotency_key": idempotency_key,
            "status": "sent",
            "external_id": "demo-ext-" + str(self._seq),
            "body_preview": str(payload.get("body", ""))[:80],
        }


def build_approval_service(db: Session, task_service: TaskService) -> ApprovalService:
    """审批服务（W05）：Worker 只发起与执行受批操作，不做人工决定（无口令校验器）。"""
    return ApprovalService(
        tasks=SqlTaskRepository(db),
        approvals=SqlApprovalRepository(db),
        operations=SqlOperationRepository(db),
        task_service=task_service,
        audit=SqlAuditSink(db),
        clock=SystemClock(),
        db=db,
    )


def make_demo_proposal() -> ActionProposal:
    return ActionProposal(
        tool=MOCK_SENDER_TOOL,
        tool_version="1.0.0",
        effect=ActionEffect.EXTERNAL_SEND,
        risk=RiskLevel.L4,
        target=DEMO_TARGET,
        data_level=DataLevel.PERSONAL,
        params={"body": "模拟 Worker 演示外发：这是一条不会真实发出的消息"},
        content_checksum="c" * 64,
    )


async def wait_for_decision(approval_repo: SqlApprovalRepository, approval_id: str, timeout: float):
    """轮询等待人工决定（2 秒间隔）；超时返回 None。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        record = await approval_repo.get(approval_id)
        if record is not None and record.status is not ApprovalState.PENDING:
            return record
        if loop.time() > deadline:
            return None
        await asyncio.sleep(2.0)


async def process_one_with_approval(
    factory, task: TaskRecord, steps: int, approve_timeout: float
) -> None:
    """带审批的模拟链路：前半步骤 → 请求 L4 审批 → 等待人工决定 →
    批准后受批执行（模拟外发 + 操作账本）→ 后半步骤 → 完成。
    """
    db = factory()
    try:
        service = build_service(db)
        approval_repo = SqlApprovalRepository(db)
        approvals = build_approval_service(db, service)
        sender = DemoSender()
        split = max(1, steps // 2)
        await service.mock_acquire(owner_id=task.owner_id, task_id=task.id, trace_id=TRACE_ID)
        for index in range(1, split + 1):
            extra = {"step_id": "step-" + str(index), "step_index": index}
            await service.emit_step_event(
                owner_id=task.owner_id,
                task_id=task.id,
                event_type="step.started",
                trace_id=TRACE_ID,
                extra=extra,
            )
            await service.emit_step_event(
                owner_id=task.owner_id,
                task_id=task.id,
                event_type="step.finished",
                trace_id=TRACE_ID,
                extra=extra,
            )
        # 中途发起 L4 外发审批（任务转入 WAITING_APPROVAL）
        proposal = make_demo_proposal()
        approval = await approvals.request_approval(
            owner_id=task.owner_id,
            task_id=task.id,
            proposal=proposal,
            logical_step="demo-send",
            allowed_tools=frozenset({MOCK_SENDER_TOOL}),
            trace_id=TRACE_ID,
        )
        print("task " + task.id + " 已发起审批 " + approval.id + "，等待人工决定...")
        record = await wait_for_decision(approval_repo, approval.id, approve_timeout)
        if record is None:
            print("task " + task.id + " 等待审批超时，任务保持 WAITING_APPROVAL")
            return
        if record.status is not ApprovalState.APPROVED:
            print("task " + task.id + " 审批未获批准（" + record.status.value + "），结束处理")
            return
        # 已批准：任务回到 QUEUED，重新领取后受批执行
        await service.mock_acquire(owner_id=task.owner_id, task_id=task.id, trace_id=TRACE_ID)
        await approvals.execute_approved(
            owner_id=task.owner_id,
            task_id=task.id,
            approval_id=approval.id,
            proposal=proposal,
            logical_step="demo-send",
            trace_id=TRACE_ID,
        )
        await approvals.mark_dispatched(
            owner_id=task.owner_id, task_id=task.id, op_key=approval.op_key, trace_id=TRACE_ID
        )
        receipt = await sender.send(approval.op_key, proposal.params)
        print("task " + task.id + " 模拟外发完成（幂等键 " + approval.op_key + "）")
        await approvals.confirm(
            owner_id=task.owner_id,
            task_id=task.id,
            op_key=approval.op_key,
            receipt=receipt,
            trace_id=TRACE_ID,
        )
        for index in range(split + 1, steps + 1):
            extra = {"step_id": "step-" + str(index), "step_index": index}
            await service.emit_step_event(
                owner_id=task.owner_id,
                task_id=task.id,
                event_type="step.started",
                trace_id=TRACE_ID,
                extra=extra,
            )
            await service.emit_step_event(
                owner_id=task.owner_id,
                task_id=task.id,
                event_type="step.finished",
                trace_id=TRACE_ID,
                extra=extra,
            )
        await service.mock_complete(
            owner_id=task.owner_id,
            task_id=task.id,
            outcome=TaskStatus.SUCCEEDED,
            trace_id=TRACE_ID,
        )
        print("task " + task.id + " 带审批模拟执行完成（" + str(steps) + " 步）")
    finally:
        db.close()


def build_service(db: Session) -> TaskService:
    return TaskService(
        tasks=SqlTaskRepository(db),
        events=SqlTaskEventRepository(db),
        idempotency=SqlIdempotencyRepository(db),
        projects=SqlProjectRepository(db),
        runs=SqlRunRepository(db),
        clock=SystemClock(),
        db=db,
    )


async def process_one(factory, task: TaskRecord, steps: int) -> None:
    """领取 → 步骤事件 → 完成；模拟步骤间短sleep以便观察事件流。"""
    db = factory()
    try:
        service = build_service(db)
        await service.mock_acquire(owner_id=task.owner_id, task_id=task.id, trace_id=TRACE_ID)
        for index in range(1, steps + 1):
            extra = {"step_id": f"step-{index}", "step_index": index}
            await service.emit_step_event(
                owner_id=task.owner_id,
                task_id=task.id,
                event_type="step.started",
                trace_id=TRACE_ID,
                extra=extra,
            )
            await asyncio.sleep(0.05)
            await service.emit_step_event(
                owner_id=task.owner_id,
                task_id=task.id,
                event_type="step.finished",
                trace_id=TRACE_ID,
                extra=extra,
            )
        await service.mock_complete(
            owner_id=task.owner_id,
            task_id=task.id,
            outcome=TaskStatus.SUCCEEDED,
            trace_id=TRACE_ID,
        )
        print(f"task {task.id} 模拟执行完成（{steps} 步）")
    finally:
        db.close()


async def run(interval: float, steps: int, once: bool, batch: int) -> int:
    return await run_loop(
        interval=interval,
        steps=steps,
        once=once,
        batch=batch,
        with_approval=False,
        approve_timeout=300.0,
    )


async def run_loop(
    interval: float,
    steps: int,
    once: bool,
    batch: int,
    with_approval: bool,
    approve_timeout: float,
) -> int:
    settings = Settings()
    engine = make_engine(settings.database_url)
    factory = make_session_factory(engine)
    processed_total = 0
    try:
        while True:
            db = factory()
            try:
                service = build_service(db)
                queued = await service.list_queued_tasks(batch)
            finally:
                db.close()
            for task in queued:
                if with_approval:
                    await process_one_with_approval(factory, task, steps, approve_timeout)
                else:
                    await process_one(factory, task, steps)
                processed_total += 1
            if once:
                break
            if not queued:
                await asyncio.sleep(interval)
    finally:
        engine.dispose()
    return processed_total


def main() -> int:
    parser = argparse.ArgumentParser(prog="atlas-mock-worker")
    parser.add_argument("--once", action="store_true", help="只处理一轮后退出")
    parser.add_argument("--interval", type=float, default=5.0, help="轮询间隔秒")
    parser.add_argument("--steps", type=int, default=3, help="每个模拟步骤数")
    parser.add_argument("--batch", type=int, default=5, help="每轮领取任务数")
    parser.add_argument(
        "--with-approval",
        action="store_true",
        help="模拟链路中发起 L4 外发审批并走完整操作账本（DemoSender 模拟外发）",
    )
    parser.add_argument(
        "--approve-timeout", type=float, default=300.0, help="等待人工审批决定的秒数"
    )
    args = parser.parse_args()
    processed = asyncio.run(
        run_loop(
            interval=args.interval,
            steps=args.steps,
            once=args.once,
            batch=args.batch,
            with_approval=args.with_approval,
            approve_timeout=args.approve_timeout,
        )
    )
    print(f"本轮处理 {processed} 个任务")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
