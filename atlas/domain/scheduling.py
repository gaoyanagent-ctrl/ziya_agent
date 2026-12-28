"""调度与通知领域契约（M11 / W11，§M11 冻结）。

配置保存 cron 五字段、IANA 时区、下一次 UTC、工作流模板、启停与错过策略。
每 15 秒扫描到期项（SCAN_INTERVAL_SECONDS），锁行并在同一事务插入唯一触发
记录、任务并更新 next_at。默认停机后仅补最近一次，超过 24 小时记为跳过
（CATCHUP_WINDOW）。夏令时缺失时间跳过，同一本地时刻重复仅触发一次
（fire_key 按本地时刻生成，触发记录唯一约束去重）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from croniter import CroniterBadCronError, croniter

# §M11 冻结口径
SCAN_INTERVAL_SECONDS = 15  # 每 15 秒扫描到期项
CATCHUP_WINDOW = timedelta(hours=24)  # 停机后仅补最近一次，超过 24 小时记为跳过
CRON_FIELD_COUNT = 5  # cron 五字段


class ScheduleError(Exception):
    """调度配置错误基类。"""

    def __init__(self, code: str, message: str, *, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class CronExpressionError(ScheduleError):
    def __init__(self, message: str):
        # 与 API 校验错误口径一致（422，对照项目名/kind 校验）
        super().__init__("CRON_INVALID", message, status=422)


def validate_cron(cron_expr: str) -> None:
    """cron 五字段校验（字段数 + croniter 解析）。"""

    fields = cron_expr.strip().split()
    if len(fields) != CRON_FIELD_COUNT:
        raise CronExpressionError(f"cron 必须为五字段（分 时 日 月 周）：{cron_expr!r}")
    try:
        croniter(cron_expr)
    except (CroniterBadCronError, ValueError, TypeError) as exc:
        raise CronExpressionError(f"cron 表达式非法：{cron_expr!r}（{exc}）") from exc


def validate_timezone(tz_name: str) -> ZoneInfo:
    """IANA 时区校验（zoneinfo）。"""

    try:
        return ZoneInfo(tz_name)
    except Exception as exc:
        raise ScheduleError("TIMEZONE_INVALID", f"IANA 时区非法：{tz_name!r}", status=422) from exc


class TriggerOutcome(StrEnum):
    CREATED = "created"  # 触发并创建任务
    SKIPPED_OUT_OF_WINDOW = "skipped_out_of_window"  # 超过 24 小时窗口，记为跳过
    SKIPPED_DISABLED = "skipped_disabled"  # 暂停后不新增


class SourceType(StrEnum):
    SCHEDULE = "schedule"
    UPLOAD = "upload"  # 确认上传后触发（首版唯一文件事件来源）


class NotificationKind(StrEnum):
    TASK_DONE = "task_done"  # 任务完成
    TASK_PENDING_APPROVAL = "task_pending_approval"  # 待批
    TASK_FAILED = "task_failed"  # 失败
    TASK_REVIEW = "task_review"  # 核查


class NotificationStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"  # 站内可见（in-app 渠道即时送达）
    FAILED = "failed"  # 渠道故障：独立重试，禁止重跑业务
    READ = "read"


class OutboxStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


def _is_dst_gap(naive_local: datetime, tz: ZoneInfo) -> bool:
    """判断本地时刻是否落在夏令时缺失区间（不存在）。

    方法：本地化 → 转 UTC → 转回本地，若裸时间不一致则该本地时刻不存在
    （例如 America/New_York 2024-03-10 02:30 春季跳变缺失）。
    """

    aware = naive_local.replace(tzinfo=tz, fold=0)
    roundtrip = aware.astimezone(UTC).astimezone(tz).replace(tzinfo=None)
    return roundtrip != naive_local


def next_occurrences(
    cron_expr: str, tz_name: str, after_utc: datetime, count: int = 1, max_skip: int = 8
) -> list[tuple[datetime, str]]:
    """计算 after_utc 之后的 count 个触发时刻 → [(utc_time, fire_key_local_iso)]。

    夏令时纪律（§M11）：
    - 缺失时间跳过：本地时刻落在 DST 缺口 → 不产生该次触发，继续下一次；
    - 同一本地时刻重复仅触发一次：秋季回拨的第二次本地时刻与第一次 fire_key
      相同（按本地时刻生成），触发记录唯一约束去重（本函数只返回 fold=0 首次）。
    """

    validate_cron(cron_expr)
    tz = validate_timezone(tz_name)
    after_local = after_utc.astimezone(tz).replace(tzinfo=None)
    cron = croniter(cron_expr, after_local)
    results: list[tuple[datetime, str]] = []
    skips = 0
    while len(results) < count and skips <= max_skip:
        naive_next = cron.get_next(datetime)
        if _is_dst_gap(naive_next, tz):
            skips += 1  # 缺失时间跳过
            continue
        aware = naive_next.replace(tzinfo=tz, fold=0)  # 重复时刻取首次
        utc_time = aware.astimezone(UTC)
        results.append((utc_time, naive_next.isoformat()))
    if len(results) < count:
        raise ScheduleError(
            "CRON_NO_OCCURRENCE", f"无法计算 {count} 次触发时刻（跳过上限 {max_skip}）"
        )
    return results


def compute_next_at(cron_expr: str, tz_name: str, after_utc: datetime) -> datetime:
    """下一次 UTC 触发时刻（创建/更新计划与触发后推进共用）。"""

    return next_occurrences(cron_expr, tz_name, after_utc, count=1)[0][0]


def missed_occurrences(
    cron_expr: str, tz_name: str, first_utc: datetime, now_utc: datetime, max_count: int = 100
) -> list[tuple[datetime, str]]:
    """区间 [first_utc, now_utc] 内的全部触发时刻（含 first_utc 本身）。

    用于停机补跑判定：first_utc 为计划欠账的触发时刻（next_at），now_utc 为当前
    扫描时刻。返回按时间升序；DST 缺失时间跳过；秋季回拨的重复本地时刻只返回
    fold=0 首次（与 fire_key 唯一约束口径一致）。
    """

    validate_cron(cron_expr)
    tz = validate_timezone(tz_name)
    first_local = first_utc.astimezone(tz).replace(tzinfo=None)
    results: list[tuple[datetime, str]] = [(first_utc, first_local.isoformat())]
    if first_utc >= now_utc:
        return results
    cron = croniter(cron_expr, first_local)
    skips = 0
    while len(results) < max_count and skips <= 8:
        naive_next = cron.get_next(datetime)
        if _is_dst_gap(naive_next, tz):
            skips += 1
            continue
        aware = naive_next.replace(tzinfo=tz, fold=0)
        utc_time = aware.astimezone(UTC)
        if utc_time > now_utc:
            break
        if utc_time <= first_utc:
            continue  # 防御：不重复计入起点
        results.append((utc_time, naive_next.isoformat()))
    return results


def fire_key_for(schedule_id: str, local_iso: str) -> str:
    """触发键 = 计划 + 本地时刻（秋季回拨重复时刻同键 → 唯一约束仅触发一次）。"""

    return f"{schedule_id}:{local_iso}"


def upload_fire_key(source_id: str, event_id: str) -> str:
    """上传事件触发键 = 来源 + event_id（文件事件按来源和 event_id 去重）。"""

    return f"{source_id}:evt:{event_id}"


@dataclass
class Schedule:
    """调度计划（app.schedules，迁移 0009；Atlas-02 §5：cron、timezone、next_at、enabled）。"""

    schedule_id: str
    owner_id: str
    project_id: str
    name: str
    cron_expr: str
    timezone: str  # IANA
    next_at: datetime  # UTC
    workflow_template: dict = field(default_factory=dict)
    enabled: bool = True
    catchup_policy: str = "catchup_latest"  # 默认仅补最近一次；skip = 错过即跳过
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class TriggerRecord:
    """触发记录（app.triggers；source_id + fire_key 唯一——每个触发键只有一个任务）。"""

    trigger_id: str
    source_id: str
    source_type: SourceType
    fire_key: str
    task_id: str | None
    outcome: TriggerOutcome
    fired_at: datetime


@dataclass
class Notification:
    """站内消息（app.notifications；任务完成/待批/失败/核查进入站内消息）。"""

    notification_id: str
    owner_id: str
    event_id: str  # 事件去重键（task_id:seq:type 或 upload 事件）
    kind: NotificationKind
    title: str
    body: str
    channel: str = "inapp"
    status: NotificationStatus = NotificationStatus.PENDING
    attempt: int = 0
    next_at: datetime | None = None  # 重试时刻（独立重试，禁止重跑业务）
    read_at: datetime | None = None
    created_at: datetime | None = None


@dataclass
class OutboxRecord:
    """Outbox（app.outbox；event_id + channel 唯一——外部推送可选，只含通用提醒）。"""

    outbox_id: str
    event_id: str
    channel: str
    payload: dict
    status: OutboxStatus = OutboxStatus.PENDING
    attempt: int = 0
    next_at: datetime | None = None
    created_at: datetime | None = None


# 晨报模板（W11 交付物：晨报模板；E01 晨报旅程消费同一模板）
# 任务 kind 仅支持 chat/research/knowledge/build/learn（Atlas-02 §3），
# 晨报语义经 goal 表达，sections 为前端渲染元数据，不进入任务契约。
MORNING_REPORT_TEMPLATE: dict = {
    "template_id": "morning-report",
    "name": "晨报",
    "cron_expr": "0 7 * * *",
    "timezone": "Asia/Shanghai",
    "workflow": {
        "kind": "research",
        "goal": "生成今日晨报，依次覆盖：昨日完成、待办与日程、待审批、知识更新",
    },
    "sections": ["昨日完成", "待办与日程", "待审批", "知识更新"],
    "catchup_policy": "catchup_latest",
}
