"""真实 Worker（M03 / W03）：租约领取 → 图执行 → 心跳 → 结果处置。

与 mock_worker（W02 夹具，保留）的区别：本 Worker 走真实租约
（FOR UPDATE SKIP LOCKED）、fencing 提交、PostgresSaver 检查点与重任务槽位。

关键纪律（Atlas-02 §3.2）：
- 心跳 15 秒、租约 60 秒；心跳使用独立会话，不与图执行会话交错；
- 租约丢失立即停止提交（LeaseLostError 由 fencing 提交拒绝兜底）；
- 步骤边界检查 pause/cancel：暂停时不启动新工具；
- 检查点 thread_id = run.id；恢复消息由服务端生成；
- 旧图兼容：run.graph_version 未注册 → 任务失败，不做未受测迁移。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import socket
import time
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from sqlalchemy.orm import Session, sessionmaker

from apps.api.config import Settings
from atlas.adapters.clock import SystemClock
from atlas.adapters.db import make_engine, make_session_factory
from atlas.adapters.learning.repository import SqlLessonRepository
from atlas.adapters.repositories import (
    SqlApprovalRepository,
    SqlAuditSink,
    SqlHeavySlotRepository,
    SqlIdempotencyRepository,
    SqlOperationRepository,
    SqlProjectRepository,
    SqlRunRepository,
    SqlTaskEventRepository,
    SqlTaskRepository,
)
from atlas.application.approval import ApprovalService
from atlas.application.execution import (
    GRAPH_VERSION,
    HEARTBEAT_SECONDS,
    LEASE_SECONDS,
    SLOT_RETRY_DELAY_SECONDS,
    ExecutionService,
    HeavySlotService,
    LeaseLostError,
)
from atlas.application.learning import LearningService
from atlas.application.task import TaskService
from atlas.domain.policy import (
    POLICY_VERSION,
    ActionEffect,
    ActionProposal,
    DataLevel,
    RiskLevel,
)
from atlas.domain.task import TaskStatus
from atlas.graphs import registry
from atlas.graphs.chat import CHAT_GRAPH_VERSION, W19_CHAT_GRAPH_VERSION, W20_CHAT_GRAPH_VERSION
from atlas.graphs.chat import register_default as register_chat_default
from atlas.graphs.checkpoints import make_checkpointer
from atlas.graphs.graph import register_default
from atlas.graphs.learning import LEARN_GRAPH_VERSION, build_learn_graph
from atlas.graphs.limits import DEFAULT_LIMITS, Limits
from atlas.graphs.planning import derive_plan
from atlas.graphs.query_rewrite import rewrite_search_queries
from atlas.graphs.research import RESEARCH_GRAPH_VERSION, build_research_graph
from atlas.graphs.runtime import (
    CONTROL_CANCEL,
    CONTROL_CANCEL_UNKNOWN,
    CONTROL_OK,
    CONTROL_PAUSE,
    GraphRuntime,
)
from atlas.graphs.tools import TOOLS
from atlas.ports.auth import Clock
from atlas.ports.execution import LeaseClaim

#: Worker 独立进程：显式注册默认图版本（否则注册表为空，任务将诚实失败
#: GRAPH_VERSION_UNSUPPORTED）。导入 graph 模块即触发注册，此处显式调用保证幂等。
register_default()
register_chat_default()

logger = logging.getLogger("atlas.worker")

#: W03 假工具提案版本（真实工具版本治理随 W07）
FAKE_TOOL_VERSION = "w03-fake-1"


#: chat 网关装配工厂：(db 会话, owner_id) → ModelGateway | None（W17；测试注入替身）
ChatGatewayFactory = Callable[[Session, str], Awaitable[Any]]
#: 调研服务装配工厂：(db 会话) → ResearchService（W18；测试注入替身）
ResearchServiceFactory = Callable[[Session], Awaitable[Any]]


@dataclass
class WorkerConfig:
    worker_id: str = ""
    lease_seconds: int = LEASE_SECONDS
    heartbeat_seconds: int = HEARTBEAT_SECONDS
    poll_seconds: float = 2.0
    max_runs: int | None = None  # 处理 N 个任务后退出（None=无限）
    idle_exit_seconds: float | None = None  # 空闲超过该秒数且未达 max_runs 时退出（脚本用）
    # A03 修复：模拟工具（fake.* / w03-1 默认图）仅限测试模式显式开启；
    # 生产路径默认禁用，能力缺失时任务诚实失败而非生成模拟成功回执。
    allow_simulated_tools: bool = False
    # W20 增补：调研查询 LLM 改写（口语目标关键词化）；默认关，部署显式开启，
    # 测试路径不触网（关闭时调研图保持原始查询行为）
    research_query_rewrite: bool = False


def default_worker_id() -> str:
    return socket.gethostname() + "-" + str(os.getpid())


class AtlasWorker:
    def __init__(
        self,
        *,
        factory: sessionmaker[Session],
        database_url: str,
        clock: Clock | None = None,
        config: WorkerConfig | None = None,
        limits: Limits = DEFAULT_LIMITS,
        chat_gateway_factory: ChatGatewayFactory | None = None,
        providers_config: str = "deploy/model-providers.json",
        routing_log_path: str = "var/model-routing-log.jsonl",
        research_service_factory: ResearchServiceFactory | None = None,
        research_recordings_path: str = "",
        agent_search_url: str = "",
        agent_search_token_file: str = "",
    ):
        self._factory = factory
        self._chat_gateway_factory = chat_gateway_factory
        self._providers_config = providers_config
        self._routing_log_path = routing_log_path
        self._research_service_factory = research_service_factory
        self._research_recordings_path = research_recordings_path
        self._agent_search_url = agent_search_url
        self._agent_search_token_file = agent_search_token_file
        self._database_url = database_url
        self._clock = clock or SystemClock()
        self._config = config or WorkerConfig()
        if not self._config.worker_id:
            self._config.worker_id = default_worker_id()
        self._limits = limits
        self._checkpointer: AsyncPostgresSaver | None = None
        self._lease_lost = False
        self._stop = asyncio.Event()

    def stop(self) -> None:
        self._stop.set()

    def _session(self) -> Session:
        return self._factory()

    def _execution(self, db: Session) -> ExecutionService:
        return ExecutionService(
            tasks=SqlTaskRepository(db),
            runs=SqlRunRepository(db),
            events=SqlTaskEventRepository(db),
            operations=SqlOperationRepository(db),
            clock=self._clock,
            db=db,
        )

    async def _assemble_chat_gateway(self, db: Session, owner_id: str):
        """W17：按任务属主装配对话网关（W16 DB 为准，空则受信 JSON 引导兜底）。

        返回 (gateway | None, 获准出站域名集合)。密钥只经文件路径读取；
        用量/路由记录进 FileJsonlUsageSink（路由日志供模型页展示）。
        """
        from atlas.adapters.model_config.repository import SqlModelProviderRepository
        from atlas.adapters.model_gateway.factory import build_adapter
        from atlas.adapters.model_gateway.registry import load_registry
        from atlas.adapters.model_gateway.usage_sink import FileJsonlUsageSink
        from atlas.application.model_config import ModelConfigService
        from atlas.application.model_gateway import ModelGateway
        from atlas.ports.policy import DefaultPolicy

        if self._chat_gateway_factory is not None:
            return await self._chat_gateway_factory(db, owner_id)

        try:
            records = await SqlModelProviderRepository(db).list_for_owner(owner_id)
            if records:
                specs = ModelConfigService.provider_specs(None, records)  # type: ignore[arg-type]
            else:
                specs = load_registry(self._providers_config)
        except (OSError, ValueError):
            return None, frozenset()
        usable = [spec for spec in specs if spec.available]
        if not usable:
            return None, frozenset()
        adapters = {spec.provider_id: build_adapter(spec) for spec in usable}
        gateway = ModelGateway(
            specs=usable,
            adapters=adapters,
            policy=DefaultPolicy(),
            usage_sink=FileJsonlUsageSink(self._routing_log_path),
        )
        return gateway, frozenset(spec.domain for spec in usable)

    async def _assemble_research_service(self, db: Session, claim: LeaseClaim):
        """真实搜索只允许本次明确授权的公开调研，旧任务缺授权时拒绝外发。"""
        if self._research_service_factory is not None:
            return await self._research_service_factory(db)
        from atlas.adapters.research.http_fetch import HttpFetchAdapter
        from atlas.adapters.research.resolver import SystemResolver
        from atlas.adapters.research.search_simulator import (
            RecordedSearchSource,
            UnavailableSearchSource,
        )
        from atlas.application.research import ResearchService

        search: Any
        if self._agent_search_url or self._agent_search_token_file:
            from atlas.adapters.research.agent_search import AgentSearchSource

            first = await SqlTaskEventRepository(db).list_after(claim.task.id, 0, limit=1)
            db.rollback()  # 不跨网络调用保留读事务
            allowed = (
                claim.task.kind == "research"
                and claim.task.privacy == "public"
                and first
                and first[0].type == "task.created"
                and first[0].payload.get("public_search") is True
            )
            search = (
                AgentSearchSource(self._agent_search_url, self._agent_search_token_file)
                if allowed
                else UnavailableSearchSource()
            )
        elif self._research_recordings_path:
            try:
                search = RecordedSearchSource.from_file(self._research_recordings_path)
            except (OSError, ValueError):
                search = UnavailableSearchSource()
        else:
            search = UnavailableSearchSource()
        return ResearchService(
            search=search,
            fetch=HttpFetchAdapter(resolver=SystemResolver()),
            browser=None,
            clock=self._clock,
        )

    async def _assemble_learning_service(self, db: Session) -> LearningService:
        """W20 B02：装配学习服务（与 API 同一口径：课程判分/进度持久化到业务库）。"""
        return LearningService(
            lessons=SqlLessonRepository(db),
            projects=SqlProjectRepository(db),
            idempotency=SqlIdempotencyRepository(db),
            clock=self._clock,
            db=db,
        )

    async def run_forever(self) -> int:
        processed = 0
        idle_deadline: float | None = None
        if self._config.idle_exit_seconds is not None:
            idle_deadline = time.monotonic() + self._config.idle_exit_seconds
        while not self._stop.is_set():
            outcome = await self.run_once()
            if outcome is None:
                if idle_deadline is not None and time.monotonic() >= idle_deadline:
                    break
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=self._config.poll_seconds)
                continue
            processed += 1
            if self._config.max_runs is not None and processed >= self._config.max_runs:
                break
        return processed

    async def run_once(self) -> str | None:
        """领取并执行一个任务；无任务可领返回 None。"""
        self._lease_lost = False
        db = self._session()
        try:
            execution = self._execution(db)
            claim = await execution.claim_next(
                self._config.worker_id,
                lease_seconds=self._config.lease_seconds,
                graph_version=GRAPH_VERSION,
                kind_graph_versions={
                    # W19：chat → w19-chat 多轮对话图（w17-chat 保留供旧运行恢复）
                    "chat": W20_CHAT_GRAPH_VERSION,
                    "research": RESEARCH_GRAPH_VERSION,
                    # W20 B02：learn → w14-learn 学习图（续答消费链路）
                    "learn": LEARN_GRAPH_VERSION,
                },
            )
        finally:
            db.close()
        if claim is None:
            return None
        return await self._execute(claim)

    async def _execute(self, claim: LeaseClaim) -> str:
        db = self._session()
        try:
            return await self._execute_inner(claim, db)
        finally:
            db.close()

    async def _execute_inner(self, claim: LeaseClaim, db: Session) -> str:
        execution = self._execution(db)
        # A03 修复：生产执行路径禁用模拟兜底——w03-1 默认图（fake.* 工具）未获准
        # 时诚实失败并明确告知不可用，绝不生成真实成功回执（含旧运行恢复）。
        if claim.run.graph_version == GRAPH_VERSION and not self._config.allow_simulated_tools:
            await execution.save_progress(
                claim,
                checkpoint_ref="",
                remaining_steps=None,
                step_event={
                    "step_id": "capability-gate",
                    "code": "CAPABILITY_UNAVAILABLE",
                    "message": (
                        "任务类型 "
                        + str(claim.task.kind)
                        + " 尚无真实执行能力；模拟工具已在生产路径禁用（审查项 A03），"
                        "任务不会以模拟结果标记成功"
                    ),
                },
            )
            await execution.complete(
                claim, outcome=TaskStatus.FAILED, error_code="CAPABILITY_UNAVAILABLE"
            )
            return "failed:CAPABILITY_UNAVAILABLE"
        slots = HeavySlotService(slots=SqlHeavySlotRepository(db), clock=self._clock, db=db)
        task_service = TaskService(
            tasks=SqlTaskRepository(db),
            events=SqlTaskEventRepository(db),
            idempotency=SqlIdempotencyRepository(db),
            projects=SqlProjectRepository(db),
            runs=SqlRunRepository(db),
            clock=self._clock,
            db=db,
        )
        approvals = ApprovalService(
            tasks=SqlTaskRepository(db),
            approvals=SqlApprovalRepository(db),
            operations=SqlOperationRepository(db),
            task_service=task_service,
            audit=SqlAuditSink(db),
            clock=self._clock,
            db=db,
        )
        heavy_held = {"value": False}

        def _fake_proposal(
            *, owner_id: str, task_id: str, step_id: str, tool: str, effect: str, args: dict
        ) -> ActionProposal:
            # W03 假工具提案：风险取提案 L3 与效果基线较高者（effective_risk），
            # 确定性触发审批路径且无需重新认证；真实风险分级随 W04/W07
            return ActionProposal(
                tool=tool,
                tool_version=FAKE_TOOL_VERSION,
                effect=ActionEffect(effect),
                risk=RiskLevel.L3,
                target="workspace:" + task_id,
                data_level=DataLevel.PERSONAL,
                params={"step_id": step_id, **args},
            )

        async def emit_step(event: dict) -> None:
            if (
                self._config.allow_simulated_tools
                and claim.run.graph_version == GRAPH_VERSION
                and "simulated" not in event
            ):
                # A03：测试模式下模拟结果清晰标识，不得与真实交付混淆
                event = {**event, "simulated": True}
            ref = "langgraph:" + claim.run.id
            checkpoint_id = ""
            if self._checkpointer is not None:
                snap = await self._checkpointer.aget_tuple(_thread_config(claim.run.id))
                if snap is not None:
                    checkpoint_id = str(snap.checkpoint.get("id", ""))
            await execution.save_progress(
                claim,
                checkpoint_ref=ref + (":" + checkpoint_id if checkpoint_id else ""),
                remaining_steps=event.get("remaining_steps"),
                step_event=event,
            )

        async def check_control() -> str:
            if self._lease_lost:
                raise LeaseLostError(claim.run.id, details={"epoch": claim.run.epoch})
            repo = SqlTaskRepository(db)
            task = await repo.lock_by_id(claim.task.id)
            db.rollback()  # 只读检查：立即释放锁与快照
            if task is None:
                return CONTROL_CANCEL
            if task.status is TaskStatus.PAUSING:
                return CONTROL_PAUSE
            if task.status is TaskStatus.CANCELLING:
                unknown = await execution.has_unknown_write(claim.task.id)
                db.rollback()
                return CONTROL_CANCEL_UNKNOWN if unknown else CONTROL_CANCEL
            if task.status in (
                TaskStatus.CANCELLED,
                TaskStatus.FAILED,
                TaskStatus.SUCCEEDED,
            ):
                return CONTROL_CANCEL  # 任务已被外部终结：停止执行
            return CONTROL_OK

        async def slot_acquire(name: str) -> bool:
            ok = await slots.try_acquire(
                name,
                run_id=claim.run.id,
                task_id=claim.task.id,
                worker_id=claim.worker_id,
                lease_seconds=claim.lease_seconds,
            )
            heavy_held["value"] = ok
            return ok

        async def slot_release(name: str) -> bool:
            heavy_held["value"] = False
            return await slots.release(name, claim.run.id)

        async def request_approval(
            *, task_id: str, owner_id: str, step_id: str, tool: str, effect: str, args: dict
        ) -> dict:
            proposal = _fake_proposal(
                owner_id=owner_id,
                task_id=task_id,
                step_id=step_id,
                tool=tool,
                effect=effect,
                args=args,
            )
            record = await approvals.request_approval(
                owner_id=owner_id,
                task_id=task_id,
                proposal=proposal,
                logical_step=step_id,
                allowed_tools=frozenset(TOOLS),
                intent_version="w03-1",
            )
            return {"approval_id": record.id, "state": record.status.value}

        async def get_approval(approval_id: str) -> dict | None:
            repo = SqlApprovalRepository(db)
            record = await repo.get(approval_id)
            db.rollback()
            if record is None:
                return None
            return {"id": record.id, "state": record.status.value, "task_id": record.task_id}

        async def execute_approved(approval_id: str, context: dict) -> dict:
            proposal = _fake_proposal(
                owner_id=str(context.get("owner_id", "")),
                task_id=str(context.get("task_id", "")),
                step_id=str(context.get("step_id", "")),
                tool=str(context.get("tool", "")),
                effect=str(context.get("effect", "")),
                args=dict(context.get("args") or {}),
            )
            result = await approvals.execute_approved(
                owner_id=str(context.get("owner_id", "")),
                task_id=str(context.get("task_id", "")),
                approval_id=approval_id,
                proposal=proposal,
                logical_step=str(context.get("step_id", "")),
                intent_version="w03-1",
            )
            operation = result.operation
            # W03 假工具回执：模拟外发走完整账本（PREPARED→DISPATCHED→CONFIRMED）。
            # 诚实标记：simulated=True；真实工具回执查询随 W07 落地。
            await approvals.mark_dispatched(
                owner_id=str(context.get("owner_id", "")),
                task_id=str(context.get("task_id", "")),
                op_key=operation.op_key,
            )
            receipt = {
                "status": "sent",
                "external_id": "w03-fake-" + operation.op_key[:12],
                "simulated": True,
            }
            await approvals.confirm(
                owner_id=str(context.get("owner_id", "")),
                task_id=str(context.get("task_id", "")),
                op_key=operation.op_key,
                receipt=receipt,
            )
            return {
                "tool": operation.tool,
                "operation_id": operation.id,
                "operation_state": "CONFIRMED",
                "created": result.created,
                "simulated": True,
            }

        runtime = GraphRuntime(
            emit_step=emit_step,
            check_control=check_control,
            now=self._clock.now,
            slot_acquire=slot_acquire,
            slot_release=slot_release,
            request_approval=request_approval,
            get_approval=get_approval,
            execute_approved=execute_approved,
        )

        if claim.run.graph_version in (
            CHAT_GRAPH_VERSION,
            W19_CHAT_GRAPH_VERSION,
            W20_CHAT_GRAPH_VERSION,
        ):
            chat_gateway, chat_allowed = await self._assemble_chat_gateway(
                db, str(claim.task.owner_id)
            )
            runtime.chat_gateway = chat_gateway
            runtime.chat_allowed_targets = chat_allowed
            if claim.run.graph_version == W20_CHAT_GRAPH_VERSION:
                # W20：同意门禁联网搜索——task.created 明确记录 public_search 才注入搜索源
                first = await SqlTaskEventRepository(db).list_after(claim.task.id, 0, limit=1)
                db.rollback()  # 不跨网络调用保留读事务
                consented = (
                    bool(first)
                    and first[0].type == "task.created"
                    and first[0].payload.get("public_search") is True
                )
                if consented and (self._agent_search_url or self._agent_search_token_file):
                    from atlas.adapters.research.agent_search import AgentSearchSource
                    from atlas.adapters.research.http_fetch import HttpFetchAdapter
                    from atlas.adapters.research.resolver import SystemResolver

                    runtime.chat_search_source = AgentSearchSource(
                        self._agent_search_url, self._agent_search_token_file
                    )
                    runtime.chat_search_fetch = HttpFetchAdapter(resolver=SystemResolver())

        if self._checkpointer is None:
            self._checkpointer = await make_checkpointer(self._database_url)
        if claim.run.graph_version == RESEARCH_GRAPH_VERSION:
            # W18：调研子图（服务注入式构建器，签名与主图不同）
            service = await self._assemble_research_service(db, claim)
            query_rewriter = None
            if self._config.research_query_rewrite:
                # W20 增补：LLM 查询改写——复用对话网关（同策略与出站约束），
                # 网关缺失时静默保持原始查询行为
                rewrite_gateway, rewrite_allowed = await self._assemble_chat_gateway(
                    db, str(claim.task.owner_id)
                )
                if rewrite_gateway is not None:
                    rewrite_privacy = str(claim.task.privacy)
                    rewrite_task_id = claim.task.id
                    rewrite_run_id = claim.run.id
                    rewrite_owner_id = str(claim.task.owner_id)

                    async def research_rewriter(text: str) -> list[str]:
                        return await rewrite_search_queries(
                            rewrite_gateway,
                            text,
                            allowed_targets=rewrite_allowed,
                            run_id=rewrite_run_id,
                            owner_id=rewrite_owner_id,
                            task_id=rewrite_task_id,
                            privacy=rewrite_privacy,
                        )

                    query_rewriter = research_rewriter
            graph = build_research_graph(
                service,
                query_rewriter=query_rewriter,
                checkpointer=self._checkpointer,
                graph_version=claim.run.graph_version,
            )
        elif claim.run.graph_version == LEARN_GRAPH_VERSION:
            # W20 B02：学习子图（服务注入式构建器，签名同调研图；不经 registry——
            # registry 构建器签名是主图 runtime 契约）
            service = await self._assemble_learning_service(db)
            graph = build_learn_graph(
                service,
                checkpointer=self._checkpointer,
                graph_version=claim.run.graph_version,
            )
        else:
            builder_fn = registry.get_builder(claim.run.graph_version)
            if builder_fn is None:
                # 旧图兼容：未注册版本不做未受测迁移，诚实失败
                await execution.complete(
                    claim, outcome=TaskStatus.FAILED, error_code="GRAPH_VERSION_UNSUPPORTED"
                )
                return "failed:GRAPH_VERSION_UNSUPPORTED"
            graph = builder_fn(
                runtime,
                checkpointer=self._checkpointer,
                graph_version=claim.run.graph_version,
                limits=self._limits,
            )
        if claim.run.graph_version in (W19_CHAT_GRAPH_VERSION, W20_CHAT_GRAPH_VERSION):
            # W19：会话线程——thread_id = 对话根 id（parent_id 指向根，否则本任务即根）；
            # 同一对话的后续轮次共享检查点线程，历史自然持久
            config = _thread_config(claim.task.parent_id or claim.task.id)
        else:
            config = _thread_config(claim.run.id)
        config["recursion_limit"] = 4 * self._limits.max_tool_steps + 40

        heartbeat_task = asyncio.create_task(self._heartbeat_loop(claim, heavy_held))
        try:
            state_snapshot = await graph.aget_state(config)
            if (
                claim.run.graph_version in (W19_CHAT_GRAPH_VERSION, W20_CHAT_GRAPH_VERSION)
                and claim.run.epoch == 1
            ):
                # W19 新一轮：历史 = 检查点历史 + 本轮用户消息
                values = state_snapshot.values or {}
                history = [dict(item) for item in (values.get("history") or [])]
                history.append({"role": "user", "content": claim.task.goal})
                initial = {
                    "task_id": claim.task.id,
                    "run_id": claim.run.id,
                    "graph_version": claim.run.graph_version,
                    "owner_id": claim.task.owner_id,
                    "kind": claim.task.kind,
                    "goal": claim.task.goal,
                    "privacy": claim.task.privacy,
                    "history": history,
                    "turn": int(values.get("turn") or 0),
                    "errors": [],
                    "deadline": time.time() + self._limits.max_active_seconds,
                }
                final = await graph.ainvoke(initial, config)
            elif not state_snapshot.values:
                if claim.run.graph_version == RESEARCH_GRAPH_VERSION:
                    initial = {
                        "query": claim.task.goal,
                        "limit": 8,
                        "errors": [],
                    }
                elif claim.run.graph_version == LEARN_GRAPH_VERSION:
                    # W20 B02：学习图初始状态——owner + lesson_id（material_refs 解析）
                    initial = {
                        "owner_id": claim.task.owner_id,
                        "lesson_id": _lesson_id_from_refs(claim.task.material_refs),
                        "errors": [],
                    }
                elif claim.run.graph_version == CHAT_GRAPH_VERSION:
                    initial = {
                        "task_id": claim.task.id,
                        "run_id": claim.run.id,
                        "graph_version": claim.run.graph_version,
                        "owner_id": claim.task.owner_id,
                        "kind": claim.task.kind,
                        "goal": claim.task.goal,
                        "privacy": claim.task.privacy,
                        "errors": [],
                        "deadline": time.time() + self._limits.max_active_seconds,
                    }
                else:
                    initial = {
                        "task_id": claim.task.id,
                        "run_id": claim.run.id,
                        "graph_version": claim.run.graph_version,
                        "owner_id": claim.task.owner_id,
                        "project_id": claim.task.project_id,
                        "kind": claim.task.kind,
                        "goal": claim.task.goal,
                        "policy_version": POLICY_VERSION,
                        "plan": derive_plan(claim.task.goal, claim.task.kind),
                        "cursor": 0,
                        "context_refs": [],
                        "tool_result_refs": [],
                        "errors": [],
                        "deadline": time.time() + self._limits.max_active_seconds,
                    }
                final = await graph.ainvoke(initial, config)
            else:
                # 恢复：刷新活跃时间预算（等待人工不占活跃时间，§3.2 第 5 条）。
                # 有活动中断 → 服务端生成恢复消息（客户端不得传入任意图状态）；
                # 无中断但有挂起节点 → 崩溃恢复，重跑挂起节点（检查点+账本保证不重做）。
                pending_tasks = list(state_snapshot.tasks or ())
                has_interrupt = any(getattr(t, "interrupts", ()) for t in pending_tasks)
                if has_interrupt:
                    reasons = _interrupt_reasons(pending_tasks)
                    consumed_reply = False
                    if reasons & {"approval", "approval_pending"}:
                        resume_value = await self._build_resume_value(db, claim)
                    else:
                        # A02：等待输入类中断——消费任务暂存的回复内容（一次性）；
                        # 无暂存时保持服务端生成口径，客户端不得传入任意图状态
                        pending = (claim.task.pending_input or "").strip()
                        if pending:
                            resume_value = {
                                "answer": pending,
                                "generated_by": "worker",
                                "reason": "user_reply",
                            }
                            consumed_reply = True
                        else:
                            resume_value = {"generated_by": "worker", "reason": "resume"}
                    final = await graph.ainvoke(
                        Command(
                            resume=resume_value,
                            update={"deadline": time.time() + self._limits.max_active_seconds},
                        ),
                        config,
                    )
                    if consumed_reply:
                        # A02：恢复调用成功即视为消费完成，清空暂存（崩溃时保留待重试）
                        await self._clear_pending_input(db, claim)
                else:
                    final = await graph.ainvoke(None, config)
            # LangGraph 1.x 中断语义：ainvoke 返回结果携带 __interrupt__（不抛异常）
            if isinstance(final, dict) and "__interrupt__" in final:
                if heavy_held["value"]:
                    await slots.release("heavy", claim.run.id)
                reasons = _result_interrupt_reasons(final)
                if reasons & {"approval", "approval_pending"}:
                    # 审批中断：任务已 WAITING_APPROVAL（request_approval 完成转换）
                    await execution.release_for_waiting(claim)
                    return "waiting"
                if "defer" in reasons:
                    # 槽位延迟中断：检查点保留位置；任务延迟排队（禁止忙等，§3.2 第 2 条）
                    await execution.defer_to_retry_wait(
                        claim,
                        delay_seconds=SLOT_RETRY_DELAY_SECONDS,
                        reason="no_slot",
                    )
                    return "deferred"
                if "input" in reasons:
                    # W20 B02：等待用户输入中断 → 任务进入 WAITING_INPUT 并释放租约
                    # （等待期间不持有租约，§3.1）；回复经 reply 命令暂存，恢复时消费一次。
                    chapter_id = ""
                    for intr in final.get("__interrupt__") or ():
                        value = getattr(intr, "value", None)
                        if isinstance(value, dict) and value.get("reason") == "input":
                            chapter_id = str(value.get("chapter_id") or "")
                            break
                    await emit_step({"step_id": "learn-answer-requested", "chapter_id": chapter_id})
                    await task_service.apply_internal(
                        owner_id=claim.task.owner_id,
                        task_id=claim.task.id,
                        trigger="waiting_input",
                        extra={"chapter_id": chapter_id},
                    )
                    db.commit()  # apply_internal 不提交，由调用方提交（ADR-0005）
                    await execution.release_for_waiting(claim)
                    return "waiting"
                # 暂停中断：检查点保留位置；完成暂停收尾（PAUSING → PAUSED，释放租约）
                checkpoint_ref = "langgraph:" + claim.run.id
                snap = await self._checkpointer.aget_tuple(config)
                if snap is not None:
                    checkpoint_ref += ":" + str(snap.checkpoint.get("id", ""))
                await execution.save_pause(claim, checkpoint_ref=checkpoint_ref)
                return "paused"
        except LeaseLostError:
            return "lease_lost"
        except Exception:
            # 执行崩溃：不改任务状态；租约到期后由回收器按分支处置（§3.2 第 7 条）
            logger.error("Worker 执行崩溃 run=%s\n%s", claim.run.id, traceback.format_exc())
            return "crash"
        finally:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await heartbeat_task

        if claim.run.graph_version == RESEARCH_GRAPH_VERSION:
            # W18：调研子图终态口径（ok / no_results / all_sources_failed /
            # validation_failed / error）→ 任务终态；成功时报告摘要经 step 事件回写
            research_outcome = str(final.get("outcome") or "")
            if research_outcome == "ok":
                await emit_step(
                    {
                        "step_id": "research-report",
                        "answer": _research_summary(final),
                        "simulated": bool(final.get("simulated")),
                    }
                )
                await execution.complete(claim, outcome=TaskStatus.SUCCEEDED)
                return "succeeded"
            errors = final.get("errors") or []
            code = str(errors[-1].get("code", "RESEARCH_FAILED")) if errors else "RESEARCH_FAILED"
            await execution.complete(claim, outcome=TaskStatus.FAILED, error_code=code)
            return "failed:" + code

        if claim.run.graph_version == LEARN_GRAPH_VERSION:
            # W20 B02：学习子图终态口径——error → FAILED（诚实失败码）；
            # graded/completed → learn-report step 事件回写反馈后 SUCCEEDED。
            # 必须先于通用 outcome 映射，否则 graded/completed 会落到
            # GRAPH_UNKNOWN_OUTCOME。
            learn_outcome = str(final.get("outcome") or "")
            if learn_outcome == "error":
                errors = final.get("errors") or []
                code = str(errors[-1].get("code") or "") if errors else ""
                code = code or "LEARN_FAILED"
                await execution.complete(claim, outcome=TaskStatus.FAILED, error_code=code)
                return "failed:" + code
            if learn_outcome in ("graded", "completed"):
                # 图成功但暂存未清的重启场景兜底清理（幂等；防止旧回复被再次消费）
                await self._clear_pending_input(db, claim)
                await emit_step(
                    {
                        "step_id": "learn-report",
                        "outcome": learn_outcome,
                        "correct": final.get("correct"),
                        "feedback": str(final.get("feedback") or ""),
                        "chapter_id": str(final.get("chapter_id") or ""),
                    }
                )
                await execution.complete(claim, outcome=TaskStatus.SUCCEEDED)
                return "succeeded"

        outcome = str(final.get("outcome") or "")
        if outcome == "succeeded":
            await execution.complete(claim, outcome=TaskStatus.SUCCEEDED)
            if heavy_held["value"]:
                await slots.release("heavy", claim.run.id)
            return "succeeded"
        if outcome in ("failed", "invalid_plan"):
            errors = final.get("errors") or []
            code = str(errors[-1].get("code", "GRAPH_FAILED")) if errors else "GRAPH_FAILED"
            await execution.complete(claim, outcome=TaskStatus.FAILED, error_code=code)
            if heavy_held["value"]:
                await slots.release("heavy", claim.run.id)
            return "failed:" + code
        if outcome == "paused":
            checkpoint_ref = "langgraph:" + claim.run.id
            snap2 = await self._checkpointer.aget_tuple(config)
            if snap2 is not None:
                checkpoint_ref += ":" + str(snap2.checkpoint.get("id", ""))
            await execution.save_pause(claim, checkpoint_ref=checkpoint_ref)
            if heavy_held["value"]:
                await slots.release("heavy", claim.run.id)
            return "paused"
        if outcome == "cancelled":
            await execution.finish_cancel(claim, unknown_effect=False)
            if heavy_held["value"]:
                await slots.release("heavy", claim.run.id)
            return "cancelled"
        if outcome == "cancel_unknown":
            await execution.finish_cancel(claim, unknown_effect=True)
            if heavy_held["value"]:
                await slots.release("heavy", claim.run.id)
            return "cancel_unknown"
        if outcome == "needs_review":
            errors = final.get("errors") or []
            reason = str(errors[-1].get("code", "UNKNOWN_EFFECT")) if errors else "UNKNOWN_EFFECT"
            await execution.mark_needs_review(claim, reason=reason)
            if heavy_held["value"]:
                await slots.release("heavy", claim.run.id)
            return "needs_review"
        if outcome == "deferred":
            await execution.defer_to_retry_wait(
                claim,
                delay_seconds=SLOT_RETRY_DELAY_SECONDS,
                reason=str(final.get("deferred") or "deferred"),
            )
            return "deferred"
        if outcome == "rejected":
            # 任务已被审批拒绝路径终结（W05 decide → CANCELLED）：仅失活运行行
            await execution.abandon_run(claim)
            return "rejected"
        await execution.complete(
            claim, outcome=TaskStatus.FAILED, error_code="GRAPH_UNKNOWN_OUTCOME"
        )
        return "failed:GRAPH_UNKNOWN_OUTCOME"

    async def _clear_pending_input(self, db: Session, claim: LeaseClaim) -> None:
        """A02：回复内容消费完成后清空任务暂存（内部整理，不递增版本）。"""
        repo = SqlTaskRepository(db)
        task = await repo.lock_by_id(claim.task.id)
        if task is not None and task.pending_input:
            task.pending_input = None
            await repo.update(task)
        db.commit()

    async def _build_resume_value(self, db: Session, claim: LeaseClaim) -> dict:
        """服务端生成恢复消息：依据操作账本/审批记录，而非客户端输入。"""
        repo = SqlApprovalRepository(db)
        records = await repo.list_for_task(claim.task.id)
        db.rollback()
        active = [r for r in records if r.status.value not in ("REJECTED", "EXPIRED")]
        if not active:
            return {"approval_id": "", "generated_by": "worker"}
        latest = max(active, key=lambda r: r.created_at)
        return {"approval_id": latest.id, "generated_by": "worker"}

    async def _heartbeat_loop(self, claim: LeaseClaim, heavy_held: dict) -> None:
        """心跳循环：独立会话续租（运行租约 + 重任务槽位租约）。"""
        while not self._stop.is_set():
            try:
                await asyncio.sleep(self._config.heartbeat_seconds)
            except asyncio.CancelledError:
                return
            hb_db = self._session()
            try:
                hb_execution = self._execution(hb_db)
                ok = await hb_execution.heartbeat(claim)
                if ok and heavy_held.get("value"):
                    hb_slots = HeavySlotService(
                        slots=SqlHeavySlotRepository(hb_db), clock=self._clock, db=hb_db
                    )
                    await hb_slots.heartbeat(
                        "heavy", claim.run.id, claim.worker_id, lease_seconds=claim.lease_seconds
                    )
                if not ok:
                    self._lease_lost = True
                    return
            finally:
                hb_db.close()


def _lesson_id_from_refs(refs: list[str] | None) -> str:
    """W20 B02：从 material_refs 解析 lesson_id（约定 "lesson:{id}" 或裸 id，
    取首个有效项；无有效项返回空串，由图内诚实失败）。"""
    for ref in refs or []:
        ref = (ref or "").strip()
        if ref.startswith("lesson:"):
            ref = ref[len("lesson:") :].strip()
        if ref:
            return ref
    return ""


def _interrupt_reasons(pending_tasks: list) -> set[str]:
    """从快照挂起任务中提取中断 reason 集合（暂停/审批分派依据）。"""
    reasons: set[str] = set()
    for task in pending_tasks:
        for intr in getattr(task, "interrupts", ()) or ():
            value = getattr(intr, "value", None)
            if isinstance(value, dict):
                reasons.add(str(value.get("reason", "")))
    return reasons


def _result_interrupt_reasons(final: dict) -> set[str]:
    """从 ainvoke 结果的 __interrupt__ 列表中提取中断 reason 集合。"""
    reasons: set[str] = set()
    for intr in final.get("__interrupt__") or ():
        value = getattr(intr, "value", None)
        if isinstance(value, dict):
            reasons.add(str(value.get("reason", "")))
    return reasons


def _research_summary(final: dict) -> str:
    """W18：调研报告 → 任务详情可读摘要（step 事件 answer 字段呈现）。"""
    report = final.get("report") or {}
    evidences = final.get("evidences") or []
    url_by_id = {
        str(item.get("evidence_id")): str(item.get("url", ""))
        for item in evidences
        if isinstance(item, dict)
    }
    lines = ["调研报告：" + str(report.get("query", ""))]
    facts = report.get("facts") or []
    if facts:
        lines.append("【事实】")
        for fact in facts:
            if not isinstance(fact, dict):
                continue
            urls = [url_by_id.get(str(eid), "") for eid in fact.get("evidence_ids", [])]
            urls = [u for u in urls if u]
            suffix = ("（依据：" + "、".join(urls) + "）") if urls else ""
            lines.append("- " + str(fact.get("value", "")) + suffix)
    conflicts = report.get("conflicts") or []
    if conflicts:
        lines.append("【冲突（并列呈现，不自动裁决）】")
        for conflict in conflicts:
            if not isinstance(conflict, dict):
                continue
            values = "／".join(
                str(v.get("value", "")) for v in conflict.get("values", []) if isinstance(v, dict)
            )
            lines.append("- " + str(conflict.get("claim_id", "")) + "：" + values)
    gaps = report.get("gaps") or []
    if gaps:
        lines.append("【缺口】")
        lines.extend("- " + str(gap) for gap in gaps)
    if bool(final.get("simulated")):
        lines.append("（诚实标记：搜索为录制夹具；抓取为真实 HTTP 管线）")
    return "\n".join(lines)


def _thread_config(run_id: str) -> RunnableConfig:
    return {"configurable": {"thread_id": run_id}}


def build_worker(
    config: WorkerConfig | None = None, settings: Settings | None = None
) -> AtlasWorker:
    settings = settings or Settings()
    engine = make_engine(settings.database_url)
    factory = make_session_factory(engine)
    worker = AtlasWorker(
        factory=factory,
        database_url=settings.database_url,
        config=config,
        providers_config=settings.model_providers_config,
        routing_log_path=settings.model_routing_log_path,
        research_recordings_path=settings.research_recordings_path,
        agent_search_url=settings.agent_search_url,
        agent_search_token_file=settings.agent_search_token_file,
    )
    return worker


def main() -> None:
    parser = argparse.ArgumentParser(description="Atlas 真实 Worker（W03）")
    parser.add_argument("--worker-id", default="", help="Worker 标识（默认主机名-PID）")
    parser.add_argument("--max-runs", type=int, default=None, help="处理 N 个任务后退出")
    parser.add_argument("--idle-exit", type=float, default=None, help="空闲 N 秒后退出")
    parser.add_argument("--lease-seconds", type=int, default=LEASE_SECONDS)
    parser.add_argument("--heartbeat-seconds", type=int, default=HEARTBEAT_SECONDS)
    parser.add_argument(
        "--allow-simulated",
        action="store_true",
        default=os.environ.get("ATLAS_ALLOW_SIMULATED_TOOLS", "") == "1",
        help="测试模式：允许 fake.* 模拟工具（默认禁用，A03）",
    )
    parser.add_argument(
        "--research-query-rewrite",
        action="store_true",
        default=os.environ.get("ATLAS_RESEARCH_QUERY_REWRITE", "") == "1",
        help="调研查询 LLM 关键词化改写（复用对话网关；默认禁用）",
    )
    args = parser.parse_args()
    config = WorkerConfig(
        worker_id=args.worker_id,
        lease_seconds=args.lease_seconds,
        heartbeat_seconds=args.heartbeat_seconds,
        max_runs=args.max_runs,
        idle_exit_seconds=args.idle_exit,
        allow_simulated_tools=bool(args.allow_simulated),
        research_query_rewrite=bool(args.research_query_rewrite),
    )
    worker = build_worker(config)

    async def _run() -> None:
        with contextlib.suppress(KeyboardInterrupt):
            processed = await worker.run_forever()
            print("worker " + worker._config.worker_id + " processed=" + str(processed))

    asyncio.run(_run())


if __name__ == "__main__":
    main()
