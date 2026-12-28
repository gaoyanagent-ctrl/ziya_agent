#!/usr/bin/env python3
"""路由日志样例生成（W04 交付物）。

用 HTTP 模拟器跑 AT04 等价场景（私密出口零、获准回退、429 重试、错误 JSON、
缺失价格），经 FileJsonlUsageSink 落盘为 JSONL 样例：
docs/examples/w04-routing-log.jsonl。

注意：样例中的供应商均为模拟器（.example.invalid 域名不会真实到达），
真实 Spark 的可核查调用证据见能力探测报告与验收记录。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from atlas.adapters.model_gateway.simulator import SimulatedBackend, build_simulated_adapter  # noqa: E402
from atlas.adapters.model_gateway.usage_sink import FileJsonlUsageSink  # noqa: E402
from atlas.application.model_gateway import ModelGateway  # noqa: E402
from atlas.domain.model_gateway import (  # noqa: E402
    ContextSegments,
    DataLevel,
    GatewayError,
    ModelMode,
    ModelRequest,
    ProviderKind,
    ProviderSpec,
)
from atlas.ports.policy import DefaultPolicy  # noqa: E402

PRIVATE_DOMAIN = "myllmapi.example.invalid"
COMMERCIAL_DOMAIN = "commercial-sim.example.invalid"


async def run(out_path: str) -> int:
    specs = [
        ProviderSpec(
            provider_id="spark-sim",
            kind=ProviderKind.PRIVATE_NET,
            base_url=f"https://{PRIVATE_DOMAIN}",
            models=("emerald-sim",),
            quality_score=8.0,
            price=None,
            simulated=True,
        ),
        ProviderSpec(
            provider_id="commercial-sim",
            kind=ProviderKind.CLOUD,
            base_url=f"https://{COMMERCIAL_DOMAIN}",
            models=("commercial-sim-1",),
            quality_score=6.0,
            simulated=True,
        ),
    ]
    backends = {}
    adapters = {}
    for spec in specs:
        backend = SimulatedBackend(default_text=f"{spec.provider_id} 样例回复")
        adapter, _ = build_simulated_adapter(
            provider_id=spec.provider_id,
            base_url=spec.base_url,
            model_id=spec.models[0],
            backend=backend,
        )
        backends[spec.provider_id] = backend
        adapters[spec.provider_id] = adapter

    sleeps: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    sink = FileJsonlUsageSink(out_path)
    # 清空旧样例，保证每次生成全新
    Path(out_path).write_text("", encoding="utf-8")
    gateway = ModelGateway(
        specs=specs,
        adapters=adapters,
        policy=DefaultPolicy(),
        usage_sink=sink,
        sleep=record_sleep,
    )

    def request(**overrides) -> ModelRequest:
        base = dict(
            request_id="sample",
            purpose="路由日志样例",
            privacy=DataLevel.PUBLIC,
            allowed_targets=frozenset({PRIVATE_DOMAIN, COMMERCIAL_DOMAIN}),
            context=ContextSegments(goal="样例目标"),
            mode=ModelMode.AUTO,
            owner_id="owner-sample",
            task_id="task-sample",
            step_id="step-sample",
        )
        base.update(overrides)
        return ModelRequest(**base)

    # 场景 1：公开任务 auto 模式（私网评测分高 → 私网）
    await gateway.generate(request(request_id="sample-public-auto"))
    # 场景 2：私密请求 private 模式（云出口为零）
    await gateway.generate(
        request(request_id="sample-private", mode=ModelMode.PRIVATE, privacy=DataLevel.PERSONAL)
    )
    # 场景 3：429 重试后成功（退避 2s/4s，sleep 注入不真实等待）
    backends["spark-sim"].inject("rate_limit", times=2)
    await gateway.generate(request(request_id="sample-429-retry"))
    # 场景 4：错误 JSON 按次数停止（修正一次后失败）
    backends["spark-sim"].inject("bad_json", times=2)
    with contextlib.suppress(GatewayError):
        await gateway.generate(
            request(request_id="sample-bad-json", output_schema={"type": "object"})
        )
    # 场景 5：缺失价格（spark 注册项无报价 → cost null / 展示未知）
    await gateway.generate(request(request_id="sample-missing-price"))

    lines = Path(out_path).read_text(encoding="utf-8").strip().splitlines()
    print(f"路由日志样例已写入 {out_path}（{len(lines)} 条）")
    print(f"退避记录（注入 sleep）：{sleeps}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 W04 路由日志样例")
    parser.add_argument(
        "--out", default=str(REPO_ROOT / "docs" / "examples" / "w04-routing-log.jsonl")
    )
    args = parser.parse_args()
    return asyncio.run(run(args.out))


if __name__ == "__main__":
    raise SystemExit(main())
