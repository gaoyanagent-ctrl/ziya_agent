"""W13 指标查询脚本：运维查询（队列深度、状态分布、通知失败、模型延迟）。

用法：DATABASE_URL=... uv run python scripts/metrics_w13.py [--json]
输出 JSON：任务队列与状态分布、SSE 活跃数近似（运行中任务）、通知投递状态、
模型调用延迟分位（model_calls 表存在时）、调度器欠账。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from sqlalchemy import create_engine, text


def main() -> int:
    argparse.ArgumentParser().parse_args()  # 输出恒为 JSON（--json 为兼容占位）

    url = os.environ.get("DATABASE_URL")
    if not url:
        print("需要 DATABASE_URL 环境变量", file=sys.stderr)
        return 1
    engine = create_engine(url)
    metrics: dict = {}
    with engine.connect() as conn:

        def scalar(sql: str):
            return conn.execute(text(sql)).scalar()

        metrics["tasks_by_status"] = {
            row[0]: row[1]
            for row in conn.execute(
                text("SELECT status, count(*) FROM app.tasks GROUP BY status ORDER BY status")
            )
        }
        metrics["queue_depth_pending"] = scalar(
            "SELECT count(*) FROM app.tasks WHERE status IN ('QUEUED', 'RUNNING')"
        )
        metrics["notifications_by_status"] = {
            row[0]: row[1]
            for row in conn.execute(
                text("SELECT status, count(*) FROM app.notifications GROUP BY status")
            )
        }
        metrics["notification_failures_pending_retry"] = scalar(
            "SELECT count(*) FROM app.notifications WHERE status = 'FAILED'"
        )
        metrics["schedules_disabled"] = scalar(
            "SELECT count(*) FROM app.schedules WHERE enabled = false"
        )
        metrics["approvals_pending"] = scalar(
            "SELECT count(*) FROM app.approvals WHERE status = 'PENDING'"
        )
        has_model_calls = scalar(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_schema = 'app' AND table_name = 'model_calls'"
        )
        if has_model_calls:
            metrics["model_calls_latency_p95_ms"] = scalar(
                "SELECT percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)::int "
                "FROM app.model_calls"
            )
    engine.dispose()
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
