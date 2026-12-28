"""学习助手端口（M14 / W14）：课程仓储契约。"""

from __future__ import annotations

from typing import Protocol


class LessonRecord:
    """课程记录（领域视图）。progress/chapters 为 JSON 可序列化 dict。"""

    def __init__(
        self,
        lesson_id: str,
        owner_id: str,
        project_id: str,
        material_name: str,
        material_rev: int,
        fingerprint: str,
        chapters: list[dict],
        status: str,
        progress: dict,
        created_at: str | None = None,
        updated_at: str | None = None,
    ):
        self.lesson_id = lesson_id
        self.owner_id = owner_id
        self.project_id = project_id
        self.material_name = material_name
        self.material_rev = material_rev
        self.fingerprint = fingerprint
        self.chapters = chapters
        self.status = status
        self.progress = progress
        self.created_at = created_at
        self.updated_at = updated_at


class LessonRepositoryPort(Protocol):
    async def add(self, lesson: LessonRecord) -> LessonRecord: ...

    async def get(self, lesson_id: str) -> LessonRecord | None: ...

    async def list_for_owner(self, owner_id: str, project_id: str | None) -> list[LessonRecord]: ...

    async def latest_rev(self, owner_id: str, material_name: str) -> int: ...

    async def update(self, lesson: LessonRecord) -> LessonRecord: ...
