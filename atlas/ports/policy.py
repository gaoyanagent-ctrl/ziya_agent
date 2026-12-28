"""策略端口（M05 / W05）：冻结给 W04（模型网关出站检查）与 W07（工具调用前置检查）消费。

端口为 Protocol；默认实现为领域层纯函数 evaluate_policy（无 I/O）。
W04/W07 只依赖本端口，不依赖具体实现；策略表与计算顺序的变更须走 ADR。
"""

from __future__ import annotations

from typing import Protocol

from atlas.domain.policy import ActionProposal, PolicyContext, PolicyOutcome


class PolicyPort(Protocol):
    """策略评估端口：默认拒绝，计算顺序见 atlas.domain.policy.evaluate_policy。"""

    async def evaluate(self, proposal: ActionProposal, context: PolicyContext) -> PolicyOutcome: ...


class DefaultPolicy:
    """默认策略实现：直接委托领域纯函数；计算表由领域层冻结。"""

    async def evaluate(self, proposal: ActionProposal, context: PolicyContext) -> PolicyOutcome:
        from atlas.domain.policy import evaluate_policy

        return evaluate_policy(proposal, context)
