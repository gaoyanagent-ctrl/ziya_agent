"""技能版本库仓储（W07）：app.skills / app.skill_pins 的 SQLAlchemy 实现。

契约（Atlas-02 §5 + ADR-0008 第 6 条）：slug + version 唯一；新任务仅加载
已审核且启用的当前版本；任务启动时登记固定版本，运行中任务一律用固定摘要。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from atlas.adapters.models import SkillPinRow, SkillVersionRow
from atlas.domain.tools import SkillManifest, SkillPin


class SqlSkillVersionRepository:
    def __init__(self, db: Session):
        self._db = db

    @staticmethod
    def _to_manifest(row: SkillVersionRow) -> SkillManifest:
        return SkillManifest(
            slug=row.slug,
            name=row.name,
            description=row.description,
            version=row.version,
            allowed_tools=tuple(row.allowed_tools),
            input_schema=row.input_schema,
            output_schema=row.output_schema,
            checks=tuple(row.checks),
            limits=row.limits,
            git_commit=row.git_commit,
            content_digest=row.content_digest,
            reviewed=row.reviewed,
            enabled=row.enabled,
            published_at=row.published_at,
        )

    async def upsert(self, manifest: SkillManifest) -> None:
        """按 (slug, version) upsert；重复发布同一版本以最新内容为准。"""

        values = {
            "slug": manifest.slug,
            "version": manifest.version,
            "name": manifest.name,
            "description": manifest.description,
            "content_digest": manifest.content_digest,
            "git_commit": manifest.git_commit,
            "reviewed": manifest.reviewed,
            "enabled": manifest.enabled,
            "allowed_tools": list(manifest.allowed_tools),
            "input_schema": manifest.input_schema,
            "output_schema": manifest.output_schema,
            "checks": list(manifest.checks),
            "limits": manifest.limits,
            "published_at": manifest.published_at,
        }
        statement = pg_insert(SkillVersionRow).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=["slug", "version"],
            set_={key: statement.excluded[key] for key in values if key not in {"slug", "version"}},
        )
        self._db.execute(statement)
        self._db.commit()

    async def get_reviewed(self, slug: str) -> SkillManifest | None:
        """当前已审核且启用的最新版本（新任务加载口径）。"""

        statement = (
            select(SkillVersionRow)
            .where(
                SkillVersionRow.slug == slug,
                SkillVersionRow.reviewed.is_(True),
                SkillVersionRow.enabled.is_(True),
            )
            .order_by(
                SkillVersionRow.published_at.desc().nullslast(), SkillVersionRow.version.desc()
            )
            .limit(1)
        )
        row = self._db.execute(statement).scalar_one_or_none()
        return self._to_manifest(row) if row is not None else None

    async def get_version(self, slug: str, version: str) -> SkillManifest | None:
        statement = select(SkillVersionRow).where(
            SkillVersionRow.slug == slug, SkillVersionRow.version == version
        )
        row = self._db.execute(statement).scalar_one_or_none()
        return self._to_manifest(row) if row is not None else None

    async def list_history(self, slug: str) -> list[SkillManifest]:
        statement = (
            select(SkillVersionRow)
            .where(SkillVersionRow.slug == slug)
            .order_by(
                SkillVersionRow.published_at.desc().nullslast(), SkillVersionRow.version.desc()
            )
        )
        return [self._to_manifest(row) for row in self._db.execute(statement).scalars()]

    async def pin_for_task(self, task_id: str, pin: SkillPin) -> None:
        """任务启动时登记固定版本（重复登记以最新固定为准）。"""

        statement = pg_insert(SkillPinRow).values(
            task_id=task_id,
            slug=pin.slug,
            version=pin.version,
            digest=pin.digest,
        )
        statement = statement.on_conflict_do_update(
            index_elements=["task_id"],
            set_={
                "slug": statement.excluded.slug,
                "version": statement.excluded.version,
                "digest": statement.excluded.digest,
            },
        )
        self._db.execute(statement)
        self._db.commit()

    async def get_pin(self, task_id: str) -> SkillPin | None:
        row = self._db.get(SkillPinRow, task_id)
        if row is None:
            return None
        return SkillPin(slug=row.slug, version=row.version, digest=row.digest)
