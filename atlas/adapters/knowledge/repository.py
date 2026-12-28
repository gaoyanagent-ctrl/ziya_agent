"""记忆仓储（W06）：app.memories（迁移 0008；Atlas-02 §5）。

项目 + 状态索引；supersedes_id 自引用（更正链）；version 支撑 If-Match 乐观并发。
撤销/更正是状态迁移 + version 递增，不物理删除（删除走引用检查与保留范围说明）。
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.adapters.models import MemoryRow
from atlas.domain.knowledge import MemoryRecord, MemoryState


def _to_uuid(value: str) -> uuid.UUID:
    return uuid.UUID(value)


class SqlMemoryRepository:
    def __init__(self, db: Session):
        self._db = db

    @staticmethod
    def _to_record(row: MemoryRow) -> MemoryRecord:
        return MemoryRecord(
            memory_id=str(row.id),
            project_id=str(row.project_id),
            owner_id=str(row.owner_id),
            content=row.content,
            source_ref=row.source_ref,
            confidence_basis=row.confidence_basis,
            state=MemoryState(row.state),
            supersedes_id=str(row.supersedes_id) if row.supersedes_id else None,
            expires_at=row.expires_at,
            version=row.version,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def add(self, record: MemoryRecord) -> MemoryRecord:
        row = MemoryRow(
            id=_to_uuid(record.memory_id),
            owner_id=_to_uuid(record.owner_id),
            project_id=_to_uuid(record.project_id),
            content=record.content,
            source_ref=record.source_ref,
            confidence_basis=record.confidence_basis,
            state=str(record.state),
            supersedes_id=_to_uuid(record.supersedes_id) if record.supersedes_id else None,
            expires_at=record.expires_at,
            version=record.version,
        )
        self._db.add(row)
        self._db.flush()
        self._db.commit()
        return self._to_record(row)

    async def get(self, memory_id: str) -> MemoryRecord | None:
        row = self._db.get(MemoryRow, _to_uuid(memory_id))
        return self._to_record(row) if row else None

    async def list_for_project(
        self, project_id: str, *, state: str | None = None, limit: int = 20
    ) -> list[MemoryRecord]:
        statement = (
            select(MemoryRow)
            .where(MemoryRow.project_id == _to_uuid(project_id))
            .order_by(MemoryRow.created_at.desc(), MemoryRow.id)
        )
        if state:
            statement = statement.where(MemoryRow.state == state)
        statement = statement.limit(limit)
        result = self._db.execute(statement)
        return [self._to_record(row) for row in result.scalars().all()]

    async def update(self, record: MemoryRecord) -> MemoryRecord:
        row = self._db.get(MemoryRow, _to_uuid(record.memory_id))
        if row is None:
            raise KeyError(f"记忆不存在：{record.memory_id}")
        row.content = record.content
        row.source_ref = record.source_ref
        row.confidence_basis = record.confidence_basis
        row.state = str(record.state)
        row.supersedes_id = _to_uuid(record.supersedes_id) if record.supersedes_id else None
        row.expires_at = record.expires_at
        row.version = record.version
        self._db.flush()
        self._db.commit()
        return self._to_record(row)

    async def delete(self, memory_id: str) -> bool:
        row = self._db.get(MemoryRow, _to_uuid(memory_id))
        if row is None:
            return False
        self._db.delete(row)
        self._db.flush()
        self._db.commit()
        return True
