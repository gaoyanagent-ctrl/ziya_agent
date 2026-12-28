"""孤立文件回收作业（M10 / W10）。

核对存储卷与登记清单：删除未登记且超过宽限期的文件（含临时目录残留）。
已登记文件永不被触碰；宽限期保护进行中的上传（ADR-0003）。

用法（仓库根目录）：
    uv run python -m apps.worker.orphan_reclaim --once --grace-seconds 3600
    uv run python -m apps.worker.orphan_reclaim --interval 300
"""

from __future__ import annotations

import argparse
import asyncio

from apps.api.config import Settings
from atlas.adapters.clock import SystemClock
from atlas.adapters.db import make_engine, make_session_factory
from atlas.adapters.repositories import (
    SqlArtifactRepository,
    SqlIdempotencyRepository,
    SqlProjectRepository,
)
from atlas.adapters.storage import LocalObjectStore
from atlas.application.artifact import ArtifactService


def build_service(db, store: LocalObjectStore) -> ArtifactService:
    return ArtifactService(
        artifacts=SqlArtifactRepository(db),
        projects=SqlProjectRepository(db),
        idempotency=SqlIdempotencyRepository(db),
        store=store,
        clock=SystemClock(),
        db=db,
    )


async def run_once(settings: Settings, grace_seconds: int) -> None:
    engine = make_engine(settings.database_url)
    factory = make_session_factory(engine)
    store = LocalObjectStore(settings.artifact_root)
    db = factory()
    try:
        service = build_service(db, store)
        report = await service.reclaim_orphans(grace_seconds=grace_seconds)
        print(
            f"回收完成：孤立对象 {len(report.removed_final)} 个，"
            f"临时文件 {len(report.removed_temp)} 个"
        )
    finally:
        db.close()
        engine.dispose()


async def run_interval(settings: Settings, grace_seconds: int, interval: int) -> None:
    while True:
        await run_once(settings, grace_seconds)
        await asyncio.sleep(interval)


def main() -> None:
    parser = argparse.ArgumentParser(description="孤立成果文件回收（W10）")
    parser.add_argument("--once", action="store_true", help="执行一次后退出")
    parser.add_argument("--interval", type=int, default=0, help="循环间隔秒数")
    parser.add_argument("--grace-seconds", type=int, default=3600, help="孤立判定宽限期")
    args = parser.parse_args()
    settings = Settings()
    if args.once or args.interval <= 0:
        asyncio.run(run_once(settings, args.grace_seconds))
    else:
        asyncio.run(run_interval(settings, args.grace_seconds, args.interval))


if __name__ == "__main__":
    main()
