"""AT14 集成测试（W14 / M14）：学习助手真实联调。

对照 Atlas-03 AT14 操作与通过条件：
- 导入两节 Notebook（API + 幂等）；导入不自动执行代码（恶意输出夹具零泄漏，
  沙箱销毁表零记录）；
- 第一节答错后重试：错误有反馈（附参考答案）；第二次回答覆盖正确进度且
  保留全部历史；
- 关页重启 Worker（以全新服务实例 + 新会话模拟进程重启）：恢复位置准确；
- 换设备续答（第二设备会话）：进度一致；
- 替换教材：显示差异并要求确认进度映射（答题被拦截），确认后不静默错位；
- 未获授权的代码执行次数为零（无沙箱销毁记录、无执行器调用路径）。

真实 PostgreSQL（迁移 0010）；REST 接口 + 服务层双口径。
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from atlas.adapters.clock import SystemClock
from atlas.adapters.learning.repository import SqlLessonRepository
from atlas.adapters.repositories import (
    SqlIdempotencyRepository,
    SqlProjectRepository,
)
from atlas.application.learning import LearningService
from atlas.application.task import TaskService  # noqa: F401  （口径一致性引用）
from atlas.graphs import learning as _learning_graph  # noqa: F401  （注册 w14-learn）
from atlas.graphs import registry
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "learning"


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


def import_lesson(
    client: TestClient,
    csrf: str,
    project_id: str,
    name: str,
    filename: str,
    content: str,
    key: str | None = "k-1",
):
    headers = {"X-CSRF-Token": csrf}
    if key:
        headers["Idempotency-Key"] = key
    return client.post(
        "/api/v1/lessons",
        json={
            "project_id": project_id,
            "material_name": name,
            "filename": filename,
            "content": content,
        },
        headers=headers,
    )


def answer(
    client: TestClient,
    csrf: str,
    lesson_id: str,
    chapter_id: str,
    answer_text: str,
    key: str = "a-1",
):
    return client.post(
        f"/api/v1/lessons/{lesson_id}/answers",
        json={"chapter_id": chapter_id, "answer": answer_text},
        headers={"Idempotency-Key": key, "X-CSRF-Token": csrf},
    )


def test_at14_import_two_notebooks_and_resume_flow(client: TestClient, engine: Engine):
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, "学习项目")
    csrf = login_csrf(client)

    # 1) 导入缺少幂等键 → 400
    response = import_lesson(
        client,
        csrf,
        project_id,
        "Python 入门",
        "notebook_one.ipynb",
        _read("notebook_one.ipynb"),
        key=None,
    )
    assert response.status_code == 400
    assert response.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"

    # 2) 导入两节 Notebook
    response = import_lesson(
        client, csrf, project_id, "Python 入门", "notebook_one.ipynb", _read("notebook_one.ipynb")
    )
    assert response.status_code == 201
    lesson = response.json()
    lesson_id = lesson["lesson_id"]
    assert lesson["material_rev"] == 1
    assert len(lesson["chapters"]) == 2
    assert lesson["progress"]["current_chapter_id"] == lesson["chapters"][0]["chapter_id"]

    # 幂等重放：同键同内容 → 原结果
    replay = import_lesson(
        client, csrf, project_id, "Python 入门", "notebook_one.ipynb", _read("notebook_one.ipynb")
    )
    assert replay.json()["lesson_id"] == lesson_id
    # 异内容 → 409
    conflict = import_lesson(
        client,
        csrf,
        project_id,
        "Python 入门",
        "notebook_one.ipynb",
        _read("notebook_two.ipynb"),
        key="k-1",
    )
    assert conflict.status_code == 409

    # 3) 导入不自动执行代码：恶意输出夹具零泄漏 + 沙箱销毁表零记录
    evil = import_lesson(
        client,
        csrf,
        project_id,
        "安全教材",
        "malicious.ipynb",
        _read("malicious.ipynb"),
        key="k-evil",
    )
    assert evil.status_code == 201
    assert "evil" not in evil.text
    assert "SYSTEM" not in evil.text
    with engine.connect() as conn:
        disposals = conn.execute(text("SELECT count(*) FROM app.sandbox_disposals")).scalar()
    assert disposals == 0  # 未获授权的代码执行次数为零

    # 4) 未完成章节隐藏参考答案（防抄答案）
    view = client.get(f"/api/v1/lessons/{lesson_id}", headers={"X-CSRF-Token": csrf}).json()
    assert view["chapters"][0]["reference_answer"] == ""

    # 5) 答非当前章节 → 409
    wrong_chapter = answer(client, csrf, lesson_id, view["chapters"][1]["chapter_id"], "1024")
    assert wrong_chapter.status_code == 409
    assert wrong_chapter.json()["code"] == "LESSON_NOT_CURRENT_CHAPTER"

    # 6) 第一节答错：有反馈（附参考答案），原地重试
    first_id = view["chapters"][0]["chapter_id"]
    wrong = answer(client, csrf, lesson_id, first_id, "512")
    assert wrong.status_code == 200
    body = wrong.json()
    assert body["correct"] is False
    assert "1024" in body["feedback"]
    assert body["attempt_no"] == 1

    # 7) 第二次回答覆盖正确进度且保留历史
    right = answer(client, csrf, lesson_id, first_id, "1024", key="a-2")
    assert right.status_code == 200
    body = right.json()
    assert body["correct"] is True
    assert body["attempt_no"] == 2
    progress = body["lesson"]["progress"]
    assert len(progress["attempts"]) == 2  # 历史保留
    assert progress["current_chapter_id"] == view["chapters"][1]["chapter_id"]

    # 8) 关页重启 Worker（全新服务实例 + 新会话模拟进程重启）：恢复位置准确
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    with factory() as db:
        service = LearningService(
            lessons=SqlLessonRepository(db),
            projects=SqlProjectRepository(db),
            idempotency=SqlIdempotencyRepository(db),
            clock=SystemClock(),
            db=db,
        )
        import asyncio

        resumed = asyncio.run(service.get_lesson(owner_id, lesson_id))
    assert resumed["progress"]["current_chapter_id"] == view["chapters"][1]["chapter_id"]
    assert len(resumed["progress"]["attempts"]) == 2

    # 9) 换设备续答：第二设备会话看到一致进度
    csrf2 = login_csrf(client, device="phone")
    other = client.get(f"/api/v1/lessons/{lesson_id}", headers={"X-CSRF-Token": csrf2}).json()
    assert other["progress"]["current_chapter_id"] == resumed["progress"]["current_chapter_id"]

    # 10) 学习子图已注册（Worker 挂接待落地，如实标记）
    assert "w14-learn" in registry.known_versions()


def test_at14_material_swap_requires_confirmation(client: TestClient, engine: Engine):
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, "学习项目")
    csrf = login_csrf(client)

    lesson = import_lesson(
        client, csrf, project_id, "Python 入门", "notebook_one.ipynb", _read("notebook_one.ipynb")
    ).json()
    lesson_id = lesson["lesson_id"]
    ch1 = lesson["chapters"][0]["chapter_id"]
    ch2 = lesson["chapters"][1]["chapter_id"]

    # 完成第一章，停留在第二章
    answer(client, csrf, lesson_id, ch1, "1024")

    # 替换教材：第二章改名 → 差异需确认
    swapped_text = _read("notebook_one.ipynb").replace("第二章 条件与循环", "第二章 循环与控制流")
    swap = client.post(
        f"/api/v1/lessons/{lesson_id}/material",
        json={"filename": "notebook_one.ipynb", "content": swapped_text},
        headers={"Idempotency-Key": "m-1", "X-CSRF-Token": csrf},
    )
    assert swap.status_code == 200
    body = swap.json()
    assert body["change"]["requires_confirmation"] is True
    assert len(body["change"]["changed"]) == 1
    assert body["lesson"]["status"] == "material_changed"
    assert body["lesson"]["material_rev"] == 2

    # 待确认期间答题被拦截（不静默错位）
    blocked = answer(client, csrf, lesson_id, ch2, "0 1 2", key="a-blocked")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "LESSON_MATERIAL_CHANGE_PENDING"

    # 确认映射：改名章节进度重置为未开始且显式可见
    confirm = client.post(
        f"/api/v1/lessons/{lesson_id}/confirm-mapping",
        headers={"Idempotency-Key": "c-1", "X-CSRF-Token": csrf},
    )
    assert confirm.status_code == 200
    body = confirm.json()
    assert body["lesson"]["status"] == "active"
    reset = body["reset"]
    assert len(reset) == 1  # 改名章节无映射 → 重置（记录旧章节 ID）
    assert reset[0] == ch2
    states = body["lesson"]["progress"]["chapter_states"]
    # 第一章完成状态保留
    assert states[ch1] == "completed"
    # 续学位置：改名后的第二章（第一个未完成，新章节 ID）
    current = body["lesson"]["progress"]["current_chapter_id"]
    assert current is not None and current != ch2
    assert states[current] == "not_started"

    # 无待确认变更时再确认 → 409
    again = client.post(
        f"/api/v1/lessons/{lesson_id}/confirm-mapping",
        headers={"Idempotency-Key": "c-2", "X-CSRF-Token": csrf},
    )
    assert again.status_code == 409


def test_at14_skip_and_restudy_progress(client: TestClient, engine: Engine):
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, "学习项目")
    csrf = login_csrf(client)

    lesson = import_lesson(
        client, csrf, project_id, "提示工程", "course.md", _read("course.md")
    ).json()
    lesson_id = lesson["lesson_id"]
    ch1 = lesson["chapters"][0]["chapter_id"]

    # 开放题：不自动判分，返回评分要点与不确定项
    body = answer(client, csrf, lesson_id, ch1, "因为角色设定让模型更稳定").json()
    assert body["correct"] is None
    assert "提到稳定性" in body["feedback"]
    assert body["lesson"]["progress"]["chapter_states"][ch1] == "in_progress"

    # 跳过 → 课程完成（单章节）
    skip = client.post(
        f"/api/v1/lessons/{lesson_id}/progress",
        json={"action": "skip"},
        headers={"Idempotency-Key": "p-1", "X-CSRF-Token": csrf},
    )
    assert skip.status_code == 200
    assert skip.json()["status"] == "completed"

    # 重学 → 回到进行中，历史保留
    restudy = client.post(
        f"/api/v1/lessons/{lesson_id}/progress",
        json={"action": "restudy", "chapter_id": ch1},
        headers={"Idempotency-Key": "p-2", "X-CSRF-Token": csrf},
    )
    assert restudy.status_code == 200
    progress = restudy.json()["progress"]
    assert progress["chapter_states"][ch1] == "in_progress"
    assert len(progress["attempts"]) == 1
