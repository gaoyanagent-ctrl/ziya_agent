"""确定性计划推导（M03 / W03）。

W03 不接模型（W04 接入）：计划来源为确定性约定——
1. goal 为 JSON 对象且含 plan 数组时直接使用（测试与故障注入脚本用约定）；
2. 否则按 kind 生成默认只读/重任务计划。
模型规划接入后，本模块退化为「模型建议 + 校验缩小范围」的适配层（§3.2 第 4 条）。
"""

from __future__ import annotations

import json

from atlas.graphs.state import PlanStep

#: 各 kind 的默认计划（W03 假工具；真实计划随 W04）
DEFAULT_PLANS: dict[str, list[PlanStep]] = {
    "chat": [{"step_id": "s1", "tool": "fake.echo", "args": {"text": "你好"}}],
    "research": [
        {"step_id": "s1", "tool": "fake.read", "args": {"source": "demo"}},
        {"step_id": "s2", "tool": "fake.echo", "args": {"text": "研究摘要"}, "depends_on": ["s1"]},
    ],
    "knowledge": [{"step_id": "s1", "tool": "fake.read", "args": {"source": "kb-demo"}}],
    "build": [
        {"step_id": "s1", "tool": "fake.heavy_build", "args": {"target": "demo"}},
        {
            "step_id": "s2",
            "tool": "fake.read",
            "args": {"source": "build-output"},
            "depends_on": ["s1"],
        },
    ],
    "learn": [
        {"step_id": "s1", "tool": "fake.read", "args": {"source": "material"}},
        {"step_id": "s2", "tool": "fake.echo", "args": {"text": "学习小结"}, "depends_on": ["s1"]},
    ],
}


def derive_plan(goal: str, kind: str) -> list[PlanStep]:
    """从目标推导确定性计划；JSON 约定优先，kind 默认兜底。"""
    text = (goal or "").strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            data = None
        if isinstance(data, dict) and isinstance(data.get("plan"), list) and data["plan"]:
            return list(data["plan"])
    return list(DEFAULT_PLANS.get(kind, DEFAULT_PLANS["chat"]))
