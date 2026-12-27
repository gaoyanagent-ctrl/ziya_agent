"""模拟 Worker（W02）：把 QUEUED 任务驱动到完成，产生完整事件序列。

诚实声明：这是模拟执行——不调用 LangGraph、真实工具或真实模型，
也不产生真实成果；真实持久化执行（租约、FOR UPDATE SKIP LOCKED、
检查点恢复）在 W03 实现。本脚本用于联调事件流与状态机。

用法（仓库根目录）：
    uv run python -m apps.worker.mock_worker --once --steps 3
    uv run python -m apps.worker.mock_worker --interval 5
"""

from __future__ import annotations

import argparse
import asyncio

from sqlalchemy.orm import Session

from apps.api.config import Settings
from atlas.adapters.clock import SystemClock
from atlas.adapters.db import make_engine, make_session_factory
from atlas.adapters.repositories import (
    SqlIdempotencyRepository,
    SqlProjectRepository,
    SqlRunRepository,
    SqlTaskEventRepository,
    SqlTaskRepository,
)
from atlas.application.task import TaskService
from atlas.domain.task import TaskStatus
from atlas.ports.task import TaskRecord

TRACE_ID = "mock-worker"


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
    args = parser.parse_args()
    processed = asyncio.run(
        run(interval=args.interval, steps=args.steps, once=args.once, batch=args.batch)
    )
    print(f"本轮处理 {processed} 个任务")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
