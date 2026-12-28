"""构建作业与销毁记录仓储（W09）：app.build_runs / app.sandbox_disposals。

失败保留记录（§M09）：诊断与测试报告随作业持久化；销毁记录独立成表供审计。
"""

from __future__ import annotations

import uuid
from dataclasses import asdict

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from atlas.adapters.models import BuildRunRow, SandboxDisposalRow
from atlas.domain.sandbox import BuildJob, DisposalRecord


class SqlBuildRunRepository:
    def __init__(self, db: Session):
        self._db = db

    @staticmethod
    def _uuid_or_none(value: str) -> uuid.UUID | None:
        try:
            return uuid.UUID(value)
        except (ValueError, AttributeError):
            return None

    async def upsert(self, job: BuildJob) -> None:
        values = {
            "id": uuid.UUID(job.job_id),
            "task_id": self._uuid_or_none(job.task_id),
            "project_id": job.project_id,
            "owner_id": job.owner_id,
            "slug": job.slug,
            "image": job.image,
            "state": str(job.state),
            "repair_round": job.repair_round,
            "quota": asdict(job.quota),
            "diagnostics": list(job.diagnostics),
            "test_report": job.test_report,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
        }
        statement = pg_insert(BuildRunRow).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=["id"],
            set_={key: statement.excluded[key] for key in values if key != "id"},
        )
        self._db.execute(statement)
        self._db.commit()

    async def get(self, run_id: str) -> BuildRunRow | None:
        parsed = self._uuid_or_none(run_id)
        if parsed is None:
            return None
        return self._db.get(BuildRunRow, parsed)

    async def record_disposals(self, records: list[DisposalRecord]) -> None:
        for record in records:
            self._db.execute(
                pg_insert(SandboxDisposalRow).values(
                    id=uuid.uuid4(),
                    job_id=record.job_id,
                    container=record.container,
                    action=record.action,
                    reason=record.reason,
                    at=record.at,
                )
            )
        self._db.commit()

    async def list_disposals_for_job(self, job_id: str) -> list[SandboxDisposalRow]:
        statement = select(SandboxDisposalRow).where(SandboxDisposalRow.job_id == job_id)
        return list(self._db.execute(statement).scalars())
