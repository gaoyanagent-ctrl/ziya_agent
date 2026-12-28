"""W11 单元测试：调度领域契约（M11 冻结口径）。

覆盖：cron 五字段与 IANA 时区校验、上海 07:00 晨报时刻、DST 缺失跳过、
DST 重复时刻仅一次（fire_key 口径）、24 小时补跑窗口、missed_occurrences、
触发键生成与晨报模板结构。纯领域计算，不依赖数据库。
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from atlas.application.task import KINDS
from atlas.domain.scheduling import (
    CATCHUP_WINDOW,
    MORNING_REPORT_TEMPLATE,
    SCAN_INTERVAL_SECONDS,
    NotificationKind,
    NotificationStatus,
    ScheduleError,
    SourceType,
    TriggerOutcome,
    compute_next_at,
    fire_key_for,
    missed_occurrences,
    next_occurrences,
    upload_fire_key,
    validate_cron,
    validate_timezone,
)


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


# -- cron 与时区校验 --


def test_validate_cron_accepts_five_fields():
    validate_cron("0 7 * * *")
    validate_cron("*/15 9-18 * * 1-5")


def test_validate_cron_rejects_wrong_field_count():
    with pytest.raises(ScheduleError) as exc_info:
        validate_cron("0 7 * *")
    assert exc_info.value.code == "CRON_INVALID"
    with pytest.raises(ScheduleError):
        validate_cron("0 7 * * * *")


def test_validate_cron_rejects_garbage():
    with pytest.raises(ScheduleError) as exc_info:
        validate_cron("每天七点")
    assert exc_info.value.code == "CRON_INVALID"


def test_validate_timezone_ok_and_invalid():
    assert validate_timezone("Asia/Shanghai") is not None
    with pytest.raises(ScheduleError) as exc_info:
        validate_timezone("Not/AZone")
    assert exc_info.value.code == "TIMEZONE_INVALID"


# -- 上海 07:00 晨报时刻 --


def test_morning_report_shanghai_seven():
    """Asia/Shanghai 07:00（UTC+8 无夏令时）→ 前一日 23:00 UTC。"""
    after = _utc(2024, 6, 1, 0, 0)
    utc_time, local_iso = next_occurrences("0 7 * * *", "Asia/Shanghai", after)[0]
    assert local_iso == "2024-06-02T07:00:00"
    assert utc_time == _utc(2024, 6, 1, 23, 0)


def test_compute_next_at_before_and_after():
    after = _utc(2024, 5, 31, 22, 0)
    assert compute_next_at("0 7 * * *", "Asia/Shanghai", after) == _utc(2024, 5, 31, 23, 0)


def test_next_occurrences_count_three():
    after = _utc(2024, 6, 1, 0, 0)
    occurrences = next_occurrences("0 7 * * *", "Asia/Shanghai", after, count=3)
    assert [local for _, local in occurrences] == [
        "2024-06-02T07:00:00",
        "2024-06-03T07:00:00",
        "2024-06-04T07:00:00",
    ]


# -- DST 纪律 --


def test_dst_gap_skipped():
    """America/New_York 2024-03-10 02:30 春季跳变缺失 → 跳过该次，落到 03-11。"""
    after = _utc(2024, 3, 9, 8, 0)
    occurrences = next_occurrences("30 2 * * *", "America/New_York", after, count=1)
    utc_time, local_iso = occurrences[0]
    assert local_iso == "2024-03-11T02:30:00"
    assert utc_time == _utc(2024, 3, 11, 6, 30)


def test_dst_ambiguous_local_time_single_fire_key():
    """2024-11-03 01:30 秋季回拨出现两次：fire_key 按本地时刻生成，两次同键。"""
    after = _utc(2024, 11, 2, 12, 0)
    occurrences = next_occurrences("30 1 * * *", "America/New_York", after, count=1)
    utc_time, local_iso = occurrences[0]
    assert local_iso == "2024-11-03T01:30:00"
    assert utc_time == _utc(2024, 11, 3, 5, 30)
    second_utc = _utc(2024, 11, 3, 6, 30)
    back = second_utc.astimezone(validate_timezone("America/New_York")).replace(tzinfo=None)
    assert back.isoformat() == local_iso
    assert fire_key_for("s1", local_iso) == fire_key_for("s1", back.isoformat())


# -- 触发键与补跑窗口 --


def test_fire_key_formats():
    assert fire_key_for("sched-1", "2024-06-02T07:00:00") == "sched-1:2024-06-02T07:00:00"
    assert upload_fire_key("src-1", "evt-9") == "src-1:evt:evt-9"


def test_catchup_window_and_scan_interval():
    assert CATCHUP_WINDOW.total_seconds() == 24 * 3600
    assert SCAN_INTERVAL_SECONDS == 15


def test_missed_occurrences_multi_and_single():
    first = _utc(2024, 6, 1, 23, 0)
    now = _utc(2024, 6, 3, 5, 0)
    missed = missed_occurrences("0 7 * * *", "Asia/Shanghai", first, now)
    assert [local for _, local in missed] == ["2024-06-02T07:00:00", "2024-06-03T07:00:00"]
    assert missed_occurrences("0 7 * * *", "Asia/Shanghai", first, first) == [
        (first, "2024-06-02T07:00:00")
    ]


def test_missed_occurrences_out_of_window_detected():
    """两天停机：missed 含多个时刻且跨度超过 24 小时窗口。"""
    first = _utc(2024, 6, 1, 23, 0)
    now = _utc(2024, 6, 3, 23, 30)
    missed = missed_occurrences("0 7 * * *", "Asia/Shanghai", first, now)
    assert len(missed) == 3
    assert now - first > CATCHUP_WINDOW


# -- 枚举与模板 --


def test_enum_values():
    assert TriggerOutcome.CREATED == "created"
    assert TriggerOutcome.SKIPPED_OUT_OF_WINDOW == "skipped_out_of_window"
    assert SourceType.SCHEDULE == "schedule"
    assert SourceType.UPLOAD == "upload"
    assert NotificationKind.TASK_DONE == "task_done"
    assert NotificationKind.TASK_PENDING_APPROVAL == "task_pending_approval"
    assert NotificationKind.TASK_FAILED == "task_failed"
    assert NotificationKind.TASK_REVIEW == "task_review"
    assert NotificationStatus.PENDING == "pending"
    assert NotificationStatus.SENT == "sent"
    assert NotificationStatus.FAILED == "failed"
    assert NotificationStatus.READ == "read"


def test_morning_report_template_structure():
    template = MORNING_REPORT_TEMPLATE
    assert template["cron_expr"] == "0 7 * * *"
    assert template["timezone"] == "Asia/Shanghai"
    workflow = template["workflow"]
    assert workflow["kind"] in KINDS
    assert 1 <= len(workflow["goal"]) <= 16000
    assert template["sections"] == ["昨日完成", "待办与日程", "待审批", "知识更新"]
    assert template["catchup_policy"] == "catchup_latest"
    validate_cron(template["cron_expr"])
    validate_timezone(template["timezone"])
