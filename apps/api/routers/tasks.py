"""任务路由（M02 / 契约 Atlas-02 §6）。

POST   /api/v1/tasks               创建任务（必须 Idempotency-Key）
GET    /api/v1/tasks               分页列表（cursor/limit；status、project_id 筛选）
GET    /api/v1/tasks/{id}          任务快照（ETag=版本）
POST   /api/v1/tasks/{id}/commands 命令（必须 If-Match；非法转换 409）
GET    /api/v1/tasks/{id}/events   SSE 事件流（after / Last-Event-ID；15 秒心跳）
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from apps.api.deps import RequestScope, csrf_guard, current_session, get_scope
from apps.api.errors import ApiError
from atlas.application.task import (
    MAX_ACTIVE_SECONDS,
    MAX_GOAL_LENGTH,
    MAX_LIMIT,
    MAX_STEPS_LIMIT,
    TaskError,
)
from atlas.domain.task import TERMINAL_STATUSES, TaskCommand, TaskStatus
from atlas.ports.auth import SessionRecord
from atlas.ports.task import TaskEventRecord

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])

# SSE 参数（契约：15 秒心跳；代理超时必须长于心跳，见部署节）
HEARTBEAT_SECONDS = 15
POLL_INTERVAL_SECONDS = 1.0
MAX_STREAM_SECONDS = 1800  # 服务端流上限，防止连接泄漏；W13 压测后调整


class TaskLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_steps: int | None = Field(default=None, ge=1, le=MAX_STEPS_LIMIT)
    active_seconds: int | None = Field(default=None, ge=1, le=MAX_ACTIVE_SECONDS)


class CreateTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str | None = None
    kind: Literal["chat", "research", "knowledge", "build", "learn"]
    goal: str = Field(min_length=1, max_length=MAX_GOAL_LENGTH)
    privacy: Literal["private", "public"] = "private"
    # 以下字段 W02 接受并校验，但不持久化：消费方分别为 W04/W07/W10（ADR-0002）
    model_mode: Literal["private", "commercial"] = "private"
    requested_scopes: list[str] = Field(default_factory=list)
    attachment_ids: list[str] = Field(default_factory=list)
    material_refs: list[str] = Field(default_factory=list)
    limits: TaskLimits | None = None
    priority: int = Field(default=0, ge=0, le=100)
    conversation_id: str | None = None

    @model_validator(mode="after")
    def _check_kind_rules(self):
        if self.kind == "build" and not self.project_id:
            raise ValueError("build 任务必须指定 project_id")
        if self.kind == "learn" and not self.material_refs:
            raise ValueError("learn 任务必须提供 material_refs")
        return self


class CommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["pause", "resume", "cancel", "reply", "reconcile", "rerun"]
    resolution: Literal["succeeded", "not_executed"] | None = None
    evidence: str = Field(default="", max_length=4000)
    # A02 修复：Atlas-02 §6 命令可附 input_ref（回复内容）或核查证据；
    # 旧实现缺失该字段导致前端 reply 请求被 extra_forbidden 拒绝。
    input_ref: str = Field(default="", max_length=4000)
    # B01 修复：核查命令绑定目标操作（op_key）逐笔进行；存在多笔待核查操作时必填。
    op_key: str = Field(default="", max_length=200)


def _map_task_error(exc: TaskError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message, retryable=exc.retryable, details=exc.details)


def _parse_etag(header: str) -> int:
    value = header.strip()
    if value.startswith("W/"):
        value = value[2:]
    value = value.strip('"')
    if not value.isdigit():
        raise ApiError(400, "INVALID_IF_MATCH", "If-Match 必须是任务版本号")
    return int(value)


def format_sse(event: TaskEventRecord) -> str:
    data = json.dumps(event.payload, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event.seq}\nevent: {event.type}\ndata: {data}\n\n"


@router.post("", status_code=202)
async def create_task(
    body: CreateTaskRequest,
    response: Response,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    if not idempotency_key or not idempotency_key.strip():
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "创建任务必须携带 Idempotency-Key 头")
    try:
        result = await scope.tasks.create_task(
            owner_id=record.user_id,
            body=body.model_dump(),
            idempotency_key=idempotency_key.strip(),
            trace_id=scope.trace_id,
        )
    except TaskError as exc:
        raise _map_task_error(exc) from exc
    response.headers["ETag"] = f'"{result.response["version"]}"'
    return result.response


@router.get("")
async def list_tasks(
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
    project_id: str | None = None,
    status: TaskStatus | None = None,
    cursor: str | None = None,
    limit: int = Query(default=20, ge=1, le=MAX_LIMIT),
) -> dict:
    try:
        items, next_cursor = await scope.tasks.list_records(
            record.user_id,
            project_id=project_id,
            status=status,
            cursor=cursor,
            limit=limit,
        )
    except TaskError as exc:
        raise _map_task_error(exc) from exc
    return {
        "items": [scope.tasks.snapshot(item) for item in items],
        "next_cursor": next_cursor,
    }


@router.get("/{task_id}")
async def get_task(
    task_id: UUID,
    response: Response,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        task = await scope.tasks.get_record(record.user_id, str(task_id))
    except TaskError as exc:
        raise _map_task_error(exc) from exc
    response.headers["ETag"] = f'"{task.version}"'
    return scope.tasks.snapshot(task)


@router.get("/{task_id}/conversation")
async def get_conversation(
    task_id: UUID,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    """W19：对话谱系查询（用户/助手消息对，按创建时间排序）。"""
    try:
        return await scope.tasks.get_conversation(record.user_id, str(task_id))
    except TaskError as exc:
        raise _map_task_error(exc) from exc


@router.post("/{task_id}/commands", status_code=202)
async def apply_command(
    task_id: UUID,
    body: CommandRequest,
    response: Response,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> dict:
    if if_match is None or not if_match.strip():
        raise ApiError(400, "IF_MATCH_REQUIRED", "命令必须携带 If-Match 版本头")
    try:
        result = await scope.tasks.apply_command(
            owner_id=record.user_id,
            task_id=str(task_id),
            command=TaskCommand(body.action),
            expected_version=_parse_etag(if_match),
            trace_id=scope.trace_id,
            resolution=body.resolution,
            evidence=body.evidence,
            input_ref=body.input_ref,
            op_key=body.op_key,
        )
    except TaskError as exc:
        raise _map_task_error(exc) from exc
    response.headers["ETag"] = f'"{result.response["version"]}"'
    return result.response


@router.get("/{task_id}/events")
async def stream_task_events(
    task_id: UUID,
    request: Request,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
    after: int | None = Query(default=None, ge=0),
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    service = scope.tasks
    owner_id = record.user_id
    tid = str(task_id)
    try:
        await service.get_record(owner_id, tid)  # 归属校验；不存在则 404
    except TaskError as exc:
        raise _map_task_error(exc) from exc

    cursor = after if after is not None else 0
    if last_event_id:
        try:
            header_cursor = int(last_event_id)
        except ValueError:
            raise ApiError(400, "INVALID_CURSOR", "Last-Event-ID 必须是整数") from None
        cursor = max(cursor, header_cursor)

    async def event_stream():
        last = cursor
        idle_until = time.monotonic() + HEARTBEAT_SECONDS
        deadline = time.monotonic() + MAX_STREAM_SECONDS
        while time.monotonic() < deadline:
            events = await service.fetch_events_after(tid, last)
            for event in events:
                last = event.seq
                yield format_sse(event)
                idle_until = time.monotonic() + HEARTBEAT_SECONDS
            try:
                current = await service.get_record(owner_id, tid)
            except TaskError:
                break  # 任务已不可见：关闭流
            if current.status in TERMINAL_STATUSES and not events:
                break  # 终态且事件已送完：关闭流
            if time.monotonic() >= idle_until:
                yield ": heartbeat\n\n"
                idle_until = time.monotonic() + HEARTBEAT_SECONDS
            await asyncio.sleep(POLL_INTERVAL_SECONDS)

    headers = {
        "Cache-Control": "no-store",
        "X-Accel-Buffering": "no",  # 代理不缓冲（部署节要求）
        "Connection": "keep-alive",
    }
    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=headers)
