"""学习助手应用服务（M14 / W14，§M14 冻结口径）。

职责：
- 材料导入（md/ipynb → 章节课节；material_rev 版本控制；幂等创建）；
- 答题（客观题参考答案判分；开放题评分要点；历史只增不减；第二次回答
  覆盖正确进度但保留历史）；
- 进度管理（跳过 / 重学 / 完成确认）；
- 材料换版（显示差异 + 确认进度映射，绝不静默错位）；
- 续学（get 即返回精确续学位置：当前章节 + 历史）。

诚实标记：等待输入时释放租约与 Worker 恢复属图编排挂接范围（w14-learn
子图已注册，主图 kind=learn 分派与 Worker 消费待落地，见问题清单）。
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.orm import Session

from atlas.adapters.learning.materials import parse_material
from atlas.application.task import (
    IDEMPOTENCY_RETENTION,
    request_hash,
)
from atlas.domain.learning import (
    COMPLETED,
    IN_PROGRESS,
    NOT_STARTED,
    SCHEMA_VERSION,
    SKIPPED,
    AttemptRecord,
    Chapter,
    LearningError,
    LessonStatus,
    build_change,
    grade_answer,
    material_fingerprint,
)
from atlas.ports.auth import Clock
from atlas.ports.learning import LessonRecord, LessonRepositoryPort
from atlas.ports.task import (
    IdempotencyRecord,
    IdempotencyRepository,
    ProjectRepository,
)

logger = logging.getLogger(__name__)

ROUTE_IMPORT_LESSON = "POST /lessons"
ROUTE_ANSWER = "POST /lessons/{id}/answers"
ROUTE_PROGRESS = "POST /lessons/{id}/progress"
ROUTE_REPLACE_MATERIAL = "POST /lessons/{id}/material"
ROUTE_CONFIRM_MAPPING = "POST /lessons/{id}/confirm-mapping"

MAX_MATERIAL_NAME_LENGTH = 100
MAX_MATERIAL_BYTES = 2 * 1024 * 1024  # 2 MiB 材料上限


def _now_iso(clock: Clock) -> str:
    return clock.now().isoformat()


class LearningService:
    """课程导入、答题判分、进度管理与换版映射（API 与 worker 共用）。"""

    def __init__(
        self,
        *,
        lessons: LessonRepositoryPort,
        projects: ProjectRepository,
        idempotency: IdempotencyRepository,
        clock: Clock,
        db: Session,
    ):
        self._lessons = lessons
        self._projects = projects
        self._idempotency = idempotency
        self._clock = clock
        self._db = db

    # -- 校验 --

    def _validate(self, material_name: str, filename: str, text: str) -> None:
        name = (material_name or "").strip()
        if not name or len(name) > MAX_MATERIAL_NAME_LENGTH:
            raise LearningError(
                "VALIDATION_ERROR",
                f"material_name 须为 1–{MAX_MATERIAL_NAME_LENGTH} 字符",
                422,
            )
        if not filename.endswith((".md", ".ipynb")):
            raise LearningError("MATERIAL_UNSUPPORTED", "材料仅支持 .md 与 .ipynb", 422)
        if len(text.encode("utf-8")) > MAX_MATERIAL_BYTES:
            raise LearningError("MATERIAL_TOO_LARGE", "材料超过 2 MiB 上限", 422)

    async def _ensure_project(self, owner_id: str, project_id: str) -> None:
        project = await self._projects.get_for_owner(project_id, owner_id)
        if project is None:
            raise LearningError("PROJECT_NOT_FOUND", "项目不存在或不可见", 404)

    # -- 视图 --

    @staticmethod
    def _fresh_progress(chapters: list[Chapter]) -> dict:
        return {
            "schema_version": SCHEMA_VERSION,
            "current_chapter_id": chapters[0].chapter_id if chapters else None,
            "chapter_states": {chapter.chapter_id: NOT_STARTED for chapter in chapters},
            "attempts": [],
        }

    def _to_dict(self, lesson: LessonRecord, *, hide_answers: bool = False) -> dict:
        chapters = [Chapter.from_dict(item) for item in lesson.chapters]
        views = []
        for chapter in chapters:
            view = chapter.to_dict()
            if hide_answers:
                state = lesson.progress.get("chapter_states", {}).get(chapter.chapter_id)
                if state not in (COMPLETED, SKIPPED):
                    # 未完成的章节不展示参考答案（避免抄答案；评分要点保留）
                    view["reference_answer"] = ""
            views.append(view)
        return {
            "lesson_id": lesson.lesson_id,
            "project_id": lesson.project_id,
            "material_name": lesson.material_name,
            "material_rev": lesson.material_rev,
            "fingerprint": lesson.fingerprint,
            "status": lesson.status,
            "chapters": views,
            "progress": lesson.progress,
            "created_at": lesson.created_at,
            "updated_at": lesson.updated_at,
        }

    async def _load(self, owner_id: str, lesson_id: str) -> LessonRecord:
        lesson = await self._lessons.get(lesson_id)
        if lesson is None or lesson.owner_id != owner_id:
            raise LearningError("LESSON_NOT_FOUND", "课程不存在或不可见", 404)
        return lesson

    async def _store_idempotent(
        self,
        *,
        owner_id: str,
        route: str,
        key: str,
        digest_input: dict,
        response: dict,
        status_code: int,
        commit_fn,
    ) -> dict:
        digest = request_hash(digest_input)
        existing = await self._idempotency.get(owner_id, route, key)
        if existing is not None:
            if existing.request_hash == digest:
                return existing.response
            raise LearningError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", 409)
        response = await commit_fn()
        inserted = await self._idempotency.insert(
            IdempotencyRecord(
                owner_id=owner_id,
                route=route,
                key=key,
                request_hash=digest,
                status_code=status_code,
                response=response,
                expires_at=self._clock.now() + IDEMPOTENCY_RETENTION,
            )
        )
        if not inserted:
            self._db.rollback()
            existing = await self._idempotency.get(owner_id, route, key)
            if existing is not None and existing.request_hash == digest:
                return existing.response
            raise LearningError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", 409)
        self._db.commit()
        return response

    # -- 命令 --

    async def import_material(
        self,
        *,
        owner_id: str,
        project_id: str,
        material_name: str,
        filename: str,
        text: str,
        idempotency_key: str,
    ) -> dict:
        material_name = material_name.strip()
        self._validate(material_name, filename, text)
        await self._ensure_project(owner_id, project_id)
        chapters = parse_material(filename, text)
        fingerprint = material_fingerprint(text)

        async def commit() -> dict:
            rev = await self._lessons.latest_rev(owner_id, material_name) + 1
            lesson = LessonRecord(
                lesson_id=str(uuid.uuid4()),
                owner_id=owner_id,
                project_id=project_id,
                material_name=material_name,
                material_rev=rev,
                fingerprint=fingerprint,
                chapters=[chapter.to_dict() for chapter in chapters],
                status=LessonStatus.ACTIVE,
                progress=self._fresh_progress(chapters),
            )
            saved = await self._lessons.add(lesson)
            return self._to_dict(saved)

        return await self._store_idempotent(
            owner_id=owner_id,
            route=ROUTE_IMPORT_LESSON,
            key=idempotency_key,
            digest_input={
                "project_id": project_id,
                "material_name": material_name,
                "filename": filename,
                "fingerprint": fingerprint,
            },
            response={},
            status_code=201,
            commit_fn=commit,
        )

    async def submit_answer(
        self,
        *,
        owner_id: str,
        lesson_id: str,
        chapter_id: str,
        answer: str,
        idempotency_key: str,
    ) -> dict:
        lesson = await self._load(owner_id, lesson_id)
        if lesson.status == LessonStatus.MATERIAL_CHANGED:
            raise LearningError(
                "LESSON_MATERIAL_CHANGE_PENDING",
                "材料已换版，请先查看差异并确认进度映射",
                409,
            )
        chapters = [Chapter.from_dict(item) for item in lesson.chapters]
        by_id = {chapter.chapter_id: chapter for chapter in chapters}
        chapter = by_id.get(chapter_id)
        if chapter is None:
            raise LearningError("LESSON_CHAPTER_NOT_FOUND", "章节不存在", 404)
        progress = dict(lesson.progress)
        current = progress.get("current_chapter_id")
        if chapter_id != current:
            raise LearningError(
                "LESSON_NOT_CURRENT_CHAPTER",
                f"只能回答当前章节（续学位置：{current}）",
                409,
            )
        attempts = list(progress.get("attempts", []))

        async def commit() -> dict:
            correct, feedback = grade_answer(chapter, answer)
            record = AttemptRecord(
                attempt_no=len(attempts) + 1,
                chapter_id=chapter_id,
                answer=answer,
                correct=correct,
                feedback=feedback,
                at=_now_iso(self._clock),
            )
            attempts.append(record.to_dict())
            states = dict(progress.get("chapter_states", {}))
            if correct is True:
                states[chapter_id] = COMPLETED
            elif correct is None:
                # 开放题：记录作答与评分要点；章节保持进行中，由进度动作收口
                states[chapter_id] = IN_PROGRESS
            else:
                states[chapter_id] = IN_PROGRESS  # 答错：原地重试
            # 第二次回答覆盖正确进度：答对即推进；历史保留（attempts 只增）
            next_current = current
            status = lesson.status
            if correct is True:
                order = [item.chapter_id for item in chapters]
                index = order.index(chapter_id)
                if index + 1 < len(order):
                    next_current = order[index + 1]
                    states.setdefault(next_current, NOT_STARTED)
                else:
                    next_current = None
                    status = LessonStatus.COMPLETED
            new_progress = {
                "schema_version": SCHEMA_VERSION,
                "current_chapter_id": next_current,
                "chapter_states": states,
                "attempts": attempts,
            }
            updated = LessonRecord(
                lesson_id=lesson.lesson_id,
                owner_id=lesson.owner_id,
                project_id=lesson.project_id,
                material_name=lesson.material_name,
                material_rev=lesson.material_rev,
                fingerprint=lesson.fingerprint,
                chapters=lesson.chapters,
                status=status,
                progress=new_progress,
            )
            saved = await self._lessons.update(updated)
            return {
                "correct": correct,
                "feedback": feedback,
                "attempt_no": record.attempt_no,
                "lesson": self._to_dict(saved),
            }

        return await self._store_idempotent(
            owner_id=owner_id,
            route=ROUTE_ANSWER.format(id=lesson_id),
            key=idempotency_key,
            digest_input={"lesson_id": lesson_id, "chapter_id": chapter_id, "answer": answer},
            response={},
            status_code=200,
            commit_fn=commit,
        )

    async def progress_action(
        self,
        *,
        owner_id: str,
        lesson_id: str,
        action: str,
        chapter_id: str | None,
        idempotency_key: str,
    ) -> dict:
        if action not in ("skip", "restudy", "complete"):
            raise LearningError("VALIDATION_ERROR", "action 仅支持 skip / restudy / complete", 422)
        lesson = await self._load(owner_id, lesson_id)
        chapters = [Chapter.from_dict(item) for item in lesson.chapters]
        order = [chapter.chapter_id for chapter in chapters]
        progress = dict(lesson.progress)
        states = dict(progress.get("chapter_states", {}))
        current = progress.get("current_chapter_id")

        async def commit() -> dict:
            status = lesson.status
            if action == "skip":
                if current is None:
                    raise LearningError("LESSON_COMPLETED", "课程已完成，无可跳过章节", 409)
                states[current] = SKIPPED
                index = order.index(current)
                if index + 1 < len(order):
                    next_current = order[index + 1]
                    states.setdefault(next_current, NOT_STARTED)
                else:
                    next_current = None
                    status = LessonStatus.COMPLETED
            elif action == "complete":
                if current is None:
                    raise LearningError("LESSON_COMPLETED", "课程已完成", 409)
                states[current] = COMPLETED
                index = order.index(current)
                if index + 1 < len(order):
                    next_current = order[index + 1]
                    states.setdefault(next_current, NOT_STARTED)
                else:
                    next_current = None
                    status = LessonStatus.COMPLETED
            else:  # restudy：重学指定或当前章节（历史保留）
                target = chapter_id or current
                if target is None or target not in states:
                    raise LearningError("LESSON_CHAPTER_NOT_FOUND", "章节不存在", 404)
                states[target] = IN_PROGRESS
                next_current = target
            new_progress = {
                "schema_version": SCHEMA_VERSION,
                "current_chapter_id": next_current,
                "chapter_states": states,
                "attempts": list(progress.get("attempts", [])),
            }
            updated = LessonRecord(
                lesson_id=lesson.lesson_id,
                owner_id=lesson.owner_id,
                project_id=lesson.project_id,
                material_name=lesson.material_name,
                material_rev=lesson.material_rev,
                fingerprint=lesson.fingerprint,
                chapters=lesson.chapters,
                status=status,
                progress=new_progress,
            )
            saved = await self._lessons.update(updated)
            return self._to_dict(saved)

        return await self._store_idempotent(
            owner_id=owner_id,
            route=ROUTE_PROGRESS.format(id=lesson_id),
            key=idempotency_key,
            digest_input={"lesson_id": lesson_id, "action": action, "chapter_id": chapter_id},
            response={},
            status_code=200,
            commit_fn=commit,
        )

    async def replace_material(
        self,
        *,
        owner_id: str,
        lesson_id: str,
        filename: str,
        text: str,
        idempotency_key: str,
    ) -> dict:
        """材料换版：解析新章节 → 计算差异 → 课程进入待确认状态（不静默）。"""
        lesson = await self._load(owner_id, lesson_id)
        if not filename.endswith((".md", ".ipynb")):
            raise LearningError("MATERIAL_UNSUPPORTED", "材料仅支持 .md 与 .ipynb", 422)
        new_chapters = parse_material(filename, text)
        old_chapters = [Chapter.from_dict(item) for item in lesson.chapters]
        change = build_change(old_chapters, new_chapters)
        fingerprint = material_fingerprint(text)

        async def commit() -> dict:
            progress = dict(lesson.progress)
            progress["pending_change"] = change.to_dict()
            updated = LessonRecord(
                lesson_id=lesson.lesson_id,
                owner_id=lesson.owner_id,
                project_id=lesson.project_id,
                material_name=lesson.material_name,
                material_rev=lesson.material_rev + 1,
                fingerprint=fingerprint,
                chapters=[chapter.to_dict() for chapter in new_chapters],
                status=LessonStatus.MATERIAL_CHANGED,
                progress=progress,
            )
            saved = await self._lessons.update(updated)
            return {"change": change.to_dict(), "lesson": self._to_dict(saved)}

        return await self._store_idempotent(
            owner_id=owner_id,
            route=ROUTE_REPLACE_MATERIAL.format(id=lesson_id),
            key=idempotency_key,
            digest_input={"lesson_id": lesson_id, "fingerprint": fingerprint},
            response={},
            status_code=200,
            commit_fn=commit,
        )

    async def confirm_mapping(
        self,
        *,
        owner_id: str,
        lesson_id: str,
        idempotency_key: str,
    ) -> dict:
        """确认进度映射：按差异映射迁移章节状态；无映射章节重置为未开始
        （显式可见，绝不静默错位）。"""
        lesson = await self._load(owner_id, lesson_id)
        if lesson.status != LessonStatus.MATERIAL_CHANGED:
            raise LearningError("LESSON_NO_PENDING_CHANGE", "没有待确认的材料变更", 409)
        progress = dict(lesson.progress)
        change_data = progress.get("pending_change")
        if not change_data:
            raise LearningError("LESSON_NO_PENDING_CHANGE", "缺少差异记录", 409)
        mapping: dict[str, str | None] = dict(change_data.get("mapping", {}))
        old_states: dict[str, str] = dict(progress.get("chapter_states", {}))
        new_chapters = [Chapter.from_dict(item) for item in lesson.chapters]
        new_states: dict[str, str] = {chapter.chapter_id: NOT_STARTED for chapter in new_chapters}
        reset: list[str] = []
        for old_id, state in old_states.items():
            target = mapping.get(old_id)
            if target is not None:
                new_states[target] = state
            else:
                reset.append(old_id)
        # 当前章节：映射后仍存在则沿用，否则落到第一个未完成章节
        current = progress.get("current_chapter_id")
        new_current = mapping.get(current) if current else None
        if new_current is None or new_states.get(new_current) in (COMPLETED, SKIPPED):
            pending = [
                chapter.chapter_id
                for chapter in new_chapters
                if new_states.get(chapter.chapter_id) not in (COMPLETED, SKIPPED)
            ]
            new_current = pending[0] if pending else None
        status = LessonStatus.COMPLETED if new_current is None else LessonStatus.ACTIVE

        async def commit() -> dict:
            new_progress = {
                "schema_version": SCHEMA_VERSION,
                "current_chapter_id": new_current,
                "chapter_states": new_states,
                "attempts": list(progress.get("attempts", [])),
                "remapped_reset": reset,
            }
            updated = LessonRecord(
                lesson_id=lesson.lesson_id,
                owner_id=lesson.owner_id,
                project_id=lesson.project_id,
                material_name=lesson.material_name,
                material_rev=lesson.material_rev,
                fingerprint=lesson.fingerprint,
                chapters=lesson.chapters,
                status=status,
                progress=new_progress,
            )
            saved = await self._lessons.update(updated)
            return {"lesson": self._to_dict(saved), "reset": reset}

        return await self._store_idempotent(
            owner_id=owner_id,
            route=ROUTE_CONFIRM_MAPPING.format(id=lesson_id),
            key=idempotency_key,
            digest_input={"lesson_id": lesson_id},
            response={},
            status_code=200,
            commit_fn=commit,
        )

    # -- 查询 --

    async def get_lesson(self, owner_id: str, lesson_id: str) -> dict:
        lesson = await self._load(owner_id, lesson_id)
        return self._to_dict(lesson, hide_answers=True)

    async def list_for_owner(self, owner_id: str, project_id: str | None) -> dict:
        records = await self._lessons.list_for_owner(owner_id, project_id)
        return {"items": [self._to_dict(record, hide_answers=True) for record in records]}
