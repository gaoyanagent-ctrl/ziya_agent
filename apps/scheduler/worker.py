"""调度 Worker（M11 / W11 交付物：调度入口）。

每 SCAN_INTERVAL_SECONDS（15 秒）一轮：
1. tick：锁定到期计划（FOR UPDATE SKIP LOCKED）→ 唯一触发 + 任务 + 推进 next_at；
2. sync_task_notifications：任务生命周期（完成/待批/失败/核查）→ 站内消息（幂等）；
3. retry_notifications：通知独立投递/退避重试（绝不重跑业务任务）。

用法（仓库根目录）：
    uv run python -m apps.scheduler.worker --once        # 单轮扫描（cron/systemd 定时器）
    uv run python -m apps.scheduler.worker --interval 15  # 常驻循环

诚实标记：本模块交付调度入口与循环纪律；常驻进程的系统级部署
（systemd/supervisor 单元、开机自启、监控告警）不在 W11 验收范围，
验收以测试直接调用 tick()/run_once() 为准（见 W11-AT11 验收记录）。
外部推送渠道为可选能力：未配置推送渠道时通知诚实标记不可达并退避重试。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import time

from sqlalchemy.orm import Session, sessionmaker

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
from atlas.adapters.scheduling.repository import (
    SqlNotificationRepository,
    SqlOutboxRepository,
    SqlScheduleRepository,
    SqlTriggerRepository,
)
from atlas.application.scheduling import SchedulerService
from atlas.application.task import TaskService
from atlas.domain.scheduling import SCAN_INTERVAL_SECONDS
from atlas.ports.auth import Clock

logger = logging.getLogger(__name__)


def build_scheduler(db: Session, clock: Clock) -> SchedulerService:
    """装配调度服务（API 进程与 worker 进程共用同一套适配器）。"""
    task_repo = SqlTaskRepository(db)
    events = SqlTaskEventRepository(db)
    task_service = TaskService(
        tasks=task_repo,
        events=events,
        idempotency=SqlIdempotencyRepository(db),
        projects=SqlProjectRepository(db),
        runs=SqlRunRepository(db),
        clock=clock,
        db=db,
    )
    return SchedulerService(
        schedules=SqlScheduleRepository(db),
        triggers=SqlTriggerRepository(db),
        notifications=SqlNotificationRepository(db),
        outbox=SqlOutboxRepository(db),
        tasks=task_service,
        task_repo=task_repo,
        events=events,
        clock=clock,
        db=db,
        # 诚实标记：外部推送渠道未配置（可选能力）；配置后在此注入真实渠道适配器
        push_channel=None,
    )


async def run_once(factory: sessionmaker[Session], clock: Clock) -> dict:
    """执行一轮完整扫描（触发 + 消息同步 + 通知重试）。测试与 --once 共用。"""
    now = clock.now()
    with factory() as db:
        try:
            scheduler = build_scheduler(db, clock)
            stats = await scheduler.tick(now)
            stats["notifications_synced"] = await scheduler.sync_task_notifications(now)
            stats["delivery"] = await scheduler.retry_notifications(now)
            db.commit()
            return stats
        except Exception:
            db.rollback()
            raise


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Atlas 调度 Worker（W11）")
    parser.add_argument(
        "--once", action="store_true", help="只执行一轮扫描（适合 cron/systemd 定时器）"
    )
    parser.add_argument(
        "--interval", type=int, default=SCAN_INTERVAL_SECONDS, help="扫描间隔秒数（默认 15）"
    )
    args = parser.parse_args(argv)

    settings = Settings()
    engine = make_engine(settings.database_url)
    factory = make_session_factory(engine)
    clock = SystemClock()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logger.info(
        "调度 Worker 启动（interval=%ss once=%s database=%s）",
        args.interval,
        args.once,
        settings.database_url.split("@")[-1],
    )
    while True:
        try:
            stats = asyncio.run(run_once(factory, clock))
            logger.info("调度扫描完成：%s", stats)
        except KeyboardInterrupt:
            raise
        except Exception:
            logger.exception("调度扫描失败（下一轮重试）")
        if args.once:
            break
        time.sleep(max(1, args.interval))
    engine.dispose()


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        main()
