"""审批与操作账本路由（M05 / W05）。

GET  /api/v1/tasks/{task_id}/approvals                          审批列表（含历史）
POST /api/v1/tasks/{task_id}/approvals/{approval_id}/decision   批准/拒绝（L4 须 reauth_password）
GET  /api/v1/tasks/{task_id}/operations                         操作账本列表

对账（reconcile）为服务层能力，随 W07 接入真实下游回执后暴露 HTTP 端点（ADR-0005）。
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from apps.api.deps import RequestScope, csrf_guard, current_session, get_scope
from apps.api.errors import ApiError
from atlas.application.approval import ApprovalError, approval_view, operation_view
from atlas.application.task import TaskError
from atlas.ports.auth import SessionRecord

router = APIRouter(prefix="/api/v1/tasks", tags=["approvals"])


def _map_error(exc: ApprovalError | TaskError) -> ApiError:
    return ApiError(
        exc.status,
        exc.code,
        exc.message,
        retryable=exc.retryable,
        details=exc.details,
    )


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    # L4 审批须重新认证（Atlas-02 §M05 单次审批与重新认证）；其他级别无需
    reauth_password: str | None = None


@router.get("/{task_id}/approvals")
async def list_approvals(
    task_id: UUID,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        approvals = await scope.approvals.list_approvals(
            owner_id=record.user_id, task_id=str(task_id)
        )
    except ApprovalError as exc:
        raise _map_error(exc) from exc
    return {"items": [approval_view(a) for a in approvals]}


@router.post("/{task_id}/approvals/{approval_id}/decision", status_code=200)
async def decide_approval(
    task_id: UUID,
    approval_id: UUID,
    body: DecisionRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        approval = await scope.approvals.decide(
            owner_id=record.user_id,
            task_id=str(task_id),
            approval_id=str(approval_id),
            decision=body.decision,
            trace_id=scope.trace_id,
            reauth_password=body.reauth_password,
        )
    except (ApprovalError, TaskError) as exc:
        raise _map_error(exc) from exc
    return {"approval": approval_view(approval)}


@router.get("/{task_id}/operations")
async def list_operations(
    task_id: UUID,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        operations = await scope.approvals.list_operations(
            owner_id=record.user_id, task_id=str(task_id)
        )
    except ApprovalError as exc:
        raise _map_error(exc) from exc
    return {"items": [operation_view(o) for o in operations]}
