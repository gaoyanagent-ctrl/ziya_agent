"""W13 压测脚本：并发查询基线（Q02 口径的轻量本地基线）。

对目标服务发起登录 + 并发查询（任务列表/健康/任务详情），输出 p50/p95/p99
与错误数。基线目标：普通状态查询 p95 ≤ 500 ms（共享开发机口径，
目标云电脑需复测，见问题清单）。

用法：uv run python scripts/loadtest_w13.py --base-url http://127.0.0.1:8090 \\
    --login gaoyan --password ... [--concurrency 5] [--total 200]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
import urllib.request


def _request(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    started = time.perf_counter()
    with urllib.request.urlopen(req, timeout=10) as response:
        response.read()
    return (time.perf_counter() - started) * 1000


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(fraction * len(ordered)))
    return ordered[index]


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--login", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--total", type=int, default=200)
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    # 登录拿 Cookie（urllib 不保留 CookieJar，这里用 http.cookiejar）
    import http.cookiejar

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def timed(url: str, method: str = "GET", body: dict | None = None) -> float:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        started = time.perf_counter()
        with opener.open(req, timeout=10) as response:
            response.read()
        return (time.perf_counter() - started) * 1000

    loop = asyncio.get_running_loop()

    async def worker(queue: asyncio.Queue) -> list[float]:
        latencies: list[float] = []
        while True:
            item = await queue.get()
            if item is None:
                queue.task_done()
                return latencies
            try:
                latency = await loop.run_in_executor(None, timed, base + item)
                latencies.append(latency)
            except Exception:
                latencies.append(float("inf"))
            queue.task_done()

    # 登录
    login_ms = await loop.run_in_executor(
        None,
        timed,
        base + "/api/v1/sessions",
        "POST",
        {"login": args.login, "password": args.password, "device": "loadtest"},
    )

    queue: asyncio.Queue = asyncio.Queue()
    endpoints = ["/api/v1/tasks?limit=20", "/api/v1/health", "/readyz"]
    for index in range(args.total):
        queue.put_nowait(endpoints[index % len(endpoints)])
    workers = [asyncio.create_task(worker(queue)) for _ in range(args.concurrency)]
    started = time.perf_counter()
    for _ in range(args.concurrency):
        queue.put_nowait(None)
    results = await asyncio.gather(*workers)
    elapsed = time.perf_counter() - started

    latencies = [value for part in results for value in part]
    errors = sum(1 for value in latencies if value == float("inf"))
    finite = [value for value in latencies if value != float("inf")]
    report = {
        "login_ms": round(login_ms, 1),
        "total": len(latencies),
        "errors": errors,
        "elapsed_seconds": round(elapsed, 2),
        "p50_ms": round(statistics.median(finite), 1) if finite else None,
        "p95_ms": round(percentile(finite, 0.95), 1) if finite else None,
        "p99_ms": round(percentile(finite, 0.99), 1) if finite else None,
        "q02_gate_p95_le_500ms": (percentile(finite, 0.95) <= 500) if finite else False,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
