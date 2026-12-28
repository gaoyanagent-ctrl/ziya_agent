"""学习助手路由（M14 / W14 契约）。

POST  /api/v1/lessons                 导入材料（CSRF + 必须 Idempotency-Key）
GET   /api/v1/lessons                 课程列表（可按 project_id 过滤）
GET   /api/v1/lessons/{id}            课程进度（续学位置；未完成章节隐藏参考答案）
POST  /api/v1/lessons/{id}/answers    提交答案（客观题判分 / 开放题评分要点）
POST  /api/v1/lessons/{id}/progress   进度动作（skip / restudy / complete）
POST  /api/v1/lessons/{id}/material   材料换版（显示差异，待确认映射）
POST  /api/v1/lessons/{id}/confirm-mapping 确认进度映射

口径说明（ADR-0014）：对话式课程输入统一经任务入口（kind=learn）属图编排
挂接范围；本组 REST 接口承担材料管理与进度收口，服务层同一实现。
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict

from apps.api.deps import RequestScope, csrf_guard, current_session, get_scope
from apps.api.errors import ApiError
from atlas.domain.learning import LearningError
from atlas.ports.auth import SessionRecord

router = APIRouter(prefix="/api/v1/lessons", tags=["lessons"])


class ImportLessonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    material_name: str
    filename: str
    content: str


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chapter_id: str
    answer: str


class ProgressRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["skip", "restudy", "complete"]
    chapter_id: str | None = None


class ReplaceMaterialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str
    content: str


def _map_error(exc: LearningError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message)


def _require_idempotency(key: str | None) -> str:
    if not key or not key.strip():
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "该操作必须携带 Idempotency-Key 头")
    return key.strip()


@router.post("", status_code=201)
async def import_lesson(
    body: ImportLessonRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    try:
        return await scope.lessons.import_material(
            owner_id=record.user_id,
            project_id=body.project_id,
            material_name=body.material_name,
            filename=body.filename,
            text=body.content,
            idempotency_key=_require_idempotency(idempotency_key),
        )
    except LearningError as exc:
        raise _map_error(exc) from exc


@router.get("")
async def list_lessons(
    project_id: str | None = None,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        return await scope.lessons.list_for_owner(record.user_id, project_id)
    except LearningError as exc:
        raise _map_error(exc) from exc


@router.get("/{lesson_id}")
async def get_lesson(
    lesson_id: str,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        return await scope.lessons.get_lesson(record.user_id, lesson_id)
    except LearningError as exc:
        raise _map_error(exc) from exc


@router.post("/{lesson_id}/answers")
async def submit_answer(
    lesson_id: str,
    body: AnswerRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    try:
        return await scope.lessons.submit_answer(
            owner_id=record.user_id,
            lesson_id=lesson_id,
            chapter_id=body.chapter_id,
            answer=body.answer,
            idempotency_key=_require_idempotency(idempotency_key),
        )
    except LearningError as exc:
        raise _map_error(exc) from exc


@router.post("/{lesson_id}/progress")
async def progress_action(
    lesson_id: str,
    body: ProgressRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    try:
        return await scope.lessons.progress_action(
            owner_id=record.user_id,
            lesson_id=lesson_id,
            action=body.action,
            chapter_id=body.chapter_id,
            idempotency_key=_require_idempotency(idempotency_key),
        )
    except LearningError as exc:
        raise _map_error(exc) from exc


@router.post("/{lesson_id}/material")
async def replace_material(
    lesson_id: str,
    body: ReplaceMaterialRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    try:
        return await scope.lessons.replace_material(
            owner_id=record.user_id,
            lesson_id=lesson_id,
            filename=body.filename,
            text=body.content,
            idempotency_key=_require_idempotency(idempotency_key),
        )
    except LearningError as exc:
        raise _map_error(exc) from exc


@router.post("/{lesson_id}/confirm-mapping")
async def confirm_mapping(
    lesson_id: str,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    try:
        return await scope.lessons.confirm_mapping(
            owner_id=record.user_id,
            lesson_id=lesson_id,
            idempotency_key=_require_idempotency(idempotency_key),
        )
    except LearningError as exc:
        raise _map_error(exc) from exc
