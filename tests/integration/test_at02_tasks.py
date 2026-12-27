"""集成测试：AT02 任务与事件（幂等、409、事件补取、版本冲突、终态）。

场景来源：Atlas-03 AT02 操作与通过条件。
诚实标记：执行转换由 W02 模拟 Worker 入口驱动（模拟执行，非真实 LangGraph）；
SSE 以 TestClient 流式读取模拟客户端；真实租约/检查点为 W03。
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from atlas.adapters.clock import SystemClock
from atlas.adapters.repositories import (
    SqlIdempotencyRepository,
    SqlProjectRepository,
    SqlRunRepository,
    SqlTaskEventRepository,
    SqlTaskRepository,
)
from atlas.application.task import TaskService
from atlas.domain.task import TaskStatus
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD

pytestmark = pytest.mark.integration


def make_service(engine: Engine) -> TaskService:
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    return TaskService(
        tasks=SqlTaskRepository(db),
        events=SqlTaskEventRepository(db),
        idempotency=SqlIdempotencyRepository(db),
        projects=SqlProjectRepository(db),
        runs=SqlRunRepository(db),
        clock=SystemClock(),
        db=db,
    )


def admin_owner_id(engine: Engine) -> str:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT id FROM app.users WHERE login = :login"),
            {"login": ADMIN_LOGIN},
        ).scalar()
    return str(row)


def login_csrf(client: TestClient, device: str = "test") -> str:
    response = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": device},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


def create_task(client: TestClient, csrf: str, key: str, goal: str = "整理本周文档"):
    return client.post(
        "/api/v1/tasks",
        json={"kind": "research", "goal": goal},
        headers={"Idempotency-Key": key, "X-CSRF-Token": csrf},
    )


def send_command(client: TestClient, csrf: str, task_id: str, action: str, version: int, **extra):
    return client.post(
        f"/api/v1/tasks/{task_id}/commands",
        json={"action": action, **extra},
        headers={"If-Match": f'"{version}"', "X-CSRF-Token": csrf},
    )


def read_sse(client: TestClient, url: str, max_frames: int | None = None):
    """读取 SSE 帧；达到 max_frames 即断开（模拟客户端离开）。"""
    frames = []
    with client.stream("GET", url) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        current_id = None
        current_type = None
        for line in response.iter_lines():
            if line.startswith("id: "):
                current_id = int(line[4:])
            elif line.startswith("event: "):
                current_type = line[7:]
            elif line.startswith("data: "):
                frames.append((current_id, current_type))
                if max_frames is not None and len(frames) >= max_frames:
                    break
    return frames


def test_at02_concurrent_same_key_creates_one_task(client, app, engine):
    key = "at02-concurrent-key"
    body = {"kind": "research", "goal": "并发幂等验证"}

    def post_one(_index: int):
        with TestClient(app) as thread_client:
            login = thread_client.post(
                "/api/v1/sessions",
                json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": "concurrent"},
            )
            assert login.status_code == 200
            csrf = login.json()["csrf_token"]
            return thread_client.post(
                "/api/v1/tasks", json=body, headers={"Idempotency-Key": key, "X-CSRF-Token": csrf}
            )

    with ThreadPoolExecutor(max_workers=20) as pool:
        responses = list(pool.map(post_one, range(20)))

    # 通过条件：只创建 1 个任务
    assert {r.status_code for r in responses} == {202}
    ids = {r.json()["id"] for r in responses}
    assert len(ids) == 1
    with engine.connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM app.tasks")).scalar()
    assert count == 1

    # 相同键与内容重放原结果
    replay = create_task(client, login_csrf(client), key=key, goal="并发幂等验证")
    assert replay.status_code == 202
    assert replay.json()["id"] == ids.pop()

    # 通过条件：异内容复用该键 409
    conflict = create_task(client, login_csrf(client), key=key, goal="完全不同的内容")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"


def test_at02_event_stream_reconnect_with_old_cursor(client, app, engine):
    csrf = login_csrf(client)
    created = create_task(client, csrf, key="at02-events")
    assert created.status_code == 202
    task_id = created.json()["id"]
    owner = admin_owner_id(engine)
    service = make_service(engine)

    # 首连：读到首条事件（task.created）后断开
    first = read_sse(client, f"/api/v1/tasks/{task_id}/events", max_frames=1)
    assert first == [(1, "task.created")]

    # 断开后产生 5 条事件：领取 + 两组步骤事件
    asyncio.run(service.mock_acquire(owner_id=owner, task_id=task_id, trace_id="t"))
    for index in (1, 2):
        extra = {"step_id": f"step-{index}"}
        asyncio.run(
            service.emit_step_event(
                owner_id=owner,
                task_id=task_id,
                event_type="step.started",
                trace_id="t",
                extra=extra,
            )
        )
        asyncio.run(
            service.emit_step_event(
                owner_id=owner,
                task_id=task_id,
                event_type="step.finished",
                trace_id="t",
                extra=extra,
            )
        )
    # 通过条件：旧游标重连后按序补取 5 条且无重复
    frames = read_sse(client, f"/api/v1/tasks/{task_id}/events?after=1", max_frames=5)
    seqs = [seq for seq, _ in frames]
    types = [event_type for _, event_type in frames]
    assert seqs == [2, 3, 4, 5, 6]
    assert types == [
        "task.status",
        "step.started",
        "step.finished",
        "step.started",
        "step.finished",
    ]


def test_at02_stale_version_pause_rejected(client, app, engine):
    csrf = login_csrf(client)
    task_id = create_task(client, csrf, key="at02-version").json()["id"]
    owner = admin_owner_id(engine)
    service = make_service(engine)
    asyncio.run(service.mock_acquire(owner_id=owner, task_id=task_id))  # 版本 1 → 2，RUNNING

    # 通过条件：过期版本暂停 409
    stale = send_command(client, csrf, task_id, "pause", 1)
    assert stale.status_code == 409
    assert stale.json()["code"] == "VERSION_CONFLICT"

    fresh = send_command(client, csrf, task_id, "pause", 2)
    assert fresh.status_code == 202
    assert fresh.json()["status"] == "PAUSING"
    assert fresh.headers["ETag"] == '"3"'


def test_at02_terminal_task_rejects_continue(client, app, engine):
    csrf = login_csrf(client)
    task_id = create_task(client, csrf, key="at02-terminal").json()["id"]
    owner = admin_owner_id(engine)
    service = make_service(engine)
    asyncio.run(service.mock_acquire(owner_id=owner, task_id=task_id))
    asyncio.run(
        service.mock_complete(owner_id=owner, task_id=task_id, outcome=TaskStatus.SUCCEEDED)
    )

    snapshot = client.get(f"/api/v1/tasks/{task_id}").json()
    assert snapshot["status"] == "SUCCEEDED"
    assert snapshot["available_actions"] == ["rerun"]

    # 通过条件：终态不可继续
    resume = send_command(client, csrf, task_id, "resume", snapshot["version"])
    assert resume.status_code == 409
    assert resume.json()["code"] == "TASK_STATE_CONFLICT"

    # 终态任务：事件流送完 task.finished 后关闭，顺序无重复
    frames = read_sse(client, f"/api/v1/tasks/{task_id}/events")
    assert frames[-1][1] == "task.finished"
    seqs = [seq for seq, _ in frames]
    assert seqs == sorted(set(seqs))
    assert len(seqs) == len(set(seqs))


def test_at02_rerun_creates_linked_task(client, app, engine):
    csrf = login_csrf(client)
    task_id = create_task(client, csrf, key="at02-rerun").json()["id"]
    owner = admin_owner_id(engine)
    service = make_service(engine)
    asyncio.run(service.mock_acquire(owner_id=owner, task_id=task_id))
    asyncio.run(
        service.mock_complete(owner_id=owner, task_id=task_id, outcome=TaskStatus.SUCCEEDED)
    )
    snapshot = client.get(f"/api/v1/tasks/{task_id}").json()

    rerun = send_command(client, csrf, task_id, "rerun", snapshot["version"])
    assert rerun.status_code == 202
    new_id = rerun.json()["id"]
    assert new_id != task_id

    child = client.get(f"/api/v1/tasks/{new_id}").json()
    assert child["parent_id"] == task_id
    assert child["status"] == "QUEUED"

    # 原任务版本不因重跑改变
    original = client.get(f"/api/v1/tasks/{task_id}").json()
    assert original["version"] == snapshot["version"]


def test_at02_list_pagination_and_filters(client, app):
    csrf = login_csrf(client)
    ids = []
    for index in range(5):
        response = create_task(client, csrf, key=f"at02-list-{index}", goal=f"任务{index}")
        assert response.status_code == 202
        ids.append(response.json()["id"])

    page1 = client.get("/api/v1/tasks", params={"limit": 2}).json()
    assert len(page1["items"]) == 2
    assert page1["next_cursor"]
    page2 = client.get("/api/v1/tasks", params={"limit": 2, "cursor": page1["next_cursor"]}).json()
    assert len(page2["items"]) == 2
    assert page2["next_cursor"]
    page3 = client.get("/api/v1/tasks", params={"limit": 2, "cursor": page2["next_cursor"]}).json()
    assert len(page3["items"]) == 1
    assert page3["next_cursor"] is None

    seen = [item["id"] for item in page1["items"] + page2["items"] + page3["items"]]
    assert len(set(seen)) == 5
    assert set(ids) <= set(seen)

    filtered = client.get("/api/v1/tasks", params={"status": "QUEUED", "limit": 100}).json()
    assert len(filtered["items"]) == 5

    # limit 超上限：422
    assert client.get("/api/v1/tasks", params={"limit": 101}).status_code == 422


def test_at02_contract_guards(client, app):
    csrf = login_csrf(client)

    # 缺 Idempotency-Key：400
    no_key = client.post(
        "/api/v1/tasks",
        json={"kind": "chat", "goal": "g"},
        headers={"X-CSRF-Token": csrf},
    )
    assert no_key.status_code == 400
    assert no_key.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"

    task_id = create_task(client, csrf, key="at02-guards").json()["id"]

    # 缺 If-Match：400
    no_match = client.post(
        f"/api/v1/tasks/{task_id}/commands",
        json={"action": "cancel"},
        headers={"X-CSRF-Token": csrf},
    )
    assert no_match.status_code == 400
    assert no_match.json()["code"] == "IF_MATCH_REQUIRED"

    # learn 缺材料引用 / build 缺项目：422
    learn = client.post(
        "/api/v1/tasks",
        json={"kind": "learn", "goal": "学习材料"},
        headers={"Idempotency-Key": "k-learn", "X-CSRF-Token": csrf},
    )
    assert learn.status_code == 422
    build = client.post(
        "/api/v1/tasks",
        json={"kind": "build", "goal": "构建项目"},
        headers={"Idempotency-Key": "k-build", "X-CSRF-Token": csrf},
    )
    assert build.status_code == 422

    # 匿名访问：401
    anonymous = TestClient(app)
    assert anonymous.get("/api/v1/tasks").status_code == 401
    assert (
        anonymous.post(
            "/api/v1/tasks",
            json={"kind": "chat", "goal": "g"},
            headers={"Idempotency-Key": "x"},
        ).status_code
        == 401
    )
