"""集成测试：AT05 策略与审批（双设备批准、篡改、到期、崩溃对账、并发执行）。

场景来源：Atlas-03 AT05 操作与通过条件；Atlas-02 §M05 操作账本。
诚实标记：外部发送端为 FakeSender 模拟（模拟执行）；真实工具网关与真实回执
查询随 W07 落地；执行租约校验随 W03 落地（当前以任务 RUNNING 状态为前置）。
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from atlas.adapters.clock import SystemClock
from atlas.adapters.hashing import Argon2PasswordHasher
from atlas.adapters.repositories import (
    SqlApprovalRepository,
    SqlAuditSink,
    SqlIdempotencyRepository,
    SqlOperationRepository,
    SqlProjectRepository,
    SqlRunRepository,
    SqlTaskEventRepository,
    SqlTaskRepository,
)
from atlas.application.approval import ApprovalError, ApprovalService
from atlas.application.task import TaskService
from atlas.domain.policy import (
    ActionEffect,
    ActionProposal,
    ApprovalState,
    DataLevel,
    OperationState,
    RiskLevel,
)
from atlas.domain.task import TaskCommand, TaskStatus
from atlas.ports.task import TaskRecord
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD

pytestmark = pytest.mark.integration

FAKE_TOOL = "fake.sender"
ALLOWED_TOOLS = frozenset({FAKE_TOOL})
STEP = "send-mail"


class FakeSender:
    """模拟外部发送端：记录发送次数，按幂等键返回可信回执并支持查询。"""

    def __init__(self) -> None:
        self.count = 0
        self.receipts: dict[str, dict] = {}

    async def send(self, idempotency_key: str, payload: dict) -> dict:
        self.count += 1
        receipt = {
            "idempotency_key": idempotency_key,
            "status": "sent",
            "external_id": "ext-" + str(self.count),
        }
        self.receipts[idempotency_key] = receipt
        return receipt

    async def query_receipt(self, idempotency_key: str) -> dict | None:
        return self.receipts.get(idempotency_key)


@dataclass
class Bundle:
    db: Session
    tasks: SqlTaskRepository
    task_service: TaskService
    approvals: ApprovalService
    sender: FakeSender
    owner_id: str


def make_bundle(engine: Engine, owner_id: str, sender: FakeSender | None = None) -> Bundle:
    """每线程/每恢复场景独立会话与独立服务实例（模拟独立设备或进程重启）。"""
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    hasher = Argon2PasswordHasher()

    async def verify_password(user_id: str, password: str) -> bool:
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT password_hash FROM app.users WHERE id = :id"),
                {"id": str(user_id)},
            ).scalar()
        return row is not None and hasher.verify(password, str(row))

    task_service = TaskService(
        tasks=SqlTaskRepository(db),
        events=SqlTaskEventRepository(db),
        idempotency=SqlIdempotencyRepository(db),
        projects=SqlProjectRepository(db),
        runs=SqlRunRepository(db),
        clock=SystemClock(),
        db=db,
    )
    approvals = ApprovalService(
        tasks=SqlTaskRepository(db),
        approvals=SqlApprovalRepository(db),
        operations=SqlOperationRepository(db),
        task_service=task_service,
        audit=SqlAuditSink(db),
        clock=SystemClock(),
        db=db,
        password_verifier=verify_password,
    )
    return Bundle(
        db=db,
        tasks=SqlTaskRepository(db),
        task_service=task_service,
        approvals=approvals,
        sender=sender if sender is not None else FakeSender(),
        owner_id=owner_id,
    )


def admin_owner_id(engine: Engine) -> str:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT id FROM app.users WHERE login = :login"),
            {"login": ADMIN_LOGIN},
        ).scalar()
    return str(row)


async def create_running_task(bundle: Bundle, goal: str = "W05 审批集成测试") -> TaskRecord:
    now = datetime.now(UTC)
    projects = SqlProjectRepository(bundle.db)
    project = await projects.ensure_default(bundle.owner_id)
    task = TaskRecord(
        id=str(uuid.uuid4()),
        owner_id=bundle.owner_id,
        project_id=project.id,
        kind="research",
        goal=goal,
        status=TaskStatus.QUEUED,
        version=1,
        privacy="private",
        priority=0,
        available_at=now,
        parent_id=None,
        created_at=now,
        updated_at=now,
    )
    await bundle.tasks.add(task)
    bundle.db.commit()
    await bundle.task_service.mock_acquire(owner_id=bundle.owner_id, task_id=task.id)
    return task


def make_proposal(
    *,
    target: str = "mailto:friend@example.com",
    params: dict | None = None,
    effect: ActionEffect = ActionEffect.EXTERNAL_SEND,
    risk: RiskLevel = RiskLevel.L4,
    data_level: DataLevel = DataLevel.PERSONAL,
) -> ActionProposal:
    return ActionProposal(
        tool=FAKE_TOOL,
        tool_version="1.0.0",
        effect=effect,
        risk=risk,
        target=target,
        data_level=data_level,
        params=params if params is not None else {"body": "draft-1"},
        content_checksum="b" * 64,
    )


async def get_task_status(bundle: Bundle, task_id: str) -> TaskStatus:
    task = await bundle.tasks.get_for_owner(task_id, bundle.owner_id)
    assert task is not None
    return task.status


async def request_approval(bundle: Bundle, task_id: str, proposal: ActionProposal | None = None):
    return await bundle.approvals.request_approval(
        owner_id=bundle.owner_id,
        task_id=task_id,
        proposal=proposal if proposal is not None else make_proposal(),
        logical_step=STEP,
        allowed_tools=ALLOWED_TOOLS,
    )


async def request_and_approve(bundle: Bundle, task_id: str, proposal: ActionProposal | None = None):
    """发起审批 → L4 重新认证批准 → 任务回 RUNNING，返回审批记录。"""
    approval = await request_approval(bundle, task_id, proposal)
    await bundle.approvals.decide(
        owner_id=bundle.owner_id,
        task_id=task_id,
        approval_id=approval.id,
        decision="approve",
        reauth_password=ADMIN_PASSWORD,
    )
    await bundle.task_service.mock_acquire(owner_id=bundle.owner_id, task_id=task_id)
    return approval


def test_at05_full_flow_request_approve_execute_confirm(engine: Engine, seeded_admin: dict) -> None:
    """完整链路：请求 → 批准（重新认证）→ 受批执行 → 派发 → 发送 → 回执确认。"""

    async def scenario():
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_running_task(bundle)
            approval = await request_approval(bundle, task.id)
            assert approval.status is ApprovalState.PENDING
            assert approval.risk is RiskLevel.L4
            assert approval.summary["reauth_required"] is True
            assert await get_task_status(bundle, task.id) is TaskStatus.WAITING_APPROVAL

            # 幂等：同任务同操作键且摘要未变的重复请求返回原审批
            duplicate = await request_approval(bundle, task.id)
            assert duplicate.id == approval.id

            decided = await bundle.approvals.decide(
                owner_id=bundle.owner_id,
                task_id=task.id,
                approval_id=approval.id,
                decision="approve",
                reauth_password=ADMIN_PASSWORD,
            )
            assert decided.status is ApprovalState.APPROVED
            assert await get_task_status(bundle, task.id) is TaskStatus.QUEUED

            await bundle.task_service.mock_acquire(owner_id=bundle.owner_id, task_id=task.id)
            result = await bundle.approvals.execute_approved(
                owner_id=bundle.owner_id,
                task_id=task.id,
                approval_id=approval.id,
                proposal=make_proposal(),
                logical_step=STEP,
            )
            assert result.created is True
            assert result.operation.state is OperationState.PREPARED
            assert result.operation.idempotency_key == approval.op_key

            await bundle.approvals.mark_dispatched(
                owner_id=bundle.owner_id, task_id=task.id, op_key=approval.op_key
            )
            receipt = await bundle.sender.send(approval.op_key, {"body": "draft-1"})
            assert bundle.sender.count == 1
            await bundle.approvals.confirm(
                owner_id=bundle.owner_id, task_id=task.id, op_key=approval.op_key, receipt=receipt
            )
            ops = await bundle.approvals.list_operations(owner_id=bundle.owner_id, task_id=task.id)
            assert len(ops) == 1
            assert ops[0].state is OperationState.CONFIRMED
            assert ops[0].external_receipt == receipt

            # 同一批准重复执行：命中账本，不重复发送
            again = await bundle.approvals.execute_approved(
                owner_id=bundle.owner_id,
                task_id=task.id,
                approval_id=approval.id,
                proposal=make_proposal(),
                logical_step=STEP,
            )
            assert again.created is False
            assert bundle.sender.count == 1

            await bundle.task_service.mock_complete(
                owner_id=bundle.owner_id, task_id=task.id, outcome=TaskStatus.SUCCEEDED
            )
            assert await get_task_status(bundle, task.id) is TaskStatus.SUCCEEDED
        finally:
            bundle.db.close()

    asyncio.run(scenario())


def test_at05_two_devices_simultaneous_approve(engine: Engine, seeded_admin: dict) -> None:
    """AT05：两台设备同时批准——行锁串行化，仅一次有效决定。"""

    async def prepare():
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_running_task(bundle, goal="双设备并发批准")
            approval = await request_approval(bundle, task.id)
            return task.id, approval.id
        finally:
            bundle.db.close()

    task_id, approval_id = asyncio.run(prepare())
    barrier = threading.Barrier(2)
    lock = threading.Lock()
    results: list[tuple] = []

    def decide_one(_index: int):
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            barrier.wait(timeout=10)
            try:
                record = asyncio.run(
                    bundle.approvals.decide(
                        owner_id=bundle.owner_id,
                        task_id=task_id,
                        approval_id=approval_id,
                        decision="approve",
                        reauth_password=ADMIN_PASSWORD,
                    )
                )
                with lock:
                    results.append(("ok", record.status.value))
            except ApprovalError as exc:
                with lock:
                    results.append(("err", exc.code, exc.status))
        finally:
            bundle.db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(decide_one, range(2)))

    ok = [r for r in results if r[0] == "ok"]
    err = [r for r in results if r[0] == "err"]
    assert len(ok) == 1 and ok[0][1] == "APPROVED"
    assert len(err) == 1
    assert err[0][1] == "APPROVAL_ALREADY_DECIDED"
    assert err[0][2] == 409


def test_at05_tampered_target_not_executed(engine: Engine, seeded_admin: dict) -> None:
    """AT05：批准之后篡改目标再执行——摘要校验拒绝，不产生操作，审计留痕。"""

    async def scenario():
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_running_task(bundle, goal="篡改检查")
            approval = await request_and_approve(bundle, task.id)
            tampered = make_proposal(target="mailto:attacker@example.com")
            with pytest.raises(ApprovalError) as exc_info:
                await bundle.approvals.execute_approved(
                    owner_id=bundle.owner_id,
                    task_id=task.id,
                    approval_id=approval.id,
                    proposal=tampered,
                    logical_step=STEP,
                )
            assert exc_info.value.code == "APPROVAL_DIGEST_MISMATCH"
            assert exc_info.value.status == 409
            # 篡改执行未产生任何操作
            ops = await bundle.approvals.list_operations(owner_id=bundle.owner_id, task_id=task.id)
            assert ops == []
            # 审计记录篡改尝试（仅存摘要证据，不存明文回执）
            with engine.connect() as conn:
                rows = conn.execute(
                    text("SELECT outcome FROM app.audit WHERE action = :a"),
                    {"a": "approval.execute_attempt"},
                ).all()
            assert any(row[0] == "digest_mismatch" for row in rows)
            # 原批准仍有效：用原参数可正常执行
            result = await bundle.approvals.execute_approved(
                owner_id=bundle.owner_id,
                task_id=task.id,
                approval_id=approval.id,
                proposal=make_proposal(),
                logical_step=STEP,
            )
            assert result.created is True
        finally:
            bundle.db.close()

    asyncio.run(scenario())


def test_at05_expired_approval_not_executed(engine: Engine, seeded_admin: dict) -> None:
    """AT05：审批到期不得执行——PENDING 决定与 APPROVED 执行均返回 410。"""

    async def scenario():
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            owner = bundle.owner_id
            past = datetime.now(UTC) - timedelta(hours=1)

            # 场景一：PENDING 到期 → decide 返回 410，状态置 EXPIRED
            task = await create_running_task(bundle, goal="到期的待审")
            approval = await request_approval(bundle, task.id)
            with engine.begin() as conn:
                conn.execute(
                    text("UPDATE app.approvals SET expires_at = :ts WHERE id = :id"),
                    {"ts": past, "id": approval.id},
                )
            with pytest.raises(ApprovalError) as exc_info:
                await bundle.approvals.decide(
                    owner_id=owner,
                    task_id=task.id,
                    approval_id=approval.id,
                    decision="approve",
                    reauth_password=ADMIN_PASSWORD,
                )
            assert exc_info.value.code == "APPROVAL_EXPIRED"
            assert exc_info.value.status == 410
            repo = SqlApprovalRepository(bundle.db)
            record = await repo.get(approval.id)
            assert record is not None and record.status is ApprovalState.EXPIRED

            # 场景二：APPROVED 后到期 → 执行被拒 410，不得发送
            task2 = await create_running_task(bundle, goal="到期的已批")
            approval2 = await request_approval(bundle, task2.id)
            await bundle.approvals.decide(
                owner_id=owner,
                task_id=task2.id,
                approval_id=approval2.id,
                decision="approve",
                reauth_password=ADMIN_PASSWORD,
            )
            # Worker 已领取任务（RUNNING），随后尝试执行已到期的批准
            await bundle.task_service.mock_acquire(owner_id=owner, task_id=task2.id)
            with engine.begin() as conn:
                conn.execute(
                    text("UPDATE app.approvals SET expires_at = :ts WHERE id = :id"),
                    {"ts": past, "id": approval2.id},
                )
            with pytest.raises(ApprovalError) as exc_info:
                await bundle.approvals.execute_approved(
                    owner_id=owner,
                    task_id=task2.id,
                    approval_id=approval2.id,
                    proposal=make_proposal(),
                    logical_step=STEP,
                )
            assert exc_info.value.code == "APPROVAL_EXPIRED"
            assert exc_info.value.status == 410
            ops = await bundle.approvals.list_operations(owner_id=owner, task_id=task2.id)
            assert ops == []
            assert bundle.sender.count == 0
        finally:
            bundle.db.close()

    asyncio.run(scenario())


def test_at05_crash_before_receipt_then_reconcile(engine: Engine, seeded_admin: dict) -> None:
    """AT05 核心：外部已成功但本地保存回执前崩溃——恢复后对账，无重复提交。"""

    async def crash_phase():
        owner = admin_owner_id(engine)
        sender = FakeSender()
        bundle = make_bundle(engine, owner, sender)
        try:
            task = await create_running_task(bundle, goal="崩溃对账")
            approval = await request_and_approve(bundle, task.id)
            op_key = approval.op_key
            await bundle.approvals.execute_approved(
                owner_id=owner,
                task_id=task.id,
                approval_id=approval.id,
                proposal=make_proposal(),
                logical_step=STEP,
            )
            await bundle.approvals.mark_dispatched(owner_id=owner, task_id=task.id, op_key=op_key)
            receipt = await sender.send(op_key, {"body": "draft-1"})
            # 模拟崩溃：发送已成功，但本地尚未保存回执（不调用 confirm），会话直接丢弃
            return owner, task.id, approval.id, op_key, receipt["external_id"]
        finally:
            bundle.db.close()

    owner, task_id, approval_id, op_key, external_id = asyncio.run(crash_phase())

    async def recovery_phase():
        # 进程重启：全新会话与服务实例；发送端状态用已知事实重建（外部已成功一次）
        sender = FakeSender()
        sender.count = 1
        sender.receipts[op_key] = {"idempotency_key": op_key, "status": "sent"}
        bundle = make_bundle(engine, owner, sender)
        try:
            # 恢复后检查下游计数：发送端只成功一次
            assert sender.count == 1
            # Worker 恢复：派发状态未知 → 账本 UNKNOWN，任务 NEEDS_REVIEW
            await bundle.approvals.mark_unknown(owner_id=owner, task_id=task_id, op_key=op_key)
            assert await get_task_status(bundle, task_id) is TaskStatus.NEEDS_REVIEW

            # 对账前不得再次执行
            with pytest.raises(ApprovalError) as exc_info:
                await bundle.approvals.execute_approved(
                    owner_id=owner,
                    task_id=task_id,
                    approval_id=approval_id,
                    proposal=make_proposal(),
                    logical_step=STEP,
                )
            assert exc_info.value.code == "OPERATION_NEEDS_REVIEW"

            # 对账查无回执：保持 UNKNOWN，可重试
            async def missing_query(key: str) -> dict | None:
                return None

            with pytest.raises(ApprovalError) as exc_info:
                await bundle.approvals.reconcile(
                    owner_id=owner,
                    task_id=task_id,
                    op_key=op_key,
                    query_receipt=missing_query,
                )
            assert exc_info.value.code == "OPERATION_STILL_UNKNOWN"
            assert exc_info.value.retryable is True

            # 对账：按幂等键查询下游回执 → 实际已成功 → CONFIRMED
            await bundle.approvals.reconcile(
                owner_id=owner,
                task_id=task_id,
                op_key=op_key,
                query_receipt=sender.query_receipt,
            )
            ops = await bundle.approvals.list_operations(owner_id=owner, task_id=task_id)
            assert len(ops) == 1
            assert ops[0].state is OperationState.CONFIRMED
            assert ops[0].external_receipt is not None

            # 恢复后再执行：批准已消耗 → 命中账本，绝不重复提交
            again = await bundle.approvals.execute_approved(
                owner_id=owner,
                task_id=task_id,
                approval_id=approval_id,
                proposal=make_proposal(),
                logical_step=STEP,
            )
            assert again.created is False
            assert sender.count == 1

            # 用户核对已成功：RECONCILE 命令 NEEDS_REVIEW → QUEUED（须附明确结论与证据，A01）
            fresh = await bundle.tasks.get_for_owner(task_id, owner)
            assert fresh is not None
            await bundle.task_service.apply_command(
                owner_id=owner,
                task_id=task_id,
                command=TaskCommand.RECONCILE,
                expected_version=fresh.version,
                trace_id="at05-reconcile",
                resolution="succeeded",
                evidence="下游回执 external_id=" + external_id,
            )
            assert await get_task_status(bundle, task_id) is TaskStatus.QUEUED
            await bundle.task_service.mock_acquire(owner_id=owner, task_id=task_id)
            await bundle.task_service.mock_complete(
                owner_id=owner, task_id=task_id, outcome=TaskStatus.SUCCEEDED
            )
            assert await get_task_status(bundle, task_id) is TaskStatus.SUCCEEDED
        finally:
            bundle.db.close()

    asyncio.run(recovery_phase())


def test_at05_concurrent_execute_same_approval(engine: Engine, seeded_admin: dict) -> None:
    """同一批准并发执行：唯一插入 PREPARED，另一方撞账本 409，不重复发送。"""

    async def prepare():
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_running_task(bundle, goal="并发执行")
            approval = await request_and_approve(bundle, task.id)
            return task.id, approval.id, approval.op_key
        finally:
            bundle.db.close()

    task_id, approval_id, op_key = asyncio.run(prepare())
    barrier = threading.Barrier(2)
    lock = threading.Lock()
    results: list[tuple] = []

    def execute_one(_index: int):
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            barrier.wait(timeout=10)
            try:
                result = asyncio.run(
                    bundle.approvals.execute_approved(
                        owner_id=bundle.owner_id,
                        task_id=task_id,
                        approval_id=approval_id,
                        proposal=make_proposal(),
                        logical_step=STEP,
                    )
                )
                with lock:
                    results.append(("ok", result.created))
            except ApprovalError as exc:
                with lock:
                    results.append(("err", exc.code, exc.status))
        finally:
            bundle.db.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(execute_one, range(2)))

    ok = [r for r in results if r[0] == "ok"]
    err = [r for r in results if r[0] == "err"]
    assert len(ok) == 1 and ok[0][1] is True
    assert len(err) == 1
    assert err[0][1] == "OPERATION_IN_FLIGHT"
    assert err[0][2] == 409
    # 账本中该操作键仅一行
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT count(*) FROM app.operations WHERE op_key = :k"),
            {"k": op_key},
        ).scalar()
    assert rows == 1


def test_at05_l4_reauth_required(engine: Engine, seeded_admin: dict) -> None:
    """L4 批准必须重新认证：缺口令 403、错口令 401、正确口令通过。"""

    async def scenario():
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_running_task(bundle, goal="L4 重新认证")
            approval = await request_approval(bundle, task.id)
            with pytest.raises(ApprovalError) as exc_info:
                await bundle.approvals.decide(
                    owner_id=bundle.owner_id,
                    task_id=task.id,
                    approval_id=approval.id,
                    decision="approve",
                )
            assert exc_info.value.code == "REAUTH_REQUIRED"
            assert exc_info.value.status == 403
            with pytest.raises(ApprovalError) as exc_info:
                await bundle.approvals.decide(
                    owner_id=bundle.owner_id,
                    task_id=task.id,
                    approval_id=approval.id,
                    decision="approve",
                    reauth_password="wrong-password",
                )
            assert exc_info.value.code == "REAUTH_FAILED"
            assert exc_info.value.status == 401
            decided = await bundle.approvals.decide(
                owner_id=bundle.owner_id,
                task_id=task.id,
                approval_id=approval.id,
                decision="approve",
                reauth_password=ADMIN_PASSWORD,
            )
            assert decided.status is ApprovalState.APPROVED
        finally:
            bundle.db.close()

    asyncio.run(scenario())


def test_at05_reject_cancels_task(engine: Engine, seeded_admin: dict) -> None:
    """拒绝批准：审批 REJECTED，任务进入终态 CANCELLED，不得执行。"""

    async def scenario():
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_running_task(bundle, goal="拒绝批准")
            approval = await request_approval(bundle, task.id)
            decided = await bundle.approvals.decide(
                owner_id=bundle.owner_id,
                task_id=task.id,
                approval_id=approval.id,
                decision="reject",
            )
            assert decided.status is ApprovalState.REJECTED
            assert await get_task_status(bundle, task.id) is TaskStatus.CANCELLED
            with pytest.raises(ApprovalError) as exc_info:
                await bundle.approvals.execute_approved(
                    owner_id=bundle.owner_id,
                    task_id=task.id,
                    approval_id=approval.id,
                    proposal=make_proposal(),
                    logical_step=STEP,
                )
            assert exc_info.value.code == "TASK_STATE_CONFLICT"
        finally:
            bundle.db.close()

    asyncio.run(scenario())


def test_at05_hard_deny_never_reaches_approval(engine: Engine, seeded_admin: dict) -> None:
    """L5 与 secret 数据硬拒绝：不产生审批，任务保持 RUNNING。"""

    async def check(proposal: ActionProposal, expected_reason: str):
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_running_task(bundle, goal="硬拒绝")
            with pytest.raises(ApprovalError) as exc_info:
                await request_approval(bundle, task.id, proposal)
            assert exc_info.value.code == "POLICY_DENIED"
            assert exc_info.value.status == 403
            assert expected_reason in exc_info.value.details["reasons"]
            approvals = await bundle.approvals.list_approvals(
                owner_id=bundle.owner_id, task_id=task.id
            )
            assert approvals == []
            assert await get_task_status(bundle, task.id) is TaskStatus.RUNNING
        finally:
            bundle.db.close()

    asyncio.run(check(make_proposal(effect=ActionEffect.HOST_SECRET), "HARD_DENY_L5"))
    asyncio.run(check(make_proposal(data_level=DataLevel.SECRET), "HARD_DENY_SECRET_DATA"))


def login_csrf(client: TestClient, device: str = "test") -> str:
    response = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": device},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def test_at05_http_approval_endpoints(client: TestClient, app, engine: Engine):
    """HTTP 端点：未登录 401、列表、缺 CSRF 403、批准 200、重复决定 409、账本列表。"""

    async def prepare():
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_running_task(bundle, goal="HTTP 审批端点")
            approval = await request_approval(bundle, task.id)
            return task.id, approval.id
        finally:
            bundle.db.close()

    task_id, approval_id = asyncio.run(prepare())
    decision_url = "/api/v1/tasks/" + task_id + "/approvals/" + approval_id + "/decision"

    # 未登录 → 401
    response = client.post(decision_url, json={"decision": "approve"})
    assert response.status_code == 401

    csrf = login_csrf(client)
    # 审批列表
    response = client.get("/api/v1/tasks/" + task_id + "/approvals")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == approval_id
    assert items[0]["risk"] == "L4"
    assert items[0]["status"] == "PENDING"

    # L4 缺重新认证口令 → 403
    response = client.post(
        decision_url,
        json={"decision": "approve"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "REAUTH_REQUIRED"

    # 缺 CSRF → 403
    response = client.post(
        decision_url,
        json={"decision": "approve", "reauth_password": ADMIN_PASSWORD},
    )
    assert response.status_code == 403

    # 合法批准 → 200
    response = client.post(
        decision_url,
        json={"decision": "approve", "reauth_password": ADMIN_PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert response.json()["approval"]["status"] == "APPROVED"

    # 重复决定 → 409
    response = client.post(
        decision_url,
        json={"decision": "approve", "reauth_password": ADMIN_PASSWORD},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "APPROVAL_ALREADY_DECIDED"

    # 操作账本列表（尚无执行）
    response = client.get("/api/v1/tasks/" + task_id + "/operations")
    assert response.status_code == 200
    assert response.json()["items"] == []

    # 非法 decision 值 → 422（pydantic 枚举校验）
    response = client.post(
        "/api/v1/tasks/" + task_id + "/approvals/" + str(uuid.uuid4()) + "/decision",
        json={"decision": "maybe"},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 422
