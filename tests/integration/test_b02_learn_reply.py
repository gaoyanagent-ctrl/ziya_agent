"""集成测试：W20 第二轮复查 B02——续答真实消费链路（学习图分派）。

将复查隔离实验（交接文档《Ziya-第二轮复查与修复交接-W20-2026-12-30》§3 B02）
固化为回归测试：

- 经正常入口（API + material_refs）创建 learn 任务；Worker 自然进入
  WAITING_INPUT 并释放租约（不以内部状态修改代替）；
- API 提交回复后 Worker 恢复检查点，下一步实际采用该答案（判题历史入库
  课程库）；消费后清空暂存；
- 覆盖：重复提交（409）、空输入（422）、跨设备回复、领取后崩溃（回收 →
  恰好消费一次）、图成功但暂存未清时重启（不丢失、不重复消费）；
- 旧图策略单独记录：已执行过的旧 run（epoch ≥ 1）不做未受测迁移，
  GRAPH_VERSION_UNSUPPORTED 诚实拒绝。

真实 PostgreSQL（迁移 0013）+ 真实 LearningService + 真实 Postgres 检查点；
夹具 notebook_one.ipynb：第一章练习「表达式 2 ** 10 的值是多少？」参考答案 1024，
第二章练习「range(3) 依次输出哪三个数？」参考答案 0 1 2。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from apps.worker.reclaimer import Reclaimer
from apps.worker.worker import AtlasWorker, WorkerConfig
from atlas.adapters.clock import SystemClock
from atlas.adapters.repositories import (
    SqlOperationRepository,
    SqlRunRepository,
    SqlTaskEventRepository,
    SqlTaskRepository,
)
from atlas.application.execution import GRAPH_VERSION, ExecutionService
from atlas.domain.task import TaskStatus
from atlas.graphs.learning import LEARN_GRAPH_VERSION
from atlas.ports.task import RunRecord, TaskRecord
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD, TEST_DB_URL

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "learning"
NOTEBOOK = "notebook_one.ipynb"
ANSWER_1 = "1024"
ANSWER_2 = "0 1 2"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _admin_id(engine: Engine) -> str:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT id FROM app.users WHERE login = :login"),
            {"login": ADMIN_LOGIN},
        ).scalar()
    assert row is not None
    return str(row)


def _seed_project(engine: Engine, owner_id: str, name: str) -> str:
    project_id = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app.projects (id, owner_id, name, privacy) "
                "VALUES (:id, :owner, :name, 'private')"
            ),
            {"id": project_id, "owner": owner_id, "name": name},
        )
    return project_id


def login_csrf(client: TestClient, device: str = "web") -> str:
    response = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": device},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def import_lesson(client: TestClient, csrf: str, project_id: str, name: str) -> dict:
    response = client.post(
        "/api/v1/lessons",
        json={
            "project_id": project_id,
            "material_name": name,
            "filename": NOTEBOOK,
            "content": _read(NOTEBOOK),
        },
        headers={"X-CSRF-Token": csrf, "Idempotency-Key": "b02-import-1"},
    )
    assert response.status_code == 201
    return response.json()


def create_learn_task(client: TestClient, csrf: str, lesson_id: str, goal: str) -> str:
    response = client.post(
        "/api/v1/tasks",
        json={"kind": "learn", "goal": goal, "material_refs": ["lesson:" + lesson_id]},
        headers={"X-CSRF-Token": csrf, "Idempotency-Key": str(uuid.uuid4())},
    )
    assert response.status_code == 202
    return response.json()["id"]


def reply(client: TestClient, csrf: str, task_id: str, version: int, content: str):
    return client.post(
        "/api/v1/tasks/" + task_id + "/commands",
        json={"action": "reply", "input_ref": content},
        headers={"If-Match": '"' + str(version) + '"', "X-CSRF-Token": csrf},
    )


def _make_worker(worker_id: str) -> tuple[AtlasWorker, Engine]:
    engine = create_engine(TEST_DB_URL)
    factory = sessionmaker(engine)
    worker = AtlasWorker(
        factory=factory,
        database_url=TEST_DB_URL,
        config=WorkerConfig(worker_id=worker_id),
    )
    return worker, engine


def _scalar(engine: Engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def _task_status(engine: Engine, task_id: str) -> str:
    return _scalar(engine, "SELECT status FROM app.tasks WHERE id = :id", id=task_id)


def _task_version(engine: Engine, task_id: str) -> int:
    return _scalar(engine, "SELECT version FROM app.tasks WHERE id = :id", id=task_id)


def _pending_input(engine: Engine, task_id: str):
    return _scalar(engine, "SELECT pending_input FROM app.tasks WHERE id = :id", id=task_id)


def _run_active(engine: Engine, task_id: str) -> bool:
    return bool(
        _scalar(
            engine,
            "SELECT active FROM app.runs WHERE task_id = :id ORDER BY epoch DESC LIMIT 1",
            id=task_id,
        )
    )


def _events(engine: Engine, task_id: str, type_: str) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT payload FROM app.task_events "
                "WHERE task_id = :id AND type = :type ORDER BY seq"
            ),
            {"id": task_id, "type": type_},
        ).scalars()
    return [json.loads(row) if isinstance(row, str) else row for row in rows]


def _steps(engine: Engine, task_id: str) -> list[dict]:
    return _events(engine, task_id, "step")


def _expire_lease(engine: Engine, task_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE app.runs SET lease_until = now() - interval '60 seconds' "
                "WHERE task_id = :id"
            ),
            {"id": task_id},
        )


def _lesson_attempts(client: TestClient, csrf: str, lesson_id: str) -> list[dict]:
    view = client.get("/api/v1/lessons/" + lesson_id, headers={"X-CSRF-Token": csrf}).json()
    return view["progress"]["attempts"]


def test_b02_learn_reply_end_to_end(client: TestClient, seeded_admin: dict, engine: Engine) -> None:
    """B02 主链路：正常入口建任务 → 自然 WAITING_INPUT → API 回复 → 真实消费 → 完成。"""
    csrf = login_csrf(client)
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, "B02 学习项目")
    lesson = import_lesson(client, csrf, project_id, "Python 入门")
    lesson_id = lesson["lesson_id"]
    ch1 = lesson["chapters"][0]["chapter_id"]
    ch2 = lesson["chapters"][1]["chapter_id"]
    task_id = create_learn_task(client, csrf, lesson_id, "完成 Python 入门第一章与第二章练习")

    worker, wengine = _make_worker("b02-main")
    try:
        # 1) 首次执行：真实图中断自然进入 WAITING_INPUT 并释放租约
        assert asyncio.run(worker.run_once()) == "waiting"
        assert _task_status(wengine, task_id) == "WAITING_INPUT"
        assert _run_active(wengine, task_id) is False
        requested = [
            e for e in _steps(wengine, task_id) if e.get("step_id") == "learn-answer-requested"
        ]
        assert len(requested) == 1
        assert requested[0]["chapter_id"] == ch1
        assert _pending_input(wengine, task_id) is None

        # 2) API 提交回复 → QUEUED，暂存入库
        response = reply(client, csrf, task_id, _task_version(wengine, task_id), ANSWER_1)
        assert response.status_code == 202
        assert _task_status(wengine, task_id) == "QUEUED"
        assert _pending_input(wengine, task_id) == ANSWER_1

        # 3) Worker 恢复检查点：下一步实际采用答案（判题历史入库）；消费后清空暂存；
        #    第二章仍需作答 → 再次回到 WAITING_INPUT（多轮学习）
        assert asyncio.run(worker.run_once()) == "waiting"
        attempts = _lesson_attempts(client, csrf, lesson_id)
        assert len(attempts) == 1
        assert attempts[0]["answer"] == ANSWER_1
        assert attempts[0]["correct"] is True
        assert attempts[0]["chapter_id"] == ch1
        assert _pending_input(wengine, task_id) is None
        assert _task_status(wengine, task_id) == "WAITING_INPUT"
        requested = [
            e for e in _steps(wengine, task_id) if e.get("step_id") == "learn-answer-requested"
        ]
        assert len(requested) == 2
        assert requested[1]["chapter_id"] == ch2

        # 4) 第二章作答 → 任务完成：learn-report 回写反馈，SUCCEEDED
        response = reply(client, csrf, task_id, _task_version(wengine, task_id), ANSWER_2)
        assert response.status_code == 202
        assert asyncio.run(worker.run_once()) == "succeeded"
        assert _task_status(wengine, task_id) == "SUCCEEDED"
        assert _pending_input(wengine, task_id) is None
        reports = [e for e in _steps(wengine, task_id) if e.get("step_id") == "learn-report"]
        assert len(reports) == 1
        assert reports[0]["outcome"] == "completed"
        assert reports[0]["correct"] is True
        assert reports[0]["chapter_id"] == ch2
        attempts = _lesson_attempts(client, csrf, lesson_id)
        assert len(attempts) == 2
        assert attempts[1]["answer"] == ANSWER_2
        assert attempts[1]["correct"] is True
    finally:
        wengine.dispose()


def test_b02_reply_duplicate_and_empty_rejected(
    client: TestClient, seeded_admin: dict, engine: Engine
) -> None:
    """B02 边界：空输入 422；重复提交 409（首次回复后任务已排队，不再 WAITING_INPUT）。"""
    csrf = login_csrf(client)
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, "B02 边界项目")
    lesson = import_lesson(client, csrf, project_id, "Python 入门")
    lesson_id = lesson["lesson_id"]
    task_id = create_learn_task(client, csrf, lesson_id, "边界场景")

    worker, wengine = _make_worker("b02-edge")
    try:
        assert asyncio.run(worker.run_once()) == "waiting"
        # 空输入 → 422，任务保持等待
        response = reply(client, csrf, task_id, _task_version(wengine, task_id), "   ")
        assert response.status_code == 422
        assert response.json()["code"] == "VALIDATION_ERROR"
        assert _task_status(wengine, task_id) == "WAITING_INPUT"
        # 首次回复 → 202 QUEUED
        response = reply(client, csrf, task_id, _task_version(wengine, task_id), ANSWER_1)
        assert response.status_code == 202
        assert _task_status(wengine, task_id) == "QUEUED"
        # 重复提交：任务已不在 WAITING_INPUT → 409，暂存不被覆盖
        response = reply(client, csrf, task_id, _task_version(wengine, task_id), "512")
        assert response.status_code == 409
        assert response.json()["code"] == "TASK_STATE_CONFLICT"
        assert _pending_input(wengine, task_id) == ANSWER_1
        # 首答恰好消费一次
        assert asyncio.run(worker.run_once()) == "waiting"
        attempts = _lesson_attempts(client, csrf, lesson_id)
        assert len(attempts) == 1
        assert attempts[0]["answer"] == ANSWER_1
    finally:
        wengine.dispose()


def test_b02_reply_cross_device_session(
    client: TestClient, seeded_admin: dict, engine: Engine
) -> None:
    """B02 跨设备：第二设备会话提交回复，原 Worker 照常消费。"""
    csrf = login_csrf(client, device="b02-web")
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, "B02 跨设备项目")
    lesson = import_lesson(client, csrf, project_id, "Python 入门")
    lesson_id = lesson["lesson_id"]
    task_id = create_learn_task(client, csrf, lesson_id, "跨设备作答")

    worker, wengine = _make_worker("b02-device")
    try:
        assert asyncio.run(worker.run_once()) == "waiting"
        csrf_phone = login_csrf(client, device="b02-phone")
        response = reply(client, csrf_phone, task_id, _task_version(wengine, task_id), ANSWER_1)
        assert response.status_code == 202
        assert asyncio.run(worker.run_once()) == "waiting"
        attempts = _lesson_attempts(client, csrf, lesson_id)
        assert len(attempts) == 1
        assert attempts[0]["answer"] == ANSWER_1
    finally:
        wengine.dispose()


def test_b02_claim_crash_reclaim_consumes_once(
    client: TestClient, seeded_admin: dict, engine: Engine
) -> None:
    """B02 领取后崩溃：领取成功但未执行图即崩溃 → 租约过期 → 回收 RETRY_WAIT →
    新 Worker 恢复同一检查点线程，回复恰好消费一次（不丢失、不重复）。"""
    csrf = login_csrf(client)
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, "B02 崩溃项目")
    lesson = import_lesson(client, csrf, project_id, "Python 入门")
    lesson_id = lesson["lesson_id"]
    task_id = create_learn_task(client, csrf, lesson_id, "崩溃恢复")

    worker, wengine = _make_worker("b02-crash")
    factory = sessionmaker(wengine)
    try:
        assert asyncio.run(worker.run_once()) == "waiting"
        response = reply(client, csrf, task_id, _task_version(wengine, task_id), ANSWER_1)
        assert response.status_code == 202

        # 模拟领取后崩溃：领取成功（RUNNING）但进程死亡——未执行图、未释放租约
        async def crash_claim() -> str:
            db: Session = factory()
            try:
                execution = ExecutionService(
                    tasks=SqlTaskRepository(db),
                    runs=SqlRunRepository(db),
                    events=SqlTaskEventRepository(db),
                    operations=SqlOperationRepository(db),
                    clock=SystemClock(),
                    db=db,
                )
                claim = await execution.claim_next(
                    "b02-crash-worker",
                    lease_seconds=1,
                    graph_version=GRAPH_VERSION,
                    kind_graph_versions={"learn": LEARN_GRAPH_VERSION},
                )
                assert claim is not None
                return claim.run.id
            finally:
                db.close()  # 进程崩溃语义：不提交释放、不清理

        run_id = asyncio.run(crash_claim())
        assert _task_status(wengine, task_id) == "RUNNING"

        # 租约过期 → 回收：RUNNING 无未知写 → RETRY_WAIT（立即可再领取）
        _expire_lease(wengine, task_id)
        summary = asyncio.run(Reclaimer(factory=factory).reclaim_once())
        assert summary["runs_expired"] >= 1
        assert summary["actions"][run_id] == "requeued"
        assert _task_status(wengine, task_id) == "RETRY_WAIT"

        # 新 Worker 接管：恢复同一检查点线程，回复恰好消费一次
        assert asyncio.run(worker.run_once()) == "waiting"
        assert _task_status(wengine, task_id) == "WAITING_INPUT"
        attempts = _lesson_attempts(client, csrf, lesson_id)
        assert len(attempts) == 1
        assert attempts[0]["answer"] == ANSWER_1
    finally:
        wengine.dispose()


class _CrashBeforeClearWorker(AtlasWorker):
    """故障注入：暂存清理必崩溃（模拟图执行成功但暂存尚未清空的窗口）。"""

    async def _clear_pending_input(self, db: Session, claim) -> None:  # noqa: ANN001
        raise RuntimeError("injected: crash before clearing pending_input")


def test_b02_restart_after_success_before_clear(
    client: TestClient, seeded_admin: dict, engine: Engine
) -> None:
    """B02 重启窗口：图执行成功但暂存未清 → 回收后新 Worker 干净收尾：
    图不重跑、暂存兜底清空、答案不重复消费、报告只发一次。"""
    csrf = login_csrf(client)
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, "B02 重启项目")
    lesson = import_lesson(client, csrf, project_id, "Python 入门")
    lesson_id = lesson["lesson_id"]
    task_id = create_learn_task(client, csrf, lesson_id, "重启窗口")

    worker, wengine = _make_worker("b02-restart")
    factory = sessionmaker(wengine)
    try:
        # 第一轮回复正常消费（任务回到等待第二章）
        assert asyncio.run(worker.run_once()) == "waiting"
        assert (
            reply(client, csrf, task_id, _task_version(wengine, task_id), ANSWER_1).status_code
            == 202
        )
        assert asyncio.run(worker.run_once()) == "waiting"
        # 第二轮回复：注入清理前崩溃——图已完成但暂存残留
        assert (
            reply(client, csrf, task_id, _task_version(wengine, task_id), ANSWER_2).status_code
            == 202
        )
        crash_worker = _CrashBeforeClearWorker(
            factory=factory,
            database_url=TEST_DB_URL,
            config=WorkerConfig(worker_id="b02-restart-crash"),
        )
        assert asyncio.run(crash_worker.run_once()) == "crash"
        assert _task_status(wengine, task_id) == "RUNNING"
        assert _pending_input(wengine, task_id) == ANSWER_2  # 暂存未清（崩溃窗口）

        _expire_lease(wengine, task_id)
        summary = asyncio.run(Reclaimer(factory=factory).reclaim_once())
        assert "requeued" in summary["actions"].values()
        assert _task_status(wengine, task_id) == "RETRY_WAIT"

        # 新 Worker：图已完成 → 不重跑；兜底清暂存 → learn-report → SUCCEEDED
        assert asyncio.run(worker.run_once()) == "succeeded"
        assert _task_status(wengine, task_id) == "SUCCEEDED"
        assert _pending_input(wengine, task_id) is None
        reports = [e for e in _steps(wengine, task_id) if e.get("step_id") == "learn-report"]
        assert len(reports) == 1
        assert reports[0]["outcome"] == "completed"
        attempts = _lesson_attempts(client, csrf, lesson_id)
        assert len(attempts) == 2  # 第二轮答案只被消费一次，不重复
        assert attempts[1]["answer"] == ANSWER_2
    finally:
        wengine.dispose()


def test_b02_legacy_run_honestly_rejected(
    client: TestClient, seeded_admin: dict, engine: Engine
) -> None:
    """B02 旧图策略：已执行过的旧 run（epoch ≥ 1，w02-mock）不做未受测迁移，
    GRAPH_VERSION_UNSUPPORTED 诚实拒绝（与真实图场景分别记录）。"""
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, "B02 旧图项目")

    async def setup() -> str:
        db: Session = sessionmaker(bind=engine)()
        try:
            now = datetime.now(UTC)
            task = TaskRecord(
                id=str(uuid.uuid4()),
                owner_id=owner_id,
                project_id=project_id,
                kind="learn",
                goal="旧图遗留任务",
                status=TaskStatus.QUEUED,
                version=1,
                privacy="private",
                priority=0,
                available_at=now,
                parent_id=None,
                created_at=now,
                updated_at=now,
                material_refs=["lesson:legacy-lesson"],
            )
            await SqlTaskRepository(db).add(task)
            await SqlRunRepository(db).add(
                RunRecord(
                    id=str(uuid.uuid4()),
                    task_id=task.id,
                    graph_version="w02-mock",
                    epoch=1,  # epoch ≥ 1：已执行过，领取时不升级版本
                    lease_owner="",
                    lease_until=None,
                    attempt=1,
                    remaining_steps=None,
                    created_at=now,
                    updated_at=now,
                    active=True,
                )
            )
            db.commit()
            return task.id
        finally:
            db.close()

    task_id = asyncio.run(setup())
    worker, wengine = _make_worker("b02-legacy")
    try:
        assert asyncio.run(worker.run_once()) == "failed:GRAPH_VERSION_UNSUPPORTED"
        assert _task_status(wengine, task_id) == "FAILED"
        status_events = _events(wengine, task_id, "task.status")
        assert any(e.get("error_code") == "GRAPH_VERSION_UNSUPPORTED" for e in status_events)
    finally:
        wengine.dispose()
