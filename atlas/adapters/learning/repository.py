"""课程仓储（SQLAlchemy 适配，W14）。"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.adapters.models import LessonRow
from atlas.ports.learning import LessonRecord


def _to_uuid(value: str) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(value)


class SqlLessonRepository:
    def __init__(self, db: Session):
        self._db = db

    @staticmethod
    def _to_record(row: LessonRow) -> LessonRecord:
        return LessonRecord(
            lesson_id=str(row.id),
            owner_id=str(row.owner_id),
            project_id=str(row.project_id),
            material_name=row.material_name,
            material_rev=row.material_rev,
            fingerprint=row.fingerprint,
            chapters=(
                row.chapters.get("chapters", []) if isinstance(row.chapters, dict) else row.chapters
            ),
            status=row.status,
            progress=row.progress,
            created_at=row.created_at.isoformat() if row.created_at else None,
            updated_at=row.updated_at.isoformat() if row.updated_at else None,
        )

    async def add(self, lesson: LessonRecord) -> LessonRecord:
        row = LessonRow(
            id=_to_uuid(lesson.lesson_id),
            owner_id=_to_uuid(lesson.owner_id),
            project_id=_to_uuid(lesson.project_id),
            material_name=lesson.material_name,
            material_rev=lesson.material_rev,
            fingerprint=lesson.fingerprint,
            chapters={"schema_version": "w14-1", "chapters": lesson.chapters},
            status=lesson.status,
            progress=lesson.progress,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._to_record(row)

    async def get(self, lesson_id: str) -> LessonRecord | None:
        row = self._db.get(LessonRow, _to_uuid(lesson_id))
        return self._to_record(row) if row else None

    async def list_for_owner(self, owner_id: str, project_id: str | None) -> list[LessonRecord]:
        stmt = select(LessonRow).where(LessonRow.owner_id == _to_uuid(owner_id))
        if project_id:
            stmt = stmt.where(LessonRow.project_id == _to_uuid(project_id))
        stmt = stmt.order_by(LessonRow.created_at)
        return [self._to_record(row) for row in self._db.execute(stmt).scalars()]

    async def latest_rev(self, owner_id: str, material_name: str) -> int:
        stmt = (
            select(LessonRow.material_rev)
            .where(LessonRow.owner_id == _to_uuid(owner_id))
            .where(LessonRow.material_name == material_name)
            .order_by(LessonRow.material_rev.desc())
            .limit(1)
        )
        row = self._db.execute(stmt).scalar_one_or_none()
        return int(row) if row is not None else 0

    async def update(self, lesson: LessonRecord) -> LessonRecord:
        row = self._db.get(LessonRow, _to_uuid(lesson.lesson_id))
        if row is None:
            raise LookupError(lesson.lesson_id)
        row.material_rev = lesson.material_rev
        row.fingerprint = lesson.fingerprint
        row.chapters = {"schema_version": "w14-1", "chapters": lesson.chapters}
        row.status = lesson.status
        row.progress = lesson.progress
        self._db.commit()
        self._db.refresh(row)
        return self._to_record(row)
