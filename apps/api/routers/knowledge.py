"""知识与记忆路由（M06 / W06，Atlas-02 §6）。

POST /api/v1/knowledge/search            检索（私密查询词只走请求体，不进 URL）
GET  /api/v1/sources/{id}                引用详情（鉴权）
GET  /api/v1/memories                    记忆列表（state 筛选）
PATCH /api/v1/memories/{id}              确认/更正/撤销（If-Match 版本；返回新 ETag）
DELETE /api/v1/memories/{id}             删除（If-Match；返回保留范围说明）
POST /api/v1/knowledge/notes             笔记草稿（确认前零写入）
POST /api/v1/knowledge/notes/confirm     确认创建收件箱条目（Idempotency-Key 必需）

受限段落纪律（§M06）：restricted 命中只返回引用与标题（正文遮蔽），
模型上下文由服务层 model_context 唯一出口构造（processing_allowed 过滤 + ≤6 段）。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from apps.api.deps import RequestScope, csrf_guard, current_session, get_scope
from apps.api.errors import ApiError
from atlas.adapters.models import SourceRow
from atlas.adapters.repositories import SqlIdempotencyRepository
from atlas.application.project import ProjectError
from atlas.application.task import IDEMPOTENCY_RETENTION, request_hash
from atlas.domain.knowledge import (
    CitationError,
    InvalidMemoryTransitionError,
    KnowledgeError,
    KnowledgeHit,
    MemoryRecord,
)
from atlas.ports.auth import SessionRecord
from atlas.ports.task import IdempotencyRecord

router = APIRouter(tags=["knowledge"])

ROUTE_NOTE_CONFIRM = "POST /knowledge/notes/confirm"
_MASKED_EXCERPT = "［受限段落：正文未展示（仅向有权用户展示引用定位）］"


def _map_error(exc: Exception) -> ApiError:
    if isinstance(exc, KnowledgeError):
        return ApiError(exc.status, exc.code, exc.message, retryable=exc.retryable)
    if isinstance(exc, InvalidMemoryTransitionError):
        return ApiError(409, "MEMORY_TRANSITION_INVALID", str(exc))
    if isinstance(exc, CitationError):
        return ApiError(400, "CITATION_INVALID", str(exc))
    if isinstance(exc, ProjectError):
        return ApiError(exc.status, exc.code, exc.message)
    raise exc


def _hit_view(hit: KnowledgeHit, *, masked: bool) -> dict:
    return {
        "doc_id": hit.doc_id,
        "rev": hit.rev,
        "block": hit.block,
        "title": hit.title,
        "excerpt": _MASKED_EXCERPT if masked else hit.excerpt,
        "citation": hit.citation,
        "processing_allowed": hit.processing_allowed,
    }


def _memory_view(record: MemoryRecord) -> dict:
    return {
        "memory_id": record.memory_id,
        "project_id": record.project_id,
        "state": str(record.state),
        "content": record.content,
        "source_ref": record.source_ref,
        "confidence_basis": record.confidence_basis,
        "supersedes_id": record.supersedes_id,
        "expires_at": record.expires_at.isoformat() if record.expires_at else None,
        "version": record.version,
        "created_at": record.created_at.isoformat() if record.created_at else None,
        "updated_at": record.updated_at.isoformat() if record.updated_at else None,
    }


async def _check_project(scope: RequestScope, owner_id: str, project_id: str) -> None:
    """先核验当前访问权（§6）：项目不存在或不可见 → 404。"""

    try:
        await scope.projects.get(owner_id, project_id)
    except ProjectError as exc:
        raise _map_error(exc) from exc


async def _check_memory_ownership(
    scope: RequestScope, record: SessionRecord, memory_id: str
) -> MemoryRecord:
    memory = await scope.knowledge.get_memory(memory_id)
    if memory is None or memory.owner_id != record.user_id:
        raise ApiError(404, "MEMORY_NOT_FOUND", f"记忆不存在：{memory_id}")
    return memory


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    query: str


@router.post("/api/v1/knowledge/search")
async def knowledge_search(
    body: SearchRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    await _check_project(scope, record.user_id, body.project_id)
    try:
        outcome = await scope.knowledge.search(project_id=body.project_id, query=body.query)
    except Exception as exc:
        raise _map_error(exc) from exc
    return {
        "query": outcome.query,
        "project_id": outcome.project_id,
        "items": [_hit_view(hit, masked=False) for hit in outcome.allowed_hits],
        "restricted": [_hit_view(hit, masked=True) for hit in outcome.restricted],
        "memories": [_memory_view(mem) for mem in outcome.recalled_memories],
        "model_context_preview": scope.knowledge.model_context(outcome)[:2000],
    }


@router.get("/api/v1/sources/{source_id}")
async def get_source(
    source_id: str,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    """引用详情（鉴权）：来源定位、版本、段落与摘录引用。"""

    try:
        source_uuid = uuid.UUID(source_id)
    except ValueError:
        raise ApiError(404, "SOURCE_NOT_FOUND", f"来源不存在：{source_id}") from None
    result = scope.db.execute(
        select(SourceRow).where(
            SourceRow.id == source_uuid, SourceRow.owner_id == uuid.UUID(record.user_id)
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        raise ApiError(404, "SOURCE_NOT_FOUND", f"来源不存在：{source_id}")
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "task_id": row.task_id,
        "locator": row.locator,
        "rev": row.rev,
        "block": row.block,
        "excerpt_ref": row.excerpt_ref,
        "created_at": row.created_at.isoformat(),
    }


@router.get("/api/v1/memories")
async def list_memories(
    project_id: str,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
    state: str | None = Query(default=None, pattern="^(proposed|confirmed|revoked|superseded)$"),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    await _check_project(scope, record.user_id, project_id)
    try:
        records = await scope.knowledge.list_memories(project_id, state=state, limit=limit)
    except Exception as exc:
        raise _map_error(exc) from exc
    return {"items": [_memory_view(rec) for rec in records], "next_cursor": None}


class MemoryActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["confirm", "correct", "revoke"]
    content: str | None = None
    source_ref: str | None = None
    confidence_basis: str | None = None
    expires_at: datetime | None = None


def _parse_if_match(if_match: str | None) -> int:
    if not if_match or not if_match.strip().lstrip("-").isdigit():
        raise ApiError(400, "INVALID_IF_MATCH", "If-Match 必须是记忆版本号")
    return int(if_match.strip())


@router.patch("/api/v1/memories/{memory_id}")
async def update_memory(
    memory_id: str,
    body: MemoryActionRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> dict:
    expected_version = _parse_if_match(if_match)
    memory = await _check_memory_ownership(scope, record, memory_id)
    if memory.version != expected_version:
        raise ApiError(409, "VERSION_CONFLICT", f"版本冲突：当前版本 {memory.version}")
    try:
        if body.action == "confirm":
            updated = await scope.knowledge.confirm_memory(memory_id)
        elif body.action == "revoke":
            updated = await scope.knowledge.revoke_memory(memory_id)
        else:
            if not body.content or not body.content.strip():
                raise ApiError(400, "MEMORY_CONTENT_EMPTY", "更正必须提供 content")
            updated = await scope.knowledge.correct_memory(
                memory_id,
                content=body.content,
                source_ref=body.source_ref,
                confidence_basis=body.confidence_basis,
                expires_at=body.expires_at,
            )
    except Exception as exc:
        raise _map_error(exc) from exc
    scope.db.commit()
    response: dict = {"memory": _memory_view(updated), "retention": None}
    if body.action == "revoke":
        response["note"] = "撤销生效：内容立即排除召回，派生缓存已清除"
    return response


@router.delete("/api/v1/memories/{memory_id}")
async def delete_memory(
    memory_id: str,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> dict:
    expected_version = _parse_if_match(if_match)
    memory = await _check_memory_ownership(scope, record, memory_id)
    if memory.version != expected_version:
        raise ApiError(409, "VERSION_CONFLICT", f"版本冲突：当前版本 {memory.version}")
    try:
        retention = await scope.knowledge.delete_memory(memory_id)
    except Exception as exc:
        raise _map_error(exc) from exc
    scope.db.commit()
    return {
        "deleted": True,
        "memory_id": memory_id,
        "retention": {
            "checkpoints": retention.checkpoints,
            "backup_expiry": retention.backup_expiry,
            "original_material": retention.original_material,
        },
    }


class NoteDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    title: str
    body: str
    tags: list[str] = []


@router.post("/api/v1/knowledge/notes")
async def create_note_draft(
    body: NoteDraftRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    """草稿展示来源、标题、正文和标签；确认前零写入（§M06）。"""

    try:
        draft = scope.knowledge.create_draft(
            source=body.source, title=body.title, body=body.body, tags=tuple(body.tags)
        )
    except Exception as exc:
        raise _map_error(exc) from exc
    return {
        "draft_id": draft.draft_id,
        "source": draft.source,
        "title": draft.title,
        "body": draft.body,
        "tags": list(draft.tags),
        "written": False,
    }


class NoteConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_id: str


@router.post("/api/v1/knowledge/notes/confirm", status_code=200)
async def confirm_note(
    body: NoteConfirmRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    """客户确认后创建收件箱条目（rag=false、inbox=true）；幂等键必需（§6）。"""

    if not idempotency_key or not idempotency_key.strip():
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "确认笔记必须携带 Idempotency-Key 头")
    idempotency = SqlIdempotencyRepository(scope.db)
    digest = request_hash({"draft_id": body.draft_id})
    existing = await idempotency.get(record.user_id, ROUTE_NOTE_CONFIRM, idempotency_key.strip())
    if existing is not None:
        if existing.request_hash == digest:
            return existing.response  # 相同键与内容重放原结果
        raise ApiError(409, "IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容")
    try:
        receipt = await scope.knowledge.confirm_note(body.draft_id)
    except Exception as exc:
        scope.db.rollback()
        raise _map_error(exc) from exc
    response = {
        "doc_id": receipt.doc_id,
        "rev": receipt.rev,
        "rag": receipt.rag,
        "inbox": receipt.inbox,
    }
    idem_record = IdempotencyRecord(
        owner_id=record.user_id,
        route=ROUTE_NOTE_CONFIRM,
        key=idempotency_key.strip(),
        request_hash=digest,
        status_code=200,
        response=response,
        expires_at=datetime.now(UTC) + IDEMPOTENCY_RETENTION,
    )
    inserted = await idempotency.insert(idem_record)
    if not inserted:
        scope.db.rollback()
        existing = await idempotency.get(
            record.user_id, ROUTE_NOTE_CONFIRM, idempotency_key.strip()
        )
        if existing is not None and existing.request_hash == digest:
            return existing.response
        raise ApiError(409, "IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容")
    scope.db.commit()
    return response
