"""模型配置仓储（SQLAlchemy 适配，W16）。"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from atlas.adapters.models import ModelProviderRow, ModelRouteRow
from atlas.ports.model_config import ProviderRecord, RouteRecord


def _to_uuid(value: str) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(value)


class SqlModelProviderRepository:
    def __init__(self, db: Session):
        self._db = db

    @staticmethod
    def _to_record(row: ModelProviderRow) -> ProviderRecord:
        models = row.models if isinstance(row.models, list) else []
        return ProviderRecord(
            provider_id=row.provider_id,
            owner_id=str(row.owner_id),
            kind=row.kind,
            base_url=row.base_url,
            models=list(models),
            api_key_file=row.api_key_file,
            quality_score=float(row.quality_score or 0.0),
            available=bool(row.available),
            price=row.price if isinstance(row.price, dict) else None,
            simulated=bool(row.simulated),
            notes=row.notes,
            created_at=row.created_at.isoformat() if row.created_at else None,
            updated_at=row.updated_at.isoformat() if row.updated_at else None,
        )

    async def add(self, record: ProviderRecord) -> ProviderRecord:
        row = ModelProviderRow(
            id=uuid.uuid4(),
            owner_id=_to_uuid(record.owner_id),
            provider_id=record.provider_id,
            kind=record.kind,
            base_url=record.base_url,
            models=record.models,
            api_key_file=record.api_key_file,
            quality_score=record.quality_score,
            available=record.available,
            price=record.price,
            simulated=record.simulated,
            notes=record.notes,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._to_record(row)

    async def get(self, owner_id: str, provider_id: str) -> ProviderRecord | None:
        stmt = (
            select(ModelProviderRow)
            .where(ModelProviderRow.owner_id == _to_uuid(owner_id))
            .where(ModelProviderRow.provider_id == provider_id)
        )
        row = self._db.execute(stmt).scalar_one_or_none()
        return self._to_record(row) if row else None

    async def list_for_owner(self, owner_id: str) -> list[ProviderRecord]:
        stmt = (
            select(ModelProviderRow)
            .where(ModelProviderRow.owner_id == _to_uuid(owner_id))
            .order_by(ModelProviderRow.provider_id)
        )
        return [self._to_record(row) for row in self._db.execute(stmt).scalars()]

    async def update(self, record: ProviderRecord) -> ProviderRecord:
        stmt = (
            select(ModelProviderRow)
            .where(ModelProviderRow.owner_id == _to_uuid(record.owner_id))
            .where(ModelProviderRow.provider_id == record.provider_id)
        )
        row = self._db.execute(stmt).scalar_one_or_none()
        if row is None:
            raise KeyError(record.provider_id)
        row.kind = record.kind
        row.base_url = record.base_url
        row.models = record.models
        row.api_key_file = record.api_key_file
        row.quality_score = record.quality_score
        row.available = record.available
        row.price = record.price
        row.simulated = record.simulated
        row.notes = record.notes
        self._db.commit()
        self._db.refresh(row)
        return self._to_record(row)

    async def delete(self, owner_id: str, provider_id: str) -> bool:
        stmt = (
            select(ModelProviderRow)
            .where(ModelProviderRow.owner_id == _to_uuid(owner_id))
            .where(ModelProviderRow.provider_id == provider_id)
        )
        row = self._db.execute(stmt).scalar_one_or_none()
        if row is None:
            return False
        self._db.delete(row)
        self._db.commit()
        return True


class SqlModelRouteRepository:
    def __init__(self, db: Session):
        self._db = db

    @staticmethod
    def _to_record(row: ModelRouteRow) -> RouteRecord:
        return RouteRecord(
            purpose=row.purpose,
            owner_id=str(row.owner_id),
            provider_id=row.provider_id,
            model_id=row.model_id,
        )

    async def upsert(self, record: RouteRecord) -> RouteRecord:
        stmt = (
            select(ModelRouteRow)
            .where(ModelRouteRow.owner_id == _to_uuid(record.owner_id))
            .where(ModelRouteRow.purpose == record.purpose)
        )
        row = self._db.execute(stmt).scalar_one_or_none()
        if row is None:
            row = ModelRouteRow(
                id=uuid.uuid4(),
                owner_id=_to_uuid(record.owner_id),
                purpose=record.purpose,
                provider_id=record.provider_id,
                model_id=record.model_id,
            )
            self._db.add(row)
        else:
            row.provider_id = record.provider_id
            row.model_id = record.model_id
        self._db.commit()
        self._db.refresh(row)
        return self._to_record(row)

    async def get(self, owner_id: str, purpose: str) -> RouteRecord | None:
        stmt = (
            select(ModelRouteRow)
            .where(ModelRouteRow.owner_id == _to_uuid(owner_id))
            .where(ModelRouteRow.purpose == purpose)
        )
        row = self._db.execute(stmt).scalar_one_or_none()
        return self._to_record(row) if row else None

    async def list_for_owner(self, owner_id: str) -> list[RouteRecord]:
        stmt = (
            select(ModelRouteRow)
            .where(ModelRouteRow.owner_id == _to_uuid(owner_id))
            .order_by(ModelRouteRow.purpose)
        )
        return [self._to_record(row) for row in self._db.execute(stmt).scalars()]

    async def delete(self, owner_id: str, purpose: str) -> bool:
        stmt = (
            select(ModelRouteRow)
            .where(ModelRouteRow.owner_id == _to_uuid(owner_id))
            .where(ModelRouteRow.purpose == purpose)
        )
        row = self._db.execute(stmt).scalar_one_or_none()
        if row is None:
            return False
        self._db.delete(row)
        self._db.commit()
        return True
