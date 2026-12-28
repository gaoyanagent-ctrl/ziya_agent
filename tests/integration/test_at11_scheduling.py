"""AT11 集成测试（W11 / M11）：调度与通知真实联调。

对照 Atlas-03 AT11 操作与通过条件：
- 上海 07:00 晨报：tick 一次 → 恰好一个任务 + 一条触发记录 + next_at 推进；
- 双调度器竞争：FOR UPDATE SKIP LOCKED 行锁 + fire_key 唯一约束 → 一个任务；
- 两天停机：超过 24 小时窗口 → 记为跳过，不创建任务；
- 重复上传事件：source + event_id 去重 → 一个任务；
- 暂停计划：不产生触发；
- 渠道故障：通知独立重试，业务任务数不变，站内可见；
- 任务生命周期 → 站内消息幂等（重复同步不重复）。

真实 PostgreSQL（迁移 0009）；worker 装配走 apps.scheduler.worker.build_scheduler。
会话纪律（issue #21 教训）：with factory() as db 保证关闭，杜绝持锁。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from apps.scheduler.worker import build_scheduler
from atlas.adapters.scheduling.repository import (
    SqlScheduleRepository,
    SqlTriggerRepository,
)
from atlas.domain.scheduling import (
    MORNING_REPORT_TEMPLATE,
    Notification,
    NotificationStatus,
    SourceType,
    TriggerOutcome,
    TriggerRecord,
)
from tests.integration.conftest import ADMIN_LOGIN, ADMIN_PASSWORD

pytestmark = pytest.mark.integration

NOW = datetime(2024, 6, 3, 5, 0, tzinfo=UTC)  # 北京 6 月 3 日 13:00（固定参考时刻）


class FixedClock:
    def __init__(self, now: datetime):
        self._now = now

    def now(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        self._now = self._now + delta


def _factory(engine: Engine):
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def _admin_id(engine: Engine) -> str:
    with engine.connect() as conn:
        row = conn.execute(text("SELECT id FROM app.users WHERE login = 'admin'")).first()
    assert row is not None
    return str(row[0])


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


def _seed_schedule(
    engine: Engine,
    owner_id: str,
    project_id: str,
    *,
    next_at: datetime,
    cron_expr: str = "0 7 * * *",
    timezone: str = "Asia/Shanghai",
    enabled: bool = True,
    template: dict | None = None,
) -> str:
    schedule_id = str(uuid.uuid4())
    workflow = (template or MORNING_REPORT_TEMPLATE)["workflow"]
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app.schedules "
                "(id, owner_id, project_id, name, cron_expr, timezone, next_at, "
                " workflow_template, enabled, catchup_policy) "
                "VALUES (:id, :owner, :project, :name, :cron, :tz, :next, "
                "         CAST(:template AS jsonb), :enabled, 'catchup_latest')"
            ),
            {
                "id": schedule_id,
                "owner": owner_id,
                "project": project_id,
                "name": "晨报",
                "cron": cron_expr,
                "tz": timezone,
                "next": next_at,
                "template": json.dumps({"workflow": workflow}, ensure_ascii=False),
                "enabled": enabled,
            },
        )
    return schedule_id


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text(f"SELECT count(*) FROM app.{table}")).scalar())  # noqa: S608


def _rows(engine: Engine, sql: str, **params):
    with engine.connect() as conn:
        return [dict(row._mapping) for row in conn.execute(text(sql), params)]


def _login_csrf(client: TestClient) -> str:
    response = client.post(
        "/api/v1/sessions",
        json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "device": "test-at11"},
    )
    assert response.status_code == 200
    return response.json()["csrf_token"]


# -- AT11-1：上海 07:00 晨报触发 --


def test_at11_morning_report_fires_once(engine: Engine, seeded_admin: dict) -> None:
    """tick 一次：恰好一个任务 + 一条 created 触发 + next_at 推进到下一次。"""
    # 北京 6 月 2 日 18:00（欠账 07:00 一次，落后 11 小时，窗口内）
    now = datetime(2024, 6, 2, 10, 0, tzinfo=UTC)
    with _factory(engine)() as db:
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, "at11-晨报")
        # 欠账时刻：北京 6 月 2 日 07:00 = 6 月 1 日 23:00 UTC（落后 11 小时，窗口内）
        schedule_id = _seed_schedule(
            engine, owner_id, project_id, next_at=datetime(2024, 6, 1, 23, 0, tzinfo=UTC)
        )
        scheduler = build_scheduler(db, FixedClock(now))
        stats = asyncio.run(scheduler.tick(now))
        db.commit()

    assert stats == {
        "due": 1,
        "created": 1,
        "duplicate": 0,
        "skipped_out_of_window": 0,
        "errors": 0,
    }
    assert _count(engine, "tasks") == 1
    assert _count(engine, "triggers") == 1

    trigger = _rows(engine, "SELECT * FROM app.triggers")[0]
    assert trigger["source_id"] == schedule_id
    assert trigger["source_type"] == "schedule"
    assert trigger["fire_key"] == f"{schedule_id}:2024-06-02T07:00:00"
    assert trigger["outcome"] == TriggerOutcome.CREATED
    assert trigger["task_id"] is not None

    task = _rows(engine, "SELECT kind, goal_ref, status FROM app.tasks")[0]
    assert task["kind"] == "research"
    assert "晨报" in task["goal_ref"]
    assert task["status"] == "QUEUED"

    # next_at 推进：北京 6 月 3 日 07:00 = 6 月 2 日 23:00 UTC（晚于 now）
    schedule = _rows(engine, "SELECT next_at, enabled FROM app.schedules")[0]
    assert schedule["next_at"] == datetime(2024, 6, 2, 23, 0, tzinfo=UTC)
    assert schedule["enabled"] is True

    # 再 tick 一次：无到期项，不产生第二个任务
    with _factory(engine)() as db:
        scheduler = build_scheduler(db, FixedClock(now))
        stats2 = asyncio.run(scheduler.tick(now + timedelta(minutes=1)))
        db.commit()
    assert stats2["due"] == 0
    assert _count(engine, "tasks") == 1


# -- AT11-2：双调度器竞争 --


def test_at11_dual_scheduler_race(engine: Engine, seeded_admin: dict) -> None:
    """行锁 SKIP LOCKED：竞争者看不到被锁行；fire_key 唯一约束兜底。"""
    now = datetime(2024, 6, 2, 10, 0, tzinfo=UTC)  # 北京 18:00，欠账窗口内
    with _factory(engine)() as db_a:
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, "at11-竞争")
        schedule_id = _seed_schedule(
            engine, owner_id, project_id, next_at=datetime(2024, 6, 1, 23, 0, tzinfo=UTC)
        )
        # 调度器 A 锁定到期行（事务不提交，行锁保持）
        locked_a = asyncio.run(SqlScheduleRepository(db_a).lock_due(now))
        assert [s.schedule_id for s in locked_a] == [schedule_id]

        # 调度器 B 并发扫描：SKIP LOCKED 看不到被锁行
        with _factory(engine)() as db_b:
            locked_b = asyncio.run(SqlScheduleRepository(db_b).lock_due(now))
            assert locked_b == []

        # A 完成触发并提交
        scheduler_a = build_scheduler(db_a, FixedClock(now))
        stats_a = asyncio.run(scheduler_a.tick(now))
        db_a.commit()
        assert stats_a["created"] == 1

    # B 事务结束后重新扫描：next_at 已推进，无到期项
    with _factory(engine)() as db_b:
        scheduler_b = build_scheduler(db_b, FixedClock(now + timedelta(minutes=1)))
        stats_b = asyncio.run(scheduler_b.tick(now + timedelta(minutes=1)))
        db_b.commit()
    assert stats_b["due"] == 0
    assert _count(engine, "tasks") == 1
    assert _count(engine, "triggers") == 1

    # 唯一约束兜底：同 fire_key 重复插入 → False
    with _factory(engine)() as db_c:
        repo = SqlTriggerRepository(db_c)
        duplicate = asyncio.run(repo.insert(_trigger_record(schedule_id)))
        db_c.commit()
    assert duplicate is False
    assert _count(engine, "triggers") == 1


def _trigger_record(schedule_id: str):
    return TriggerRecord(
        trigger_id=str(uuid.uuid4()),
        source_id=schedule_id,
        source_type=SourceType.SCHEDULE,
        fire_key=f"{schedule_id}:2024-06-02T07:00:00",
        task_id=None,
        outcome=TriggerOutcome.CREATED,
        fired_at=NOW,
    )


# -- AT11-3：两天停机 → 窗口外跳过 --


def test_at11_outage_beyond_window_skips(engine: Engine, seeded_admin: dict) -> None:
    """停机超过 24 小时：记为跳过（不创建任务），next_at 推进到未来。"""
    with _factory(engine)() as db:
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, "at11-停机")
        # 欠账：北京 6 月 2 日 07:00；now 落后 1 天 6 小时 → 超过窗口
        schedule_id = _seed_schedule(
            engine, owner_id, project_id, next_at=datetime(2024, 6, 1, 23, 0, tzinfo=UTC)
        )
        scheduler = build_scheduler(db, FixedClock(NOW))
        stats = asyncio.run(scheduler.tick(NOW))
        db.commit()

    assert stats["skipped_out_of_window"] == 1
    assert stats["created"] == 0
    assert _count(engine, "tasks") == 0
    assert _count(engine, "triggers") == 1

    trigger = _rows(engine, "SELECT outcome, task_id, fire_key FROM app.triggers")[0]
    assert trigger["outcome"] == TriggerOutcome.SKIPPED_OUT_OF_WINDOW
    assert trigger["task_id"] is None
    assert trigger["fire_key"] == f"{schedule_id}:2024-06-02T07:00:00"

    # next_at 推进到 now 之后的下一次（北京 6 月 4 日 07:00 = 6 月 3 日 23:00 UTC）
    schedule = _rows(engine, "SELECT next_at FROM app.schedules")[0]
    assert schedule["next_at"] == datetime(2024, 6, 3, 23, 0, tzinfo=UTC)


def test_at11_outage_within_window_fires_latest_once(engine: Engine, seeded_admin: dict) -> None:
    """窗口内多次错过：只补最近一次（一个任务），中间欠账被推进消费。"""
    with _factory(engine)() as db:
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, "at11-补跑")
        # 每小时任务：错过 4 次（北京 07/08/09/10 点），now=北京 10:30
        schedule_id = _seed_schedule(
            engine,
            owner_id,
            project_id,
            next_at=datetime(2024, 6, 2, 23, 0, tzinfo=UTC),
            cron_expr="0 * * * *",
        )
        now = datetime(2024, 6, 3, 2, 30, tzinfo=UTC)  # 北京 10:30
        scheduler = build_scheduler(db, FixedClock(now))
        stats = asyncio.run(scheduler.tick(now))
        db.commit()

    assert stats["created"] == 1
    assert _count(engine, "tasks") == 1
    # fire_key 为最近一次欠账时刻（北京 6 月 3 日 10:00）
    trigger = _rows(engine, "SELECT fire_key FROM app.triggers")[0]
    assert trigger["fire_key"] == f"{schedule_id}:2024-06-03T10:00:00"
    # next_at 推进到下一次整点（北京 11:00 = 03:00 UTC，晚于 now）
    schedule = _rows(engine, "SELECT next_at FROM app.schedules")[0]
    assert schedule["next_at"] == datetime(2024, 6, 3, 3, 0, tzinfo=UTC)


# -- AT11-4：重复上传事件去重 --


def test_at11_duplicate_upload_events_single_task(engine: Engine, seeded_admin: dict) -> None:
    """source + event_id 去重：重复事件不创建第二个任务；不同事件各自触发。"""
    with _factory(engine)() as db:
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, "at11-上传")
        scheduler = build_scheduler(db, FixedClock(NOW))

        first = asyncio.run(
            scheduler.handle_upload_event(
                source_id="src-1",
                event_id="evt-1",
                owner_id=owner_id,
                project_id=project_id,
                goal="处理上传文件：会议纪要.pdf",
            )
        )
        second = asyncio.run(
            scheduler.handle_upload_event(
                source_id="src-1",
                event_id="evt-1",
                owner_id=owner_id,
                project_id=project_id,
                goal="处理上传文件：会议纪要.pdf",
            )
        )
        other = asyncio.run(
            scheduler.handle_upload_event(
                source_id="src-1",
                event_id="evt-2",
                owner_id=owner_id,
                project_id=project_id,
                goal="处理上传文件：报价单.xlsx",
            )
        )
        db.commit()

    assert first["outcome"] == "created"
    assert second["outcome"] == "duplicate"
    assert second["task_id"] is None
    assert other["outcome"] == "created"
    assert _count(engine, "tasks") == 2
    assert _count(engine, "triggers") == 2
    triggers = _rows(engine, "SELECT source_type, fire_key FROM app.triggers ORDER BY fire_key")
    assert all(t["source_type"] == "upload" for t in triggers)
    assert {t["fire_key"] for t in triggers} == {"src-1:evt:evt-1", "src-1:evt:evt-2"}


# -- AT11-5：暂停计划不触发 --


def test_at11_paused_schedule_never_fires(engine: Engine, seeded_admin: dict) -> None:
    """enabled=false：lock_due 过滤，欠账再多也不触发、不推进。"""
    with _factory(engine)() as db:
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, "at11-暂停")
        _seed_schedule(
            engine,
            owner_id,
            project_id,
            next_at=datetime(2024, 5, 1, 23, 0, tzinfo=UTC),
            enabled=False,
        )
        scheduler = build_scheduler(db, FixedClock(NOW))
        stats = asyncio.run(scheduler.tick(NOW))
        db.commit()

    assert stats["due"] == 0
    assert _count(engine, "tasks") == 0
    assert _count(engine, "triggers") == 0
    schedule = _rows(engine, "SELECT next_at FROM app.schedules")[0]
    assert schedule["next_at"] == datetime(2024, 5, 1, 23, 0, tzinfo=UTC)


# -- AT11-6：任务生命周期 → 站内消息（幂等） --


def _seed_task(
    engine: Engine, owner_id: str, project_id: str, status: str, goal: str = "整理本周文档"
) -> str:
    task_id = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app.tasks (id, owner_id, project_id, kind, goal_ref, status, "
                " version, privacy, priority, available_at) "
                "VALUES (:id, :owner, :project, 'research', :goal, :status, 1, 'private', 0, now())"
            ),
            {
                "id": task_id,
                "owner": owner_id,
                "project": project_id,
                "goal": goal,
                "status": status,
            },
        )
    return task_id


def test_at11_task_lifecycle_notifications_idempotent(engine: Engine, seeded_admin: dict) -> None:
    """完成/待批/失败/核查 → 各一条站内消息；重复同步不重复；任务状态不被修改。"""
    with _factory(engine)() as db:
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, "at11-消息")
        _seed_task(engine, owner_id, project_id, "SUCCEEDED", goal="已完成的任务")
        _seed_task(engine, owner_id, project_id, "WAITING_APPROVAL", goal="待审批的任务")
        _seed_task(engine, owner_id, project_id, "FAILED", goal="失败的任务")
        _seed_task(engine, owner_id, project_id, "NEEDS_REVIEW", goal="待核查的任务")
        scheduler = build_scheduler(db, FixedClock(NOW))
        created_first = asyncio.run(scheduler.sync_task_notifications(NOW))
        created_second = asyncio.run(scheduler.sync_task_notifications(NOW))
        db.commit()

    assert created_first == 4
    assert created_second == 0  # event_id 唯一约束去重
    assert _count(engine, "notifications") == 4

    kinds = {row["kind"] for row in _rows(engine, "SELECT kind FROM app.notifications")}
    assert kinds == {"task_done", "task_pending_approval", "task_failed", "task_review"}
    # 站内消息即时可见（sent），且任务状态未被通知同步修改
    statuses = {row["status"] for row in _rows(engine, "SELECT status FROM app.notifications")}
    assert statuses == {"sent"}
    task_statuses = {row["status"] for row in _rows(engine, "SELECT status FROM app.tasks")}
    assert task_statuses == {"SUCCEEDED", "WAITING_APPROVAL", "FAILED", "NEEDS_REVIEW"}

    # 事件 seq 变化后同一状态可再通知（新的生命周期事件）
    with _factory(engine)() as db:
        task_id = _rows(engine, "SELECT id FROM app.tasks WHERE goal_ref = '失败的任务'")[0]["id"]
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO app.task_events (id, task_id, seq, type, payload, trace_id) "
                    "VALUES (:id, :task, 1, 'step', '{}'::jsonb, 't')"
                ),
                {"id": str(uuid.uuid4()), "task": task_id},
            )
        scheduler = build_scheduler(db, FixedClock(NOW))
        created = asyncio.run(scheduler.sync_task_notifications(NOW))
        db.commit()
    assert created == 1  # seq 0 → 1，event_id 变化 → 新消息
    assert _count(engine, "notifications") == 5


# -- AT11-7：渠道故障独立重试（绝不重跑业务） --


# -- AT11 补测：夏令时切换 --


def test_at11_dst_gap_skipped_in_advance(engine: Engine, seeded_admin: dict) -> None:
    """纽约 2024-03-10 02:30 春季跳变缺失 → 该次跳过，next_at 直达 03-11。"""
    now = datetime(2024, 3, 10, 6, 0, tzinfo=UTC)  # 当地 01:00 EST（跳变前）
    with _factory(engine)() as db:
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, "at11-DST缺口")
        schedule_id = _seed_schedule(
            engine,
            owner_id,
            project_id,
            next_at=datetime(2024, 3, 9, 7, 30, tzinfo=UTC),
            cron_expr="30 2 * * *",
            timezone="America/New_York",
        )
        scheduler = build_scheduler(db, FixedClock(now))
        stats = asyncio.run(scheduler.tick(now))
        db.commit()

    assert stats["created"] == 1
    trigger = _rows(engine, "SELECT fire_key FROM app.triggers")[0]
    assert trigger["fire_key"] == f"{schedule_id}:2024-03-09T02:30:00"
    # 03-10 02:30 不存在 → 推进到 03-11 02:30 EDT = 06:30 UTC
    schedule = _rows(engine, "SELECT next_at FROM app.schedules")[0]
    assert schedule["next_at"] == datetime(2024, 3, 11, 6, 30, tzinfo=UTC)


def test_at11_dst_ambiguous_local_fires_once(engine: Engine, seeded_admin: dict) -> None:
    """纽约 2024-11-03 01:30 秋季回拨重复时刻 → 仅触发一次（fire_key 唯一）。"""
    # 两个 UTC 瞬间（05:30 EDT / 06:30 EST）之后扫描
    now = datetime(2024, 11, 3, 7, 0, tzinfo=UTC)
    with _factory(engine)() as db:
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, "at11-DST重复")
        schedule_id = _seed_schedule(
            engine,
            owner_id,
            project_id,
            next_at=datetime(2024, 11, 3, 5, 30, tzinfo=UTC),
            cron_expr="30 1 * * *",
            timezone="America/New_York",
        )
        scheduler = build_scheduler(db, FixedClock(now))
        stats = asyncio.run(scheduler.tick(now))
        db.commit()

    assert stats["created"] == 1
    assert _count(engine, "tasks") == 1
    trigger = _rows(engine, "SELECT fire_key FROM app.triggers")[0]
    assert trigger["fire_key"] == f"{schedule_id}:2024-11-03T01:30:00"
    # 推进到 11-04 01:30 EST = 06:30 UTC；回拨的第二次本地时刻不再触发
    schedule = _rows(engine, "SELECT next_at FROM app.schedules")[0]
    assert schedule["next_at"] == datetime(2024, 11, 4, 6, 30, tzinfo=UTC)


# -- AT11-7：渠道故障独立重试（绝不重跑业务） --


class FailingChannel:
    """测试替身：外部推送渠道故障（诚实标记：非真实渠道）。"""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, notification: Notification) -> bool:
        return False


class OkChannel(FailingChannel):
    async def send(self, notification: Notification) -> bool:
        self.sent.append(notification.event_id)
        return True


def _seed_external_notification(engine: Engine, owner_id: str, *, next_at: datetime) -> str:
    notification_id = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO app.notifications "
                "(id, owner_id, event_id, kind, title, body, channel, status, attempt, next_at) "
                "VALUES (:id, :owner, :event, 'task_done', '任务已完成', '外部推送', "
                "        'push', 'pending', 0, :next)"
            ),
            {
                "id": notification_id,
                "owner": owner_id,
                "event": f"evt-push-{notification_id[:8]}",
                "next": next_at,
            },
        )
    return notification_id


def test_at11_channel_failure_retries_independently(engine: Engine, seeded_admin: dict) -> None:
    """渠道故障 → FAILED + 退避重试；业务任务数不变；恢复后 SENT。"""
    with _factory(engine)() as db:
        owner_id = _admin_id(engine)
        _seed_project(engine, owner_id, "at11-渠道")
        _seed_external_notification(engine, owner_id, next_at=NOW)
        failing = FailingChannel()
        scheduler = build_scheduler(db, FixedClock(NOW))
        scheduler._push_channel = failing  # 注入故障渠道（测试替身）

        # 第一次投递：故障 → FAILED，attempt=1，退避 60 秒
        stats1 = asyncio.run(scheduler.retry_notifications(NOW))
        # 退避期内：不到期，不重试
        stats_mid = asyncio.run(scheduler.retry_notifications(NOW + timedelta(seconds=30)))
        # 退避到期（now+120s）：第二次尝试仍故障 → attempt=2，退避 120 秒
        stats2 = asyncio.run(scheduler.retry_notifications(NOW + timedelta(seconds=120)))
        db.commit()

    assert stats1 == {"attempted": 1, "sent": 0, "rescheduled": 1}
    assert stats_mid == {"attempted": 0, "sent": 0, "rescheduled": 0}
    assert stats2 == {"attempted": 1, "sent": 0, "rescheduled": 1}

    row = _rows(engine, "SELECT status, attempt, next_at FROM app.notifications")[0]
    assert row["status"] == NotificationStatus.FAILED
    assert row["attempt"] == 2
    assert row["next_at"] == NOW + timedelta(seconds=240)  # 120 + 120 退避

    # 渠道恢复（now+300s ≥ 240s 退避）：投递成功 → SENT
    with _factory(engine)() as db:
        ok = OkChannel()
        scheduler = build_scheduler(db, FixedClock(NOW + timedelta(seconds=300)))
        scheduler._push_channel = ok
        stats3 = asyncio.run(scheduler.retry_notifications(NOW + timedelta(seconds=300)))
        db.commit()

    assert stats3 == {"attempted": 1, "sent": 1, "rescheduled": 0}
    assert ok.sent  # 渠道收到通知
    row = _rows(engine, "SELECT status, attempt, next_at FROM app.notifications")[0]
    assert row["status"] == NotificationStatus.SENT
    assert row["attempt"] == 3
    assert row["next_at"] is None
    # 业务独立性：全程没有创建任何任务（通知重试绝不重跑业务）
    assert _count(engine, "tasks") == 0
    assert _count(engine, "triggers") == 0


# -- AT11-7b：暂停/恢复重算（服务层，固定时钟精确验证） --


def test_at11_pause_resume_recomputes_next_at(engine: Engine, seeded_admin: dict) -> None:
    """暂停不触发；恢复时从恢复时刻重算 next_at（暂停期间欠账不补跑）。"""
    from atlas.adapters.repositories import (
        SqlIdempotencyRepository,
        SqlProjectRepository,
    )
    from atlas.adapters.scheduling.repository import SqlScheduleRepository
    from atlas.application.scheduling import ScheduleService

    clock = FixedClock(NOW)
    with _factory(engine)() as db:
        owner_id = _admin_id(engine)
        project_id = _seed_project(engine, owner_id, "at11-暂停恢复")
        service = ScheduleService(
            schedules=SqlScheduleRepository(db),
            projects=SqlProjectRepository(db),
            idempotency=SqlIdempotencyRepository(db),
            clock=clock,
            db=db,
        )
        created = asyncio.run(
            service.create(
                owner_id=owner_id,
                project_id=project_id,
                name="每日晨报",
                cron_expr="0 7 * * *",
                timezone="Asia/Shanghai",
                idempotency_key=str(uuid.uuid4()),
            )
        )
        schedule_id = created["schedule_id"]
        # 创建即算出下一次：北京 6 月 4 日 07:00（now=北京 6 月 3 日 13:00）
        assert created["next_at"] == "2024-06-03T23:00:00+00:00"
        assert created["workflow_template"]["template_id"] == "morning-report"

        # 暂停：next_at 保持不变
        paused = asyncio.run(service.update(owner_id, schedule_id, enabled=False))
        assert paused["next_at"] == created["next_at"]
        assert paused["enabled"] is False

        # 时钟前进一天后恢复：从恢复时刻重算（北京 6 月 5 日 07:00）
        clock.advance(timedelta(days=1))
        resumed = asyncio.run(service.update(owner_id, schedule_id, enabled=True))
        db.commit()

    assert resumed["enabled"] is True
    assert resumed["next_at"] == "2024-06-04T23:00:00+00:00"
    # 暂停期间（6 月 3 日 07:00 的欠账）不被补跑：无触发、无任务
    assert _count(engine, "triggers") == 0
    assert _count(engine, "tasks") == 0


# -- AT11-8：API 契约（TestClient 全栈） --


def test_at11_schedules_api_contract(engine: Engine, app, client: TestClient) -> None:
    """创建（CSRF+幂等）/ 列表预览 / 暂停恢复 / 删除 / 校验失败路径。"""
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, "at11-api")
    csrf = _login_csrf(client)
    key = str(uuid.uuid4())
    body = {
        "project_id": project_id,
        "name": "每日晨报",
        "cron_expr": "0 7 * * *",
        "timezone": "Asia/Shanghai",
    }

    # 缺少 Idempotency-Key → 400
    resp = client.post("/api/v1/schedules", json=body, headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 400
    assert resp.json()["code"] == "IDEMPOTENCY_KEY_REQUIRED"

    # 缺少 CSRF → 403
    resp = client.post("/api/v1/schedules", json=body, headers={"Idempotency-Key": key})
    assert resp.status_code == 403

    # 创建成功：默认晨报模板 + 未来 3 次预览
    resp = client.post(
        "/api/v1/schedules", json=body, headers={"Idempotency-Key": key, "X-CSRF-Token": csrf}
    )
    assert resp.status_code == 201
    created = resp.json()
    schedule_id = created["schedule_id"]
    assert created["workflow_template"]["template_id"] == "morning-report"
    assert len(created["next_occurrences"]) == 3
    assert created["enabled"] is True

    # 幂等重放：同键同内容 → 同一计划
    resp = client.post(
        "/api/v1/schedules", json=body, headers={"Idempotency-Key": key, "X-CSRF-Token": csrf}
    )
    assert resp.status_code == 201
    assert resp.json()["schedule_id"] == schedule_id

    # 幂等冲突：同键不同内容 → 409
    resp = client.post(
        "/api/v1/schedules",
        json={**body, "name": "另一个名字"},
        headers={"Idempotency-Key": key, "X-CSRF-Token": csrf},
    )
    assert resp.status_code == 409
    assert resp.json()["code"] == "IDEMPOTENCY_CONFLICT"

    # 校验失败：非法 cron / 非法时区 / 项目不存在
    resp = client.post(
        "/api/v1/schedules",
        json={**body, "cron_expr": "7点"},
        headers={"Idempotency-Key": str(uuid.uuid4()), "X-CSRF-Token": csrf},
    )
    assert resp.status_code == 422
    assert resp.json()["code"] == "CRON_INVALID"

    resp = client.post(
        "/api/v1/schedules",
        json={**body, "timezone": "Not/AZone"},
        headers={"Idempotency-Key": str(uuid.uuid4()), "X-CSRF-Token": csrf},
    )
    assert resp.status_code == 422
    assert resp.json()["code"] == "TIMEZONE_INVALID"

    resp = client.post(
        "/api/v1/schedules",
        json={**body, "project_id": str(uuid.uuid4())},
        headers={"Idempotency-Key": str(uuid.uuid4()), "X-CSRF-Token": csrf},
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == "PROJECT_NOT_FOUND"

    # 列表与详情
    resp = client.get("/api/v1/schedules")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 1
    resp = client.get(f"/api/v1/schedules/{schedule_id}")
    assert resp.status_code == 200

    # 暂停 → 恢复：next_at 从恢复时刻重算（未来）
    resp = client.patch(
        f"/api/v1/schedules/{schedule_id}", json={"enabled": False}, headers={"X-CSRF-Token": csrf}
    )
    assert resp.status_code == 200
    assert resp.json()["enabled"] is False
    paused_next = resp.json()["next_at"]
    resp = client.patch(
        f"/api/v1/schedules/{schedule_id}", json={"enabled": True}, headers={"X-CSRF-Token": csrf}
    )
    assert resp.status_code == 200
    resumed_next = datetime.fromisoformat(resp.json()["next_at"])
    # 恢复重算：tz  aware 且为合理的未来时刻（服务层固定时钟测试精确验证语义）
    assert resumed_next.tzinfo is not None
    assert resumed_next > datetime(2025, 1, 1, tzinfo=UTC)
    assert datetime.fromisoformat(paused_next).tzinfo is not None

    # 删除 → 204；再查 → 404
    resp = client.delete(f"/api/v1/schedules/{schedule_id}", headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 204
    resp = client.get(f"/api/v1/schedules/{schedule_id}")
    assert resp.status_code == 404
    assert resp.json()["code"] == "SCHEDULE_NOT_FOUND"


def test_at11_notifications_api(engine: Engine, app, client: TestClient) -> None:
    """站内消息列表与已读：归属过滤、状态过滤、CSRF、404。"""
    owner_id = _admin_id(engine)
    project_id = _seed_project(engine, owner_id, "at11-消息API")
    with _factory(engine)() as db:
        _seed_task(engine, owner_id, project_id, "SUCCEEDED", goal="要通知的任务")
        scheduler = build_scheduler(db, FixedClock(NOW))
        asyncio.run(scheduler.sync_task_notifications(NOW))
        db.commit()

    csrf = _login_csrf(client)
    resp = client.get("/api/v1/notifications")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["kind"] == "task_done"
    assert items[0]["status"] == "sent"

    resp = client.get("/api/v1/notifications", params={"status": "read"})
    assert resp.status_code == 200
    assert resp.json()["items"] == []

    notification_id = items[0]["notification_id"]
    resp = client.post(
        f"/api/v1/notifications/{notification_id}/read", headers={"X-CSRF-Token": csrf}
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "read"
    assert resp.json()["read_at"] is not None

    # 状态过滤生效
    resp = client.get("/api/v1/notifications", params={"status": "read"})
    assert len(resp.json()["items"]) == 1

    # 非法状态 → 422；不存在 → 404
    resp = client.get("/api/v1/notifications", params={"status": "bogus"})
    assert resp.status_code == 422
    resp = client.post(f"/api/v1/notifications/{uuid.uuid4()}/read", headers={"X-CSRF-Token": csrf})
    assert resp.status_code == 404
    assert resp.json()["code"] == "NOTIFICATION_NOT_FOUND"
