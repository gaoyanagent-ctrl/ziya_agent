"""单元测试：任务领域状态机（W02 交付物：状态机参数化测试）。

覆盖 Atlas-02 §3.1 状态转换表：合法/非法命令转换、内部转换、
可用动作一致性，以及幂等摘要与分页游标的纯函数行为。
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from atlas.application.task import decode_cursor, encode_cursor, request_hash
from atlas.domain.task import (
    TERMINAL_STATUSES,
    TaskCommand,
    TaskStatus,
    allowed_actions,
    command_transition,
    internal_transition,
)

ALL_STATUSES = list(TaskStatus)


@pytest.mark.parametrize(
    ("status", "command", "resolution", "expected"),
    [
        # pause：仅 RUNNING
        (TaskStatus.RUNNING, TaskCommand.PAUSE, None, TaskStatus.PAUSING),
        (TaskStatus.QUEUED, TaskCommand.PAUSE, None, None),
        (TaskStatus.PAUSED, TaskCommand.PAUSE, None, None),
        (TaskStatus.WAITING_INPUT, TaskCommand.PAUSE, None, None),
        # resume：PAUSED / WAITING_INPUT
        (TaskStatus.PAUSED, TaskCommand.RESUME, None, TaskStatus.QUEUED),
        (TaskStatus.WAITING_INPUT, TaskCommand.RESUME, None, TaskStatus.QUEUED),
        (TaskStatus.RUNNING, TaskCommand.RESUME, None, None),
        (TaskStatus.QUEUED, TaskCommand.RESUME, None, None),
        (TaskStatus.SUCCEEDED, TaskCommand.RESUME, None, None),
        # cancel：空闲直达终态，在途进入 CANCELLING；核查与终态不允许
        (TaskStatus.QUEUED, TaskCommand.CANCEL, None, TaskStatus.CANCELLED),
        (TaskStatus.PAUSED, TaskCommand.CANCEL, None, TaskStatus.CANCELLED),
        (TaskStatus.RETRY_WAIT, TaskCommand.CANCEL, None, TaskStatus.CANCELLED),
        (TaskStatus.WAITING_APPROVAL, TaskCommand.CANCEL, None, TaskStatus.CANCELLED),
        (TaskStatus.WAITING_INPUT, TaskCommand.CANCEL, None, TaskStatus.CANCELLED),
        (TaskStatus.RUNNING, TaskCommand.CANCEL, None, TaskStatus.CANCELLING),
        (TaskStatus.PAUSING, TaskCommand.CANCEL, None, TaskStatus.CANCELLING),
        (TaskStatus.CANCELLING, TaskCommand.CANCEL, None, TaskStatus.CANCELLING),
        (TaskStatus.NEEDS_REVIEW, TaskCommand.CANCEL, None, None),
        (TaskStatus.SUCCEEDED, TaskCommand.CANCEL, None, None),
        (TaskStatus.FAILED, TaskCommand.CANCEL, None, None),
        (TaskStatus.CANCELLED, TaskCommand.CANCEL, None, None),
        # reply：仅 WAITING_INPUT
        (TaskStatus.WAITING_INPUT, TaskCommand.REPLY, None, TaskStatus.QUEUED),
        (TaskStatus.QUEUED, TaskCommand.REPLY, None, None),
        (TaskStatus.PAUSED, TaskCommand.REPLY, None, None),
        # reconcile：仅 NEEDS_REVIEW
        (TaskStatus.NEEDS_REVIEW, TaskCommand.RECONCILE, "succeeded", TaskStatus.QUEUED),
        (
            TaskStatus.NEEDS_REVIEW,
            TaskCommand.RECONCILE,
            "not_executed",
            TaskStatus.CANCELLED,
        ),
        # A01 修复：RECONCILE 必须显式给出结论；缺结论时不再自动排队
        (TaskStatus.NEEDS_REVIEW, TaskCommand.RECONCILE, None, None),
        (TaskStatus.RUNNING, TaskCommand.RECONCILE, None, None),
        # rerun：仅终态（ADR-0002 冻结）
        (TaskStatus.SUCCEEDED, TaskCommand.RERUN, None, TaskStatus.SUCCEEDED),
        (TaskStatus.FAILED, TaskCommand.RERUN, None, TaskStatus.FAILED),
        (TaskStatus.CANCELLED, TaskCommand.RERUN, None, TaskStatus.CANCELLED),
        (TaskStatus.QUEUED, TaskCommand.RERUN, None, None),
        (TaskStatus.RUNNING, TaskCommand.RERUN, None, None),
        (TaskStatus.NEEDS_REVIEW, TaskCommand.RERUN, None, None),
    ],
)
def test_command_transitions(status, command, resolution, expected):
    assert command_transition(status, command, resolution) == expected


@pytest.mark.parametrize(
    ("status", "trigger", "expected"),
    [
        (TaskStatus.QUEUED, "acquire", TaskStatus.RUNNING),
        (TaskStatus.RETRY_WAIT, "acquire", TaskStatus.RUNNING),
        (TaskStatus.RUNNING, "acquire", None),
        (TaskStatus.PAUSED, "acquire", None),
        (TaskStatus.PAUSING, "checkpoint_saved", TaskStatus.PAUSED),
        (TaskStatus.RUNNING, "waiting_approval", TaskStatus.WAITING_APPROVAL),
        (TaskStatus.RUNNING, "waiting_input", TaskStatus.WAITING_INPUT),
        (TaskStatus.WAITING_APPROVAL, "approved", TaskStatus.QUEUED),
        (TaskStatus.WAITING_APPROVAL, "rejected", TaskStatus.CANCELLED),
        (TaskStatus.RUNNING, "retry", TaskStatus.RETRY_WAIT),
        (TaskStatus.RUNNING, "unknown_effect", TaskStatus.NEEDS_REVIEW),
        (TaskStatus.PAUSING, "unknown_effect", TaskStatus.NEEDS_REVIEW),
        (TaskStatus.CANCELLING, "unknown_effect", TaskStatus.NEEDS_REVIEW),
        (TaskStatus.CANCELLING, "inflight_processed", TaskStatus.CANCELLED),
        (TaskStatus.RUNNING, "validated", TaskStatus.SUCCEEDED),
        (TaskStatus.RUNNING, "unrecoverable", TaskStatus.FAILED),
        (TaskStatus.PAUSING, "unrecoverable", TaskStatus.FAILED),
        (TaskStatus.RETRY_WAIT, "unrecoverable", TaskStatus.FAILED),
        (TaskStatus.QUEUED, "validated", None),
        (TaskStatus.PAUSED, "unrecoverable", None),
        (TaskStatus.SUCCEEDED, "validated", None),
    ],
)
def test_internal_transitions(status, trigger, expected):
    assert internal_transition(status, trigger) == expected


def test_terminal_set_matches_design():
    assert {
        TaskStatus.SUCCEEDED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    } == TERMINAL_STATUSES


@pytest.mark.parametrize("status", ALL_STATUSES)
def test_allowed_actions_rerun_rule_consistent(status):
    actions = allowed_actions(status)
    assert ("rerun" in actions) == (status in TERMINAL_STATUSES)
    assert all(isinstance(action, str) for action in actions)


def test_allowed_actions_known_states():
    assert allowed_actions(TaskStatus.RUNNING) == ["pause", "cancel"]
    assert allowed_actions(TaskStatus.PAUSED) == ["resume", "cancel"]
    assert allowed_actions(TaskStatus.NEEDS_REVIEW) == ["reconcile"]
    assert allowed_actions(TaskStatus.PAUSING) == []
    assert allowed_actions(TaskStatus.CANCELLING) == []
    assert allowed_actions(TaskStatus.SUCCEEDED) == ["rerun"]


def test_request_hash_stable_and_content_sensitive():
    first = {"kind": "chat", "goal": "g", "priority": 0}
    reordered = {"goal": "g", "priority": 0, "kind": "chat"}
    changed = {"kind": "chat", "goal": "g2", "priority": 0}
    assert request_hash(first) == request_hash(reordered)  # 键序不影响
    assert request_hash(first) != request_hash(changed)  # 内容差异必须反映


def test_cursor_roundtrip_and_invalid():
    moment = datetime(2026, 12, 27, 12, 0, 0, tzinfo=UTC)
    cursor = encode_cursor(moment, "abc-123")
    decoded_time, decoded_id = decode_cursor(cursor)
    assert decoded_time == moment
    assert decoded_id == "abc-123"

    with pytest.raises(Exception) as exc_info:
        decode_cursor("not-a-valid-cursor!!!")
    assert getattr(exc_info.value, "code", None) == "INVALID_CURSOR"
