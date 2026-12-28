"""审批与操作账本用例（M05 / W05）。

契约（Atlas-02 §M05）：同一意图最多执行一次；篡改（绑定值变化）与到期不得执行；
结果未知进入 NEEDS_REVIEW，对账后可恢复且无重复提交。
事务纪律：本服务负责 commit/rollback；仓储只 add/flush。任务状态转换委托
TaskService.apply_internal/emit_event（同一事务内不提交，由本服务统一提交）。
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from atlas.domain.policy import (
    APPROVAL_TTL,
    POLICY_VERSION,
    ActionProposal,
    ApprovalState,
    OperationState,
    PolicyContext,
    PolicyDecision,
    RiskLevel,
    approval_transition,
    compute_action_digest,
    compute_op_key,
    effective_risk,
    evaluate_policy,
    operation_transition,
    verify_action_digest,
)
from atlas.domain.task import TaskStatus
from atlas.ports.auth import AuditSink, Clock
from atlas.ports.operations import (
    ApprovalRecord,
    ApprovalRepository,
    OperationRecord,
    OperationRepository,
)
from atlas.ports.task import TaskRepository


class ApprovalError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: int = 400,
        retryable: bool = False,
        details: dict | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable
        self.details = details or {}


@dataclass(frozen=True)
class ExecutionResult:
    operation: OperationRecord
    created: bool  # True=本次插入 PREPARED；False=命中已有账本（未重复执行）


#: 下游回执查询：按幂等键查询可信回执；查无返回 None（W07 接真实工具后替换）。
ReceiptQuery = Callable[[str], Awaitable[dict | None]]


class ApprovalService:
    def __init__(
        self,
        *,
        tasks: TaskRepository,
        approvals: ApprovalRepository,
        operations: OperationRepository,
        task_service,
        audit: AuditSink,
        clock: Clock,
        db: Session,
        password_verifier: Callable[[str, str], Awaitable[bool]] | None = None,
    ):
        self._tasks = tasks
        self._approvals = approvals
        self._operations = operations
        self._task_service = task_service
        self._audit = audit
        self._clock = clock
        self._db = db
        self._verify_password = password_verifier

    # -- 审批请求 --

    async def request_approval(
        self,
        *,
        owner_id: str,
        task_id: str,
        proposal: ActionProposal,
        logical_step: str,
        allowed_tools: frozenset[str] = frozenset(),
        intent_version: str = "1",
        trace_id: str = "",
    ) -> ApprovalRecord:
        """策略评估 → NEEDS_APPROVAL 时创建审批，任务转入 WAITING_APPROVAL。

        幂等：同任务同操作键且摘要未变的重复请求返回原审批；
        绑定值变化时原批准失效（SUPERSEDED）并创建新审批。
        """
        now = self._clock.now()
        task = await self._tasks.get_for_owner(task_id, owner_id, lock=True)
        if task is None:
            raise ApprovalError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        # 摘要与操作键先行计算：幂等返回与绑定失效判断依赖二者
        expires_at = now + APPROVAL_TTL
        risk = effective_risk(proposal)
        digest = compute_action_digest(
            owner_id=owner_id,
            task_id=task_id,
            step_id=logical_step,
            tool=proposal.tool,
            tool_version=proposal.tool_version,
            params=proposal.params,
            target=proposal.target,
            content_checksum=proposal.content_checksum,
            policy_version=POLICY_VERSION,
            risk=risk,
            data_level=proposal.data_level,
            effect=proposal.effect,
            expires_at=expires_at,
        )
        op_key = compute_op_key(
            task_id=task_id,
            logical_step=logical_step,
            tool=proposal.tool,
            intent_version=intent_version,
        )
        existing = await self._approvals.get_active(task_id, op_key, lock=True)
        if (
            existing is not None
            and existing.status is ApprovalState.PENDING
            and task.status is TaskStatus.WAITING_APPROVAL
        ):
            # 幂等：以原审批有效期重算摘要，隔离两次请求之间的时间漂移；
            # 动作绑定未变则返回原审批，绑定变化则落入下方失效重建
            candidate = compute_action_digest(
                owner_id=owner_id,
                task_id=task_id,
                step_id=logical_step,
                tool=proposal.tool,
                tool_version=proposal.tool_version,
                params=proposal.params,
                target=proposal.target,
                content_checksum=proposal.content_checksum,
                policy_version=POLICY_VERSION,
                risk=risk,
                data_level=proposal.data_level,
                effect=proposal.effect,
                expires_at=existing.expires_at,
            )
            if candidate == existing.digest:
                return existing  # 幂等：动作绑定未变的重复请求返回原审批
        # 新建审批前提：任务 RUNNING；或任务正在为本操作键等待审批（绑定变更重建）
        if task.status is not TaskStatus.RUNNING and not (
            task.status is TaskStatus.WAITING_APPROVAL and existing is not None
        ):
            raise ApprovalError(
                "TASK_STATE_CONFLICT",
                "仅 RUNNING 状态的任务可发起审批请求",
                status=409,
                details={"status": task.status.value},
            )
        context = PolicyContext(
            owner_id=owner_id,
            task_id=task_id,
            step_id=logical_step,
            project_privacy=task.privacy,
            allowed_tools=allowed_tools,
            policy_version=POLICY_VERSION,
            now=now,
        )
        outcome = evaluate_policy(proposal, context)
        if outcome.decision is PolicyDecision.DENY:
            raise ApprovalError(
                "POLICY_DENIED",
                "策略拒绝该动作",
                status=403,
                details={"reasons": outcome.reasons, "risk": outcome.risk.value},
            )
        if outcome.decision is PolicyDecision.ALLOW:
            raise ApprovalError(
                "POLICY_ALLOW",
                "策略判定该动作无需审批",
                status=409,
                details={"reasons": outcome.reasons},
            )

        summary = {
            "step_id": logical_step,
            "tool": proposal.tool,
            "tool_version": proposal.tool_version,
            "effect": proposal.effect.value,
            "risk": risk.value,
            "data_level": proposal.data_level.value,
            "target": proposal.target,
            "params": proposal.params,
            "content_checksum": proposal.content_checksum,
            "policy_version": POLICY_VERSION,
            "reasons": outcome.reasons,
            "reauth_required": outcome.reauth_required,
            "intent_version": intent_version,
        }

        if existing is not None:
            # 绑定值变化或审批后动作变更：原批准失效，历史保留
            invalidated = approval_transition(existing.status, "invalidate")
            assert invalidated is not None  # PENDING/APPROVED 均允许 invalidate
            existing.status = invalidated
            existing.updated_at = now
            await self._approvals.update(existing)

        approval = ApprovalRecord(
            id=str(uuid.uuid4()),
            owner_id=owner_id,
            task_id=task_id,
            op_key=op_key,
            digest=digest,
            risk=risk,
            data_level=proposal.data_level,
            status=ApprovalState.PENDING,
            summary=summary,
            expires_at=expires_at,
            created_at=now,
            updated_at=now,
        )
        await self._approvals.add(approval)
        if task.status is TaskStatus.RUNNING:
            await self._task_service.apply_internal(
                owner_id=owner_id,
                task_id=task_id,
                trigger="waiting_approval",
                trace_id=trace_id,
                extra={"approval_id": approval.id, "op_key": op_key},
            )
        await self._task_service.emit_event(
            owner_id=owner_id,
            task_id=task_id,
            event_type="approval.requested",
            trace_id=trace_id,
            extra={
                "approval_id": approval.id,
                "op_key": op_key,
                "summary": summary,
                "expires_at": expires_at.isoformat(),
            },
        )
        await self._audit.record(
            actor_id=owner_id,
            action="approval.requested",
            target=approval.id,
            outcome="pending",
            trace_id=trace_id,
            now=now,
        )
        self._db.commit()
        return approval

    # -- 审批决定 --

    async def decide(
        self,
        *,
        owner_id: str,
        task_id: str,
        approval_id: str,
        decision: str,
        trace_id: str = "",
        reauth_password: str | None = None,
    ) -> ApprovalRecord:
        """批准/拒绝：行锁 + 状态检查保证并发下仅一次有效决定；L4 须重新认证。

        批准 → 任务回 QUEUED（internal: approved）；拒绝 → 任务 CANCELLED（终态）。
        """
        if decision not in ("approve", "reject"):
            raise ApprovalError("VALIDATION_ERROR", "decision 须为 approve 或 reject", status=422)
        now = self._clock.now()
        task = await self._tasks.get_for_owner(task_id, owner_id, lock=True)
        if task is None:
            raise ApprovalError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        approval = await self._approvals.get(approval_id, lock=True)
        if approval is None or approval.task_id != task_id or approval.owner_id != owner_id:
            raise ApprovalError("APPROVAL_NOT_FOUND", "审批不存在或不可见", status=404)
        if (
            approval.status in (ApprovalState.PENDING, ApprovalState.APPROVED)
            and now > approval.expires_at
        ):
            approval.status = ApprovalState.EXPIRED
            approval.updated_at = now
            await self._approvals.update(approval)
            self._db.commit()
            raise ApprovalError(
                "APPROVAL_EXPIRED",
                "审批已过期",
                status=410,
                details={
                    "approval_id": approval_id,
                    "expires_at": approval.expires_at.isoformat(),
                },
            )
        if approval.status is not ApprovalState.PENDING:
            raise ApprovalError(
                "APPROVAL_ALREADY_DECIDED",
                "审批已被决定",
                status=409,
                details={"approval_status": approval.status.value},
            )
        if decision == "approve" and approval.risk is RiskLevel.L4:
            if self._verify_password is None:
                raise ApprovalError(
                    "REAUTH_REQUIRED",
                    "L4 审批需要重新认证（校验器未配置）",
                    status=403,
                )
            if not reauth_password:
                raise ApprovalError(
                    "REAUTH_REQUIRED",
                    "L4 审批需要重新认证：请提供 reauth_password",
                    status=403,
                )
            ok = await self._verify_password(owner_id, reauth_password)
            if not ok:
                raise ApprovalError("REAUTH_FAILED", "重新认证失败", status=401)

        transition = approval_transition(approval.status, decision)
        assert transition is not None  # PENDING 允许 approve/reject
        approval.status = transition
        approval.decided_at = now
        approval.decided_by = owner_id
        approval.updated_at = now
        await self._approvals.update(approval)
        # 任务状态机触发名为过去式（approved/rejected），与决定动作区分
        task_trigger = "approved" if decision == "approve" else "rejected"
        await self._task_service.apply_internal(
            owner_id=owner_id,
            task_id=task_id,
            trigger=task_trigger,
            trace_id=trace_id,
            extra={"approval_id": approval.id},
        )
        await self._audit.record(
            actor_id=owner_id,
            action=f"approval.{decision}",
            target=approval.id,
            outcome=approval.status.value,
            trace_id=trace_id,
            now=now,
        )
        self._db.commit()
        return approval

    # -- 受批执行（操作账本核心） --

    async def execute_approved(
        self,
        *,
        owner_id: str,
        task_id: str,
        approval_id: str,
        proposal: ActionProposal,
        logical_step: str,
        intent_version: str = "1",
        trace_id: str = "",
    ) -> ExecutionResult:
        """消耗批准并在同一事务唯一插入 PREPARED（Atlas-02 §M05）。

        执行前重算动作摘要校验绑定（篡改检查）；到期不得执行；
        同一操作键的重复执行按账本状态分派，绝不重复发送。
        账本优先：同一操作键已有操作记录时直接按账本状态分派（恢复/重试语义
        优先于任务状态）。租约校验由 W03 持久化执行落地；无账本记录时以任务
        RUNNING 状态为前置。
        """
        now = self._clock.now()
        task = await self._tasks.get_for_owner(task_id, owner_id, lock=True)
        if task is None:
            raise ApprovalError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        op_key = compute_op_key(
            task_id=task_id,
            logical_step=logical_step,
            tool=proposal.tool,
            intent_version=intent_version,
        )
        # 账本优先：恢复/重试场景下账本状态优先于任务状态
        # （如任务 NEEDS_REVIEW 且账本 UNKNOWN 时应提示先对账，而非状态冲突）
        existing = await self._operations.get_by_op_key(op_key, lock=True)
        if existing is not None:
            return await self._by_state(existing, owner_id=owner_id)
        if task.status is not TaskStatus.RUNNING:
            raise ApprovalError(
                "TASK_STATE_CONFLICT",
                "任务须为 RUNNING 状态才能执行受批操作",
                status=409,
                details={"status": task.status.value},
            )
        approval = await self._approvals.get(approval_id, lock=True)
        if approval is None or approval.task_id != task_id or approval.owner_id != owner_id:
            raise ApprovalError("APPROVAL_NOT_FOUND", "审批不存在或不可见", status=404)

        if approval.status is ApprovalState.CONSUMED:
            # 兜底：批准已消耗但账本查询为空（不变量破坏；正常路径已在上方分派）
            raise ApprovalError(
                "OPERATION_MISSING",
                "审批已消耗但账本缺失（不变量破坏）",
                status=500,
                details={"op_key": op_key},
            )

        if approval.status is not ApprovalState.APPROVED:
            raise ApprovalError(
                "APPROVAL_NOT_APPROVED",
                "审批未获批准，不能执行",
                status=409,
                details={"approval_status": approval.status.value},
            )

        if now > approval.expires_at:
            approval.status = ApprovalState.EXPIRED
            approval.updated_at = now
            await self._approvals.update(approval)
            self._db.commit()
            raise ApprovalError(
                "APPROVAL_EXPIRED",
                "审批已过期，不得执行",
                status=410,
                details={"approval_id": approval.id},
            )

        # 执行前绑定校验：用「传入动作」重算摘要（Atlas-02 §M05 篡改检查）
        policy_version = str(approval.summary.get("policy_version", POLICY_VERSION))
        recomputed = compute_action_digest(
            owner_id=owner_id,
            task_id=task_id,
            step_id=logical_step,
            tool=proposal.tool,
            tool_version=proposal.tool_version,
            params=proposal.params,
            target=proposal.target,
            content_checksum=proposal.content_checksum,
            policy_version=policy_version,
            risk=effective_risk(proposal),
            data_level=proposal.data_level,
            effect=proposal.effect,
            expires_at=approval.expires_at,
        )
        if not verify_action_digest(approval.digest, action_digest=recomputed):
            await self._audit.record(
                actor_id=owner_id,
                action="approval.execute_attempt",
                target=task_id,
                outcome="digest_mismatch",
                trace_id=trace_id,
                now=now,
            )
            self._db.commit()
            raise ApprovalError(
                "APPROVAL_DIGEST_MISMATCH",
                "动作与批准摘要不一致（绑定值已变化），禁止执行",
                status=409,
                details={"approval_id": approval_id},
            )

        # 同一事务：消耗批准 + 唯一插入 PREPARED
        consumed = approval_transition(approval.status, "consume")
        assert consumed is not None
        approval.status = consumed
        approval.updated_at = now
        await self._approvals.update(approval)

        operation = OperationRecord(
            id=str(uuid.uuid4()),
            owner_id=owner_id,
            task_id=task_id,
            op_key=op_key,
            approval_id=approval.id,
            tool=proposal.tool,
            tool_version=proposal.tool_version,
            logical_step=logical_step,
            intent_version=intent_version,
            request_digest=recomputed,
            state=OperationState.PREPARED,
            idempotency_key=op_key,
            created_at=now,
            updated_at=now,
        )
        try:
            with self._db.begin_nested():
                await self._operations.add(operation)
        except IntegrityError:
            # op_key 唯一约束裁决并发：败者回滚（不消耗批准），按已有账本分派
            self._db.rollback()
            existing = await self._operations.get_by_op_key(op_key, lock=True)
            if existing is None:
                raise
            return await self._by_state(existing, owner_id=owner_id)

        self._db.commit()
        return ExecutionResult(operation=operation, created=True)

    async def _by_state(self, operation: OperationRecord, *, owner_id: str) -> ExecutionResult:
        """按已有账本状态分派：CONFIRMED 直接返回（不重复执行）；其余冲突。"""
        if operation.owner_id != owner_id:
            raise ApprovalError("OPERATION_NOT_FOUND", "操作记录不存在或不可见", status=404)
        if operation.state is OperationState.CONFIRMED:
            return ExecutionResult(operation=operation, created=False)
        if operation.state in (OperationState.PREPARED, OperationState.DISPATCHED):
            raise ApprovalError(
                "OPERATION_IN_FLIGHT",
                "同一意图已有在途操作，禁止重复执行",
                status=409,
                details={"op_key": operation.op_key, "state": operation.state.value},
            )
        if operation.state is OperationState.UNKNOWN:
            raise ApprovalError(
                "OPERATION_NEEDS_REVIEW",
                "操作结果未知，须先对账（reconcile）",
                status=409,
                details={"op_key": operation.op_key},
            )
        # NOT_SENT：已知未发送——重执行须重新发起审批（新批准），不自动重发
        raise ApprovalError(
            "OPERATION_NOT_SENT",
            "操作已知未发送；重新执行须重新发起审批",
            status=409,
            details={"op_key": operation.op_key},
        )

    # -- 账本生命周期（Worker 侧） --

    async def mark_dispatched(
        self,
        *,
        owner_id: str,
        task_id: str,
        op_key: str,
        trace_id: str = "",
    ) -> OperationRecord:
        """发送前提交 DISPATCHED（Atlas-02 §M05：先落账本再发送）。"""
        operation = await self._locked_operation(owner_id=owner_id, task_id=task_id, op_key=op_key)
        transition = operation_transition(operation.state, "dispatch")
        if transition is None:
            raise ApprovalError(
                "OPERATION_STATE_CONFLICT",
                "当前账本状态不能标记已发送",
                status=409,
                details={"state": operation.state.value},
            )
        now = self._clock.now()
        operation.state = transition
        operation.dispatched_at = now
        operation.updated_at = now
        await self._operations.update(operation)
        self._db.commit()
        return operation

    async def confirm(
        self,
        *,
        owner_id: str,
        task_id: str,
        op_key: str,
        receipt: dict,
        trace_id: str = "",
    ) -> OperationRecord:
        """收到可信回执后写 CONFIRMED；回执仅保存摘要与受控证据引用。"""
        operation = await self._locked_operation(owner_id=owner_id, task_id=task_id, op_key=op_key)
        transition = operation_transition(operation.state, "confirm")
        if transition is None:
            raise ApprovalError(
                "OPERATION_STATE_CONFLICT",
                "当前账本状态不能确认",
                status=409,
                details={"state": operation.state.value},
            )
        now = self._clock.now()
        operation.state = transition
        operation.external_receipt = receipt
        operation.confirmed_at = now
        operation.updated_at = now
        await self._operations.update(operation)
        await self._audit.record(
            actor_id=owner_id,
            action="operation.confirm",
            target=op_key,
            outcome="confirmed",
            trace_id=trace_id,
            now=now,
        )
        self._db.commit()
        return operation

    async def mark_not_sent(
        self,
        *,
        owner_id: str,
        task_id: str,
        op_key: str,
        trace_id: str = "",
    ) -> OperationRecord:
        """已知未发送：标记 NOT_SENT（不自动重发；重执行须重新审批）。"""
        operation = await self._locked_operation(owner_id=owner_id, task_id=task_id, op_key=op_key)
        transition = operation_transition(operation.state, "not_sent")
        if transition is None:
            raise ApprovalError(
                "OPERATION_STATE_CONFLICT",
                "当前账本状态不能标记未发送",
                status=409,
                details={"state": operation.state.value},
            )
        now = self._clock.now()
        operation.state = transition
        operation.updated_at = now
        await self._operations.update(operation)
        self._db.commit()
        return operation

    async def mark_unknown(
        self,
        *,
        owner_id: str,
        task_id: str,
        op_key: str,
        trace_id: str = "",
    ) -> OperationRecord:
        """不确定结果：账本 UNKNOWN + 任务 NEEDS_REVIEW（internal: unknown_effect）。"""
        operation = await self._locked_operation(owner_id=owner_id, task_id=task_id, op_key=op_key)
        transition = operation_transition(operation.state, "unknown")
        if transition is None:
            raise ApprovalError(
                "OPERATION_STATE_CONFLICT",
                "当前账本状态不能标记未知",
                status=409,
                details={"state": operation.state.value},
            )
        now = self._clock.now()
        operation.state = transition
        operation.updated_at = now
        await self._operations.update(operation)
        from atlas.application.task import TaskError

        try:
            await self._task_service.apply_internal(
                owner_id=owner_id,
                task_id=task_id,
                trigger="unknown_effect",
                trace_id=trace_id,
                extra={"op_key": op_key},
            )
        except TaskError as exc:
            if exc.code != "TASK_STATE_CONFLICT":
                raise
            # 任务已处于 NEEDS_REVIEW 等状态：账本仍须落 UNKNOWN
        await self._audit.record(
            actor_id=owner_id,
            action="operation.unknown",
            target=op_key,
            outcome="needs_review",
            trace_id=trace_id,
            now=now,
        )
        self._db.commit()
        return operation

    async def reconcile(
        self,
        *,
        owner_id: str,
        task_id: str,
        op_key: str,
        query_receipt: ReceiptQuery,
        trace_id: str = "",
    ) -> OperationRecord:
        """对账：用同一幂等键查询下游回执（Atlas-02 §M05 优先查询回执）。

        查得可信回执 → CONFIRMED（恢复且无重复提交）；查无 → 保持 UNKNOWN，
        任务留在 NEEDS_REVIEW，由用户以核查命令（携带证据）处置。
        """
        operation = await self._locked_operation(owner_id=owner_id, task_id=task_id, op_key=op_key)
        if operation.state is not OperationState.UNKNOWN:
            raise ApprovalError(
                "OPERATION_NOT_UNKNOWN",
                "仅 UNKNOWN 状态的操作可对账",
                status=409,
                details={"state": operation.state.value},
            )
        receipt = await query_receipt(operation.idempotency_key)
        if receipt is None:
            raise ApprovalError(
                "OPERATION_STILL_UNKNOWN",
                "未能从下游确认回执，任务保持核查状态",
                status=409,
                retryable=True,
                details={"op_key": op_key},
            )
        now = self._clock.now()
        operation.state = OperationState.CONFIRMED
        operation.external_receipt = receipt
        operation.confirmed_at = now
        operation.updated_at = now
        await self._operations.update(operation)
        await self._audit.record(
            actor_id=owner_id,
            action="operation.reconcile",
            target=op_key,
            outcome="confirmed",
            trace_id=trace_id,
            now=now,
        )
        self._db.commit()
        return operation

    # -- 查询 --

    async def list_approvals(self, *, owner_id: str, task_id: str) -> list[ApprovalRecord]:
        task = await self._tasks.get_for_owner(task_id, owner_id)
        if task is None:
            raise ApprovalError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        records = await self._approvals.list_for_task(task_id)
        return [record for record in records if record.owner_id == owner_id]

    async def list_operations(self, *, owner_id: str, task_id: str) -> list[OperationRecord]:
        task = await self._tasks.get_for_owner(task_id, owner_id)
        if task is None:
            raise ApprovalError("TASK_NOT_FOUND", "任务不存在或不可见", status=404)
        records = await self._operations.list_for_task(task_id)
        return [record for record in records if record.owner_id == owner_id]

    async def _locked_operation(
        self, *, owner_id: str, task_id: str, op_key: str
    ) -> OperationRecord:
        operation = await self._operations.get_by_op_key(op_key, lock=True)
        if operation is None or operation.task_id != task_id or operation.owner_id != owner_id:
            raise ApprovalError("OPERATION_NOT_FOUND", "操作记录不存在或不可见", status=404)
        return operation


def approval_view(record: ApprovalRecord) -> dict:
    """API 视图：RFC 3339 UTC；不含内部键。"""

    return {
        "id": record.id,
        "task_id": record.task_id,
        "op_key": record.op_key,
        "digest": record.digest,
        "risk": record.risk.value,
        "data_level": record.data_level.value,
        "status": record.status.value,
        "summary": record.summary,
        "expires_at": record.expires_at.isoformat().replace("+00:00", "Z"),
        "created_at": record.created_at.isoformat().replace("+00:00", "Z"),
        "updated_at": record.updated_at.isoformat().replace("+00:00", "Z"),
        "decided_at": record.decided_at.isoformat().replace("+00:00", "Z")
        if record.decided_at
        else None,
        "decided_by": record.decided_by,
    }


def operation_view(record: OperationRecord) -> dict:
    return {
        "id": record.id,
        "task_id": record.task_id,
        "op_key": record.op_key,
        "approval_id": record.approval_id,
        "tool": record.tool,
        "tool_version": record.tool_version,
        "logical_step": record.logical_step,
        "intent_version": record.intent_version,
        "state": record.state.value,
        "idempotency_key": record.idempotency_key,
        "has_receipt": record.external_receipt is not None,
        "dispatched_at": record.dispatched_at.isoformat().replace("+00:00", "Z")
        if record.dispatched_at
        else None,
        "confirmed_at": record.confirmed_at.isoformat().replace("+00:00", "Z")
        if record.confirmed_at
        else None,
    }
