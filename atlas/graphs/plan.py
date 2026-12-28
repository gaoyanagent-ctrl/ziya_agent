"""计划校验（M03 / W03；Atlas-02 §3.2 第 4 条）。

校验无环、工具存在、参数合法；模型建议只能缩小允许范围（allowed_tools
由调用方传入注册表子集），校验本身不扩权。
"""

from __future__ import annotations

from atlas.graphs.state import PlanStep


class PlanError(Exception):
    """计划非法：errors 为机器可读原因列表。"""

    def __init__(self, errors: list[dict]):
        super().__init__("计划校验失败")
        self.errors = errors


def _err(code: str, message: str, step_id: str = "") -> dict:
    return {"code": code, "message": message, "step_id": step_id}


def validate_plan(plan: list[PlanStep], allowed_tools: frozenset[str] | set[str]) -> list[dict]:
    """返回错误列表；空列表表示合法。"""
    errors: list[dict] = []
    if not isinstance(plan, list) or not plan:
        return [_err("PLAN_EMPTY", "计划必须是非空步骤数组")]
    seen_ids: set[str] = set()
    for i, step in enumerate(plan):
        step_id = str(step.get("step_id", ""))
        if not step_id:
            errors.append(_err("STEP_ID_MISSING", f"第 {i} 步缺少 step_id", step_id))
            continue
        if step_id in seen_ids:
            errors.append(_err("STEP_ID_DUPLICATE", "step_id 重复", step_id))
        seen_ids.add(step_id)
        tool = str(step.get("tool", ""))
        if not tool:
            errors.append(_err("TOOL_MISSING", "缺少 tool", step_id))
        elif tool not in allowed_tools:
            errors.append(_err("TOOL_UNKNOWN", f"工具不存在或不在允许范围：{tool}", step_id))
        args = step.get("args")
        if args is not None and not isinstance(args, dict):
            errors.append(_err("ARGS_INVALID", "args 必须是对象", step_id))
        args_ref = step.get("args_ref", "")
        if args_ref is not None and not isinstance(args_ref, str):
            errors.append(_err("ARGS_REF_INVALID", "args_ref 必须是字符串", step_id))
        depends = step.get("depends_on") or []
        if not isinstance(depends, list) or any(not isinstance(d, str) for d in depends):
            errors.append(_err("DEPENDS_INVALID", "depends_on 必须是字符串数组", step_id))
    # 依赖引用存在性
    for step in plan:
        step_id = str(step.get("step_id", ""))
        for dep in step.get("depends_on") or []:
            if dep not in seen_ids:
                errors.append(_err("DEPENDS_UNKNOWN", f"依赖不存在：{dep}", step_id))
    # 无环检查（Kahn 拓扑排序）
    if not errors:
        cycle = _find_cycle(plan)
        if cycle:
            errors.append(_err("PLAN_CYCLE", "依赖存在环：" + " → ".join(cycle)))
    return errors


def _find_cycle(plan: list[PlanStep]) -> list[str]:
    """返回一个环路径（含重复首尾节点）；无环返回空列表。"""
    indegree: dict[str, int] = {str(s.get("step_id", "")): 0 for s in plan}
    adjacency: dict[str, list[str]] = {s_id: [] for s_id in indegree}
    for step in plan:
        src = str(step.get("step_id", ""))
        for dep in step.get("depends_on") or []:
            if dep in adjacency:
                adjacency[dep].append(src)
                indegree[src] += 1
    queue = [s_id for s_id, deg in indegree.items() if deg == 0]
    visited = 0
    while queue:
        node = queue.pop()
        visited += 1
        for nxt in adjacency[node]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    if visited == len(indegree):
        return []
    # 从任一未访问节点 DFS 找回路
    remaining = {s_id for s_id, deg in indegree.items() if deg > 0}
    stack = [next(iter(remaining))]
    path: list[str] = []
    on_path: set[str] = set()

    def dfs(node: str) -> list[str] | None:
        path.append(node)
        on_path.add(node)
        for nxt in adjacency[node]:
            if nxt in on_path:
                return path[path.index(nxt) :] + [nxt]
            if nxt in remaining:
                found = dfs(nxt)
                if found:
                    return found
        path.pop()
        on_path.discard(node)
        return None

    return dfs(stack[0]) or []
