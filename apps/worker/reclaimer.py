"""回收器（M03 / W03 交付物）：过期租约回收与重任务槽位转移。

扫描间隔 15 秒（Atlas-02 §3.2 第 1 条冻结）。重取得保证：
租约 60 秒 + 扫描 15 秒 → 最坏约 75 秒 + 处置时间 < 120 秒（AT03 通过条件）。

回收分支（§3.2 第 7 条，进程崩溃同样落入）：
- RUNNING：账本无未知写 → RETRY_WAIT 立即可再领取；有未知写 → NEEDS_REVIEW
- PAUSING：检查点已保存 → PAUSED；未保存 → QUEUED（暂停意图未完成）
- CANCELLING：账本干净 → CANCELLED；有未知写 → NEEDS_REVIEW
重任务槽位：持有者租约过期即转移（「先确认旧隔离实例已停止」在 W03 假工具
阶段以租约过期且无法心跳为判据；真实隔离实例确认随 W09 引入——诚实标记）。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib

from sqlalchemy.orm import Session, sessionmaker

from apps.api.config import Settings
from atlas.adapters.clock import SystemClock
from atlas.adapters.db import make_engine, make_session_factory
from atlas.adapters.repositories import (
    SqlHeavySlotRepository,
    SqlOperationRepository,
    SqlRunRepository,
    SqlTaskEventRepository,
    SqlTaskRepository,
)
from atlas.application.execution import (
    HEAVY_SLOT_NAME,
    RECLAIM_SCAN_SECONDS,
    ExecutionService,
    HeavySlotService,
)
from atlas.ports.auth import Clock


class Reclaimer:
    def __init__(
        self,
        *,
        factory: sessionmaker[Session],
        clock: Clock | None = None,
        scan_seconds: int = RECLAIM_SCAN_SECONDS,
    ):
        self._factory = factory
        self._clock = clock or SystemClock()
        self._scan_seconds = scan_seconds
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    async def run_forever(self) -> None:
        while not self._stop.is_set():
            await self.reclaim_once()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=self._scan_seconds)

    async def reclaim_once(self) -> dict:
        """扫描一轮：回收过期租约运行与槽位。返回处置摘要。"""
        db = self._factory()
        try:
            execution = ExecutionService(
                tasks=SqlTaskRepository(db),
                runs=SqlRunRepository(db),
                events=SqlTaskEventRepository(db),
                operations=SqlOperationRepository(db),
                clock=self._clock,
                db=db,
            )
            now = self._clock.now()
            expired = await SqlRunRepository(db).find_expired(now)
            actions: dict[str, str] = {}
            slot_repo = SqlHeavySlotRepository(db)
            for run in expired:
                # 先转移该运行持有的重任务槽位，再处置任务状态
                await slot_repo.release_run(HEAVY_SLOT_NAME, run.id)
                db.commit()
                action = await execution.reclaim_expired_run(run.id)
                actions[run.id] = action
            slots = HeavySlotService(slots=slot_repo, clock=self._clock, db=db)
            slots_reclaimed = await slots.reclaim_expired()
            return {
                "runs_expired": len(expired),
                "actions": actions,
                "slots_reclaimed": slots_reclaimed,
            }
        finally:
            db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Atlas 回收器（W03）")
    parser.add_argument("--once", action="store_true", help="只扫描一轮后退出")
    parser.add_argument("--scan-seconds", type=int, default=RECLAIM_SCAN_SECONDS)
    args = parser.parse_args()
    settings = Settings()
    engine = make_engine(settings.database_url)
    factory = make_session_factory(engine)
    reclaimer = Reclaimer(factory=factory, scan_seconds=args.scan_seconds)

    async def _run() -> None:
        if args.once:
            summary = await reclaimer.reclaim_once()
            print("reclaim once:", summary)
            return
        with contextlib.suppress(KeyboardInterrupt):
            await reclaimer.run_forever()

    asyncio.run(_run())


if __name__ == "__main__":
    main()
