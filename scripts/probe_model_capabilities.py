#!/usr/bin/env python3
"""能力探测脚本（W04 交付物：能力探测报告）。

对注册表中的供应商逐项探测：生成 / 流式 / JSON / 工具调用 / 视觉 / 上下文长度 / 限流。
- 真实供应商：逐项实测记录（生成、流式、JSON、工具调用各产生一次可核查调用）。
- 模拟供应商：行为验证，结论一律标记 simulated（不冒充真实能力）。
- 视觉 / 上下文长度 / 限流：默认不压测，如实标记 unverified（issue #3；
  限流与上下文上限未知时 hammering 会放大风险，预算按保守口径设计）。

密钥只从注册表指定的文件路径读取；本脚本任何输出不含密钥明文。

用法：
    uv run python scripts/probe_model_capabilities.py \
        [--config deploy/model-providers.json] \
        [--out docs/examples/w04-capability-probe-report.md]
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from atlas.adapters.model_gateway.factory import build_adapter  # noqa: E402
from atlas.adapters.model_gateway.registry import load_registry  # noqa: E402
from atlas.adapters.model_gateway.simulator import probe_simulated  # noqa: E402
from atlas.domain.model_gateway import (  # noqa: E402
    CapabilityProbeRecord,
    ModelCapability,
    ProbeStatus,
    ProviderSpec,
)

ALL_CAPABILITIES: list[ModelCapability] = [
    ModelCapability.GENERATE,
    ModelCapability.STREAM,
    ModelCapability.JSON_MODE,
    ModelCapability.TOOL_CALLS,
    ModelCapability.VISION,
    ModelCapability.CONTEXT_LENGTH,
    ModelCapability.RATE_LIMIT,
]

STATUS_LABEL = {
    ProbeStatus.PASS: "真实通过",
    ProbeStatus.FAIL: "失败",
    ProbeStatus.UNVERIFIED: "未验证",
    ProbeStatus.SIMULATED: "模拟",
}


async def probe_provider(spec: ProviderSpec) -> list[CapabilityProbeRecord]:
    if spec.simulated:
        return await probe_simulated(ALL_CAPABILITIES, spec.provider_id)
    adapter = build_adapter(spec)
    try:
        return await adapter.probe(ALL_CAPABILITIES)
    finally:
        await adapter.aclose()


def render_report(
    results: dict[str, list[CapabilityProbeRecord]],
    specs: list[ProviderSpec],
    config_path: str,
) -> str:
    now = datetime.now(UTC).isoformat(timespec="seconds")
    lines: list[str] = [
        "# W04 模型能力探测报告",
        "",
        f"**探测时间** {now} ・ **注册表** {config_path} ・ **工单** W04（交付物：能力探测报告）",
        "",
        "状态标签约定：真实通过 / 失败 / 未验证 / 模拟（Atlas 诚实标记规范）。",
        "密钥只从注册表指定的文件路径读取，本报告不含任何密钥明文。",
        "",
    ]
    for spec in specs:
        records = results.get(spec.provider_id, [])
        kind_label = "私网批准" if spec.kind.value == "private_net" else "商业云"
        sim_label = "（HTTP 模拟器）" if spec.simulated else ""
        lines += [
            f"## 供应商 {spec.provider_id}（{kind_label}{sim_label}）",
            "",
            f"- 地址：{spec.base_url} ・ 模型：{', '.join(spec.models)}",
            f"- 说明：{spec.notes or '无'}",
            "",
            "| 能力 | 状态 | 说明 | 实测时间 |",
            "|---|---|---|---|",
        ]
        for record in records:
            measured = (
                record.measured_at.isoformat(timespec="seconds") if record.measured_at else "-"
            )
            detail = record.detail.replace("|", "\\|")
            lines.append(
                f"| {record.capability.value} | {STATUS_LABEL[record.status]} "
                f"| {detail} | {measured} |"
            )
        lines.append("")
    lines += [
        "## 诚实标记与已知缺口",
        "",
        "- 视觉（vision）、上下文长度（context_length）、限流（rate_limit）默认不压测，",
        "  标记「未验证」；上下文上限与限流行为登记为 issue #3，需服务方文档或受控探测。",
        "- 上下文预算按保守口径设计：先保留输出（30%，最低 256 token，覆盖 qwen4 推理",
        "  模型思维链）与工具空间；token 估算口径见 ADR-0007。",
        "- 模拟供应商（commercial-sim）的能力结论为「模拟」，不代表真实商业 API 能力；",
        "  本环境无获准商业 API（environment.md §3.3）。",
        "- 生成/流式/JSON/工具调用四项对真实供应商为逐项实测：每项产生一次可核查调用。",
        "",
    ]
    return "\n".join(lines)


async def run(config_path: str, out_path: str) -> int:
    specs = load_registry(config_path)
    if not specs:
        print("注册表为空，无可探测供应商", file=sys.stderr)
        return 1
    results: dict[str, list[CapabilityProbeRecord]] = {}
    for spec in specs:
        print(
            f"探测供应商 {spec.provider_id}（{'模拟' if spec.simulated else '真实'}）...",
            flush=True,
        )
        results[spec.provider_id] = await probe_provider(spec)
        for record in results[spec.provider_id]:
            print(f"  {record.capability.value}: {STATUS_LABEL[record.status]} — {record.detail}")
    report = render_report(results, specs, config_path)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    print(f"探测报告已写入 {out}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Atlas 模型能力探测（W04）")
    parser.add_argument("--config", default=str(REPO_ROOT / "deploy" / "model-providers.json"))
    parser.add_argument(
        "--out", default=str(REPO_ROOT / "docs" / "examples" / "w04-capability-probe-report.md")
    )
    args = parser.parse_args()
    return asyncio.run(run(args.config, args.out))


if __name__ == "__main__":
    raise SystemExit(main())
