"""集成测试：W20 审查修复（A01 人工核查约束 / A02 回复输入 / A03 模拟门禁）。

场景来源：交接文档《Ziya-开发完成情况审查与修复交接-2026-12-29》§2 A01/A02/A03，
Atlas-02 §5/§6。页面路径（API 命令端点）与服务层路径均覆盖。
诚实标记：账本同步与审计为真实 PostgreSQL；不涉及真实外发；
Worker 门禁验证使用 w03-1 默认图（fake.* 工具，模拟执行）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from apps.worker.worker import AtlasWorker, WorkerConfig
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
from atlas.application.approval import ApprovalService
from atlas.application.execution import ExecutionService
from atlas.application.task import TaskError, TaskService
from atlas.domain.policy import (
    ActionEffect,
    ActionProposal,
    DataLevel,
    OperationState,
    RiskLevel,
)
from atlas.domain.task import TaskCommand, TaskStatus
from atlas.ports.task import TaskRecord
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD, TEST_DB_URL

pytestmark = pytest.mark.integration

FAKE_TOOL = "fake.sender"
ALLOWED_TOOLS = frozenset({FAKE_TOOL})
STEP = "send-mail"
EVIDENCE = "下游管理页回执 external_id=ext-1，人工核对一致"


def make_proposal() -> ActionProposal:
    return ActionProposal(
        tool=FAKE_TOOL,
        tool_version="1.0.0",
        effect=ActionEffect.EXTERNAL_SEND,
        risk=RiskLevel.L4,
        target="mailto:friend@example.com",
        data_level=DataLevel.PERSONAL,
        params={"body": "draft-1"},
        content_checksum="b" * 64,
    )


@dataclass
class Bundle:
    db: Session
    tasks: SqlTaskRepository
    operations: SqlOperationRepository
    task_service: TaskService
    approvals: ApprovalService
    owner_id: str


def make_bundle(engine: Engine, owner_id: str) -> Bundle:
    """独立会话与服务实例；TaskService 注入账本与审计（A01 修复要求同步）。"""
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    hasher = Argon2PasswordHasher()

    async def verify_password(user_id: str, password: str) -> bool:
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT password_hash FROM app.users WHERE id = :id"),
                {"id": str(user_id)},
            ).scalar()
        return row is not None and hasher.verify(password, str(row))

    tasks = SqlTaskRepository(db)
    events = SqlTaskEventRepository(db)
    operations = SqlOperationRepository(db)
    task_service = TaskService(
        tasks=tasks,
        events=events,
        idempotency=SqlIdempotencyRepository(db),
        projects=SqlProjectRepository(db),
        runs=SqlRunRepository(db),
        clock=SystemClock(),
        db=db,
        operations=operations,
        audit=SqlAuditSink(db),
    )
    approvals = ApprovalService(
        tasks=tasks,
        approvals=SqlApprovalRepository(db),
        operations=operations,
        task_service=task_service,
        audit=SqlAuditSink(db),
        clock=SystemClock(),
        db=db,
        password_verifier=verify_password,
    )
    return Bundle(
        db=db,
        tasks=tasks,
        operations=operations,
        task_service=task_service,
        approvals=approvals,
        owner_id=owner_id,
    )


def admin_owner_id(engine: Engine) -> str:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT id FROM app.users WHERE login = :login"),
            {"login": ADMIN_LOGIN},
        ).scalar()
    return str(row)


async def create_task_record(bundle: Bundle, goal: str, *, kind: str = "research") -> TaskRecord:
    projects = SqlProjectRepository(bundle.db)
    project = await projects.ensure_default(bundle.owner_id)
    now = datetime.now(UTC)
    task = TaskRecord(
        id=str(uuid.uuid4()),
        owner_id=bundle.owner_id,
        project_id=project.id,
        kind=kind,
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
    return task


async def get_task(bundle: Bundle, task_id: str) -> TaskRecord:
    task = await bundle.tasks.get_for_owner(task_id, bundle.owner_id)
    assert task is not None
    return task


async def drive_to_unknown_operation(bundle: Bundle, task: TaskRecord) -> str:
    """批准 → 受批执行 → 派发 → 标记未知：账本 UNKNOWN、任务 NEEDS_REVIEW。"""
    await bundle.task_service.mock_acquire(owner_id=bundle.owner_id, task_id=task.id)
    approval = await bundle.approvals.request_approval(
        owner_id=bundle.owner_id,
        task_id=task.id,
        proposal=make_proposal(),
        logical_step=STEP,
        allowed_tools=ALLOWED_TOOLS,
    )
    await bundle.approvals.decide(
        owner_id=bundle.owner_id,
        task_id=task.id,
        approval_id=approval.id,
        decision="approve",
        reauth_password=ADMIN_PASSWORD,
    )
    await bundle.task_service.mock_acquire(owner_id=bundle.owner_id, task_id=task.id)
    await bundle.approvals.execute_approved(
        owner_id=bundle.owner_id,
        task_id=task.id,
        approval_id=approval.id,
        proposal=make_proposal(),
        logical_step=STEP,
    )
    await bundle.approvals.mark_dispatched(
        owner_id=bundle.owner_id, task_id=task.id, op_key=approval.op_key
    )
    await bundle.approvals.mark_unknown(
        owner_id=bundle.owner_id, task_id=task.id, op_key=approval.op_key
    )
    return approval.op_key


# -- A01：人工核查必须在缺少证据或明确结论时保持冻结 --


def test_a01_reconcile_requires_explicit_resolution(engine: Engine, seeded_admin: dict) -> None:
    """A01：核查命令未给出明确结论 → 422 拒绝，任务保持冻结、版本不变。"""

    async def scenario() -> None:
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_task_record(bundle, "核查约束-缺结论")
            await drive_to_unknown_operation(bundle, task)
            fresh = await get_task(bundle, task.id)
            assert fresh.status is TaskStatus.NEEDS_REVIEW
            with pytest.raises(TaskError) as exc_info:
                await bundle.task_service.apply_command(
                    owner_id=bundle.owner_id,
                    task_id=task.id,
                    command=TaskCommand.RECONCILE,
                    expected_version=fresh.version,
                    trace_id="w20-a01",
                    evidence=EVIDENCE,
                )
            assert exc_info.value.status == 422
            assert exc_info.value.code == "VALIDATION_ERROR"
            again = await get_task(bundle, task.id)
            assert again.status is TaskStatus.NEEDS_REVIEW
            assert again.version == fresh.version
        finally:
            bundle.db.close()

    asyncio.run(scenario())


def test_a01_reconcile_rejects_placeholder_evidence(engine: Engine, seeded_admin: dict) -> None:
    """A01：占位/空证据（含旧前端自动填入的「（无）」）→ 422 拒绝，任务保持冻结。"""

    async def scenario() -> None:
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_task_record(bundle, "核查约束-占位证据")
            await drive_to_unknown_operation(bundle, task)
            fresh = await get_task(bundle, task.id)
            for bad in ("（无）", "(无)", "", "   ", "None", "-", "n/a"):
                with pytest.raises(TaskError) as exc_info:
                    await bundle.task_service.apply_command(
                        owner_id=bundle.owner_id,
                        task_id=task.id,
                        command=TaskCommand.RECONCILE,
                        expected_version=fresh.version,
                        trace_id="w20-a01",
                        resolution="succeeded",
                        evidence=bad,
                    )
                assert exc_info.value.status == 422, f"证据 {bad!r} 应被拒绝"
            again = await get_task(bundle, task.id)
            assert again.status is TaskStatus.NEEDS_REVIEW
            assert again.version == fresh.version
        finally:
            bundle.db.close()

    asyncio.run(scenario())


def test_a01_reconcile_succeeded_syncs_ledger_and_audit(engine: Engine, seeded_admin: dict) -> None:
    """A01：结论 succeeded → QUEUED；UNKNOWN 账本 → CONFIRMED（受控证据引用）；
    写审计；事件流带结论与摘要；旧版本重放 → 409。"""

    async def scenario() -> None:
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_task_record(bundle, "核查约束-已成功")
            op_key = await drive_to_unknown_operation(bundle, task)
            fresh = await get_task(bundle, task.id)
            assert fresh.status is TaskStatus.NEEDS_REVIEW
            await bundle.task_service.apply_command(
                owner_id=bundle.owner_id,
                task_id=task.id,
                command=TaskCommand.RECONCILE,
                expected_version=fresh.version,
                trace_id="w20-a01-confirm",
                resolution="succeeded",
                evidence=EVIDENCE,
            )
            assert (await get_task(bundle, task.id)).status is TaskStatus.QUEUED

            ops = await bundle.operations.list_for_task(task.id)
            op = next(o for o in ops if o.op_key == op_key)
            assert op.state is OperationState.CONFIRMED
            assert op.confirmed_at is not None
            receipt = op.external_receipt or {}
            assert receipt["source"] == "manual_review"
            assert receipt["conclusion"] == "succeeded"
            digest = hashlib.sha256(EVIDENCE.strip().encode("utf-8")).hexdigest()[:16]
            assert receipt["evidence_digest"] == digest
            assert receipt["reviewed_at"]
            # 证据正文不落账本，只存受控摘要引用
            assert EVIDENCE not in json.dumps(receipt, ensure_ascii=False)

            with engine.connect() as conn:
                audit_rows = conn.execute(
                    text(
                        "SELECT action, outcome FROM app.audit "
                        "WHERE action = 'task.reconcile' AND target = :tid"
                    ),
                    {"tid": task.id},
                ).all()
            assert [tuple(row) for row in audit_rows] == [("task.reconcile", "succeeded")]

            with engine.connect() as conn:
                payload = conn.execute(
                    text(
                        "SELECT payload FROM app.task_events WHERE task_id = :tid "
                        "AND type = 'task.status' ORDER BY seq DESC LIMIT 1"
                    ),
                    {"tid": task.id},
                ).scalar()
            event = json.loads(payload) if isinstance(payload, str) else payload
            assert event["resolution"] == "succeeded"
            assert event["evidence_digest"] == digest

            # 重放：版本已递增，旧版本命令被拒（409），不得重复派发
            with pytest.raises(TaskError) as exc_info:
                await bundle.task_service.apply_command(
                    owner_id=bundle.owner_id,
                    task_id=task.id,
                    command=TaskCommand.RECONCILE,
                    expected_version=fresh.version,
                    trace_id="w20-a01-replay",
                    resolution="succeeded",
                    evidence=EVIDENCE,
                )
            assert exc_info.value.status == 409
        finally:
            bundle.db.close()

    asyncio.run(scenario())


def test_a01_reconcile_not_executed_cancels_and_marks_not_sent(
    engine: Engine, seeded_admin: dict
) -> None:
    """A01：结论 not_executed → CANCELLED；UNKNOWN 账本 → NOT_SENT；终态事件齐备。"""

    async def scenario() -> None:
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_task_record(bundle, "核查约束-未执行")
            op_key = await drive_to_unknown_operation(bundle, task)
            fresh = await get_task(bundle, task.id)
            await bundle.task_service.apply_command(
                owner_id=bundle.owner_id,
                task_id=task.id,
                command=TaskCommand.RECONCILE,
                expected_version=fresh.version,
                trace_id="w20-a01-not-sent",
                resolution="not_executed",
                evidence=EVIDENCE,
            )
            assert (await get_task(bundle, task.id)).status is TaskStatus.CANCELLED
            ops = await bundle.operations.list_for_task(task.id)
            op = next(o for o in ops if o.op_key == op_key)
            assert op.state is OperationState.NOT_SENT
            with engine.connect() as conn:
                types = (
                    conn.execute(
                        text("SELECT type FROM app.task_events WHERE task_id = :tid ORDER BY seq"),
                        {"tid": task.id},
                    )
                    .scalars()
                    .all()
                )
            assert "task.finished" in types
        finally:
            bundle.db.close()

    asyncio.run(scenario())


def _login(client: TestClient) -> str:
    response = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": "w20-test"},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def _create_task(
    client: TestClient, csrf: str, *, kind: str = "research", goal: str = "任务"
) -> str:
    response = client.post(
        "/api/v1/tasks",
        json={"kind": kind, "goal": goal},
        headers={"Idempotency-Key": str(uuid.uuid4()), "X-CSRF-Token": csrf},
    )
    assert response.status_code == 202
    return response.json()["id"]


def test_a01_api_page_path_reconcile(
    client: TestClient, seeded_admin: dict, engine: Engine
) -> None:
    """A01 页面路径：占位证据/缺结论 → 422；有效结论 → 202 且账本同步。"""
    csrf = _login(client)
    task_id = _create_task(client, csrf, goal="核查约束-API 路径")
    owner_id = admin_owner_id(engine)

    async def setup() -> tuple[str, int]:
        bundle = make_bundle(engine, owner_id)
        try:
            task = await get_task(bundle, task_id)
            op_key = await drive_to_unknown_operation(bundle, task)
            fresh = await get_task(bundle, task_id)
            return op_key, fresh.version
        finally:
            bundle.db.close()

    op_key, version = asyncio.run(setup())

    def post_command(body: dict, ver: int):
        return client.post(
            f"/api/v1/tasks/{task_id}/commands",
            json=body,
            headers={"If-Match": f'"{ver}"', "X-CSRF-Token": csrf},
        )

    # 占位证据 → 422，任务保持冻结
    response = post_command(
        {"action": "reconcile", "resolution": "succeeded", "evidence": "（无）"}, version
    )
    assert response.status_code == 422
    # 缺结论 → 422
    response = post_command({"action": "reconcile", "evidence": EVIDENCE}, version)
    assert response.status_code == 422
    # 有效结论 → 202，任务恢复排队
    response = post_command(
        {"action": "reconcile", "resolution": "succeeded", "evidence": EVIDENCE}, version
    )
    assert response.status_code == 202
    assert response.json()["status"] == "QUEUED"

    async def verify_ledger() -> None:
        bundle = make_bundle(engine, owner_id)
        try:
            ops = await bundle.operations.list_for_task(task_id)
            op = next(o for o in ops if o.op_key == op_key)
            assert op.state is OperationState.CONFIRMED
            assert (op.external_receipt or {})["source"] == "manual_review"
        finally:
            bundle.db.close()

    asyncio.run(verify_ledger())


# -- A02：回复命令按 Atlas-02 §6 携带 input_ref，持久化后由 Worker 消费 --


def test_a02_reply_requires_input(engine: Engine, seeded_admin: dict) -> None:
    """A02：空回复 → 422 拒绝，任务保持 WAITING_INPUT。"""

    async def scenario() -> None:
        bundle = make_bundle(engine, admin_owner_id(engine))
        try:
            task = await create_task_record(bundle, "回复约束-空输入")
            await bundle.task_service.mock_acquire(owner_id=bundle.owner_id, task_id=task.id)
            await bundle.task_service.apply_internal(
                owner_id=bundle.owner_id, task_id=task.id, trigger="waiting_input"
            )
            bundle.db.commit()
            fresh = await get_task(bundle, task.id)
            assert fresh.status is TaskStatus.WAITING_INPUT
            with pytest.raises(TaskError) as exc_info:
                await bundle.task_service.apply_command(
                    owner_id=bundle.owner_id,
                    task_id=task.id,
                    command=TaskCommand.REPLY,
                    expected_version=fresh.version,
                    trace_id="w20-a02",
                    input_ref="   ",
                )
            assert exc_info.value.status == 422
            again = await get_task(bundle, task.id)
            assert again.status is TaskStatus.WAITING_INPUT
        finally:
            bundle.db.close()

    asyncio.run(scenario())


def test_a02_reply_persists_pending_input_for_worker(engine: Engine, seeded_admin: dict) -> None:
    """A02：回复内容持久化到任务暂存列；Worker 领取后可消费并清空（一次性）。"""

    async def scenario() -> None:
        owner = admin_owner_id(engine)
        bundle = make_bundle(engine, owner)
        try:
            task = await create_task_record(bundle, "回复约束-暂存", kind="knowledge")
            await bundle.task_service.mock_acquire(owner_id=owner, task_id=task.id)
            await bundle.task_service.apply_internal(
                owner_id=owner, task_id=task.id, trigger="waiting_input"
            )
            bundle.db.commit()
            fresh = await get_task(bundle, task.id)
            await bundle.task_service.apply_command(
                owner_id=owner,
                task_id=task.id,
                command=TaskCommand.REPLY,
                expected_version=fresh.version,
                trace_id="w20-a02",
                input_ref="补充材料：Q3 报告要点",
            )
            assert (await get_task(bundle, task.id)).status is TaskStatus.QUEUED
            # 暂存持久化（新会话可读，重启后可恢复）
            bundle.db.close()
        finally:
            bundle.db.close()

        # Worker 侧：领取任务 → 恢复分支消费 pending_input → 清空
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        worker = AtlasWorker(
            factory=factory,
            database_url=TEST_DB_URL,
            config=WorkerConfig(worker_id="w20-a02"),
        )
        db = factory()
        try:
            execution = ExecutionService(
                tasks=SqlTaskRepository(db),
                runs=SqlRunRepository(db),
                events=SqlTaskEventRepository(db),
                operations=SqlOperationRepository(db),
                clock=SystemClock(),
                db=db,
            )
            claim = await execution.claim_next("w20-a02", lease_seconds=30)
            assert claim is not None
            assert claim.task.pending_input == "补充材料：Q3 报告要点"
            # 恢复分支以暂存内容生成恢复消息（answer=user_reply），成功后清空
            await worker._clear_pending_input(db, claim)
            stored = await SqlTaskRepository(db).get_for_owner(claim.task.id, owner)
            assert stored is not None and stored.pending_input is None
        finally:
            db.close()

    asyncio.run(scenario())


def test_a02_api_reply_with_input_ref_accepted(
    client: TestClient, seeded_admin: dict, engine: Engine
) -> None:
    """A02 复现路径：前端 {"action":"reply","input_ref":...} 不再被 extra_forbidden 拒绝。"""
    csrf = _login(client)
    task_id = _create_task(client, csrf, goal="回复约束-API")
    owner_id = admin_owner_id(engine)

    async def setup() -> int:
        bundle = make_bundle(engine, owner_id)
        try:
            await bundle.task_service.mock_acquire(owner_id=owner_id, task_id=task_id)
            await bundle.task_service.apply_internal(
                owner_id=owner_id, task_id=task_id, trigger="waiting_input"
            )
            bundle.db.commit()
            fresh = await get_task(bundle, task_id)
            assert fresh.status is TaskStatus.WAITING_INPUT
            return fresh.version
        finally:
            bundle.db.close()

    version = asyncio.run(setup())
    response = client.post(
        f"/api/v1/tasks/{task_id}/commands",
        json={"action": "reply", "input_ref": "test"},
        headers={"If-Match": f'"{version}"', "X-CSRF-Token": csrf},
    )
    assert response.status_code == 202
    assert response.json()["status"] == "QUEUED"

    async def verify_stored() -> None:
        bundle = make_bundle(engine, owner_id)
        try:
            stored = await get_task(bundle, task_id)
            assert stored.pending_input == "test"
        finally:
            bundle.db.close()

    asyncio.run(verify_stored())


# -- A03：生产路径禁用模拟兜底；测试模式清晰标识 --


def _make_worker(config: WorkerConfig) -> tuple[AtlasWorker, Engine]:
    engine = create_engine(TEST_DB_URL)
    factory = sessionmaker(engine)
    worker = AtlasWorker(factory=factory, database_url=TEST_DB_URL, config=config)
    return worker, engine


def _task_status(engine: Engine, task_id: str) -> str:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT status FROM app.tasks WHERE id = :id"), {"id": task_id}
        ).scalar()


def _step_events(engine: Engine, task_id: str) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT payload FROM app.task_events "
                "WHERE task_id = :id AND type = 'step' ORDER BY seq"
            ),
            {"id": task_id},
        ).scalars()
    return [json.loads(row) if isinstance(row, str) else row for row in rows]


class TestA03SimulatedGate:
    def test_production_path_rejects_simulated_tools(
        self, client: TestClient, seeded_admin: dict
    ) -> None:
        """A03：w03-1 默认图未获准模拟 → 诚实失败 CAPABILITY_UNAVAILABLE，不产生模拟成功。"""
        csrf = _login(client)
        task_id = _create_task(client, csrf, kind="knowledge", goal="知识整理")
        worker, engine = _make_worker(WorkerConfig(worker_id="w20-a03"))
        try:
            outcome = asyncio.run(worker.run_once())
            assert outcome == "failed:CAPABILITY_UNAVAILABLE"
            assert _task_status(engine, task_id) == "FAILED"
            events = _step_events(engine, task_id)
            gate = next(e for e in events if e.get("step_id") == "capability-gate")
            assert gate["code"] == "CAPABILITY_UNAVAILABLE"
            # 不得出现模拟工具的成功回执事件
            assert not any(e.get("tool_result") for e in events)
        finally:
            engine.dispose()

    def test_test_mode_marks_simulated(self, client: TestClient, seeded_admin: dict) -> None:
        """A03：测试模式显式开启后模拟结果清晰标识 simulated=True，不与真实交付混淆。"""
        csrf = _login(client)
        task_id = _create_task(client, csrf, kind="knowledge", goal="知识整理")
        worker, engine = _make_worker(
            WorkerConfig(worker_id="w20-a03-sim", allow_simulated_tools=True)
        )
        try:
            outcome = asyncio.run(worker.run_once())
            assert outcome == "succeeded"
            assert _task_status(engine, task_id) == "SUCCEEDED"
            events = _step_events(engine, task_id)
            assert events, "测试模式应有 step 事件"
            assert all(e.get("simulated") is True for e in events)
        finally:
            engine.dispose()
