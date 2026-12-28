"""成果与资料引用端口（M10 / W10）。

数据设计（Atlas-02 §5）：artifacts（task_id、project_id、object_key、mime、
sha256、size；object_key 唯一、task_id 索引）与 sources（locator、rev、block、
excerpt_ref）。sources 表随本迁移建立，消费方为 W06 知识联调。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass
class ArtifactRecord:
    id: str
    owner_id: str
    project_id: str
    task_id: str  # 空串表示非任务产物（用户上传）
    filename: str  # 仅展示名；对象键由服务端生成
    object_key: str
    mime: str
    sha256: str
    size: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class SourceRecord:
    id: str
    owner_id: str
    project_id: str
    task_id: str
    locator: str
    rev: str
    block: int
    excerpt_ref: str
    created_at: datetime


class ArtifactRepository(Protocol):
    async def add(self, record: ArtifactRecord) -> None: ...

    async def get_for_owner(self, artifact_id: str, owner_id: str) -> ArtifactRecord | None: ...

    async def list_for_project(self, project_id: str) -> list[ArtifactRecord]: ...

    async def all_object_keys(self) -> set[str]: ...

    async def count_for_project(self, project_id: str) -> int: ...
