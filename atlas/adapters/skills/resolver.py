"""技能解析器（W07）：版本固定语义的落地（ADR-0008 第 6 条）。

- 有固定版本（运行中任务）：按 (slug, version) 从版本库取回清单，正文优先取
  当前工作区（摘要一致时），否则经 git show 按记录的提交取回旧正文；
  固定版本缺失或正文不可恢复 → 诚实失败（SKILL_VERSION_MISSING），
  绝不静默切换到更新版本。
- 无固定版本（新任务）：仅加载已审核且启用的当前版本；正文优先取当前工作区
  （摘要一致时），否则经 git show 按记录的提交取回（工作区可能已推进到未审核
  的新版本）；已审核正文不可恢复 → 诚实失败，不猜测。
"""

from __future__ import annotations

from typing import Protocol

from atlas.domain.tools import (
    SkillContent,
    SkillManifest,
    SkillPin,
    SkillVersionMissingError,
    resolve_skill_pin,
)


class PinnableSkillStore(Protocol):
    """可按键取回历史正文的技能存储（FileSkillStore 实现）。"""

    def load(self, slug: str) -> SkillContent | None: ...

    def load_at_commit(self, slug: str, git_commit: str) -> SkillContent | None: ...


class VersionLookup(Protocol):
    """版本库查询（SqlSkillVersionRepository 实现）。"""

    async def get_reviewed(self, slug: str) -> SkillManifest | None: ...

    async def get_version(self, slug: str, version: str) -> SkillManifest | None: ...


class SkillContentDriftError(Exception):
    """技能文件与已审核版本记录内容漂移：拒绝加载（诚实失败，不猜测）。"""

    def __init__(self, slug: str, expected: str, actual: str):
        super().__init__(f"技能内容漂移：{slug} 期望摘要 {expected[:12]}，实际 {actual[:12]}")
        self.slug = slug


class SkillResolver:
    def __init__(self, store: PinnableSkillStore, versions: VersionLookup):
        self._store = store
        self._versions = versions

    async def resolve(self, slug: str, pin: SkillPin | None = None) -> SkillContent:
        if pin is not None:
            return await self._resolve_pinned(pin)
        return await self._resolve_current(slug)

    async def _resolve_pinned(self, pin: SkillPin) -> SkillContent:
        manifest = await self._versions.get_version(pin.slug, pin.version)
        by_version = {(manifest.slug, manifest.version): manifest} if manifest else {}
        # 纯函数裁决：缺失/摘要不符 → SkillVersionMissingError（禁止静默升级）
        manifest = resolve_skill_pin(pin, None, by_version)
        body = await self._body_for(manifest, pin=pin)
        if body is None:
            raise SkillVersionMissingError(pin)
        return SkillContent(manifest=manifest, body=body)

    async def _resolve_current(self, slug: str) -> SkillContent:
        reviewed = await self._versions.get_reviewed(slug)
        # 未审核/未启用/缺失 → SkillNotFoundError（新任务仅加载已审核版本）
        manifest = resolve_skill_pin(None, reviewed, {})
        # 正文检索与固定路径一致：工作区摘要一致则用之，否则按记录提交 git show
        # （工作区可能已推进到未审核的新版本；已审核版本仍可从 git 取回）。
        body = await self._body_for(manifest, pin=None)
        if body is None:
            # 已审核正文不可恢复（git 历史缺失/摘要不符）：诚实失败，不猜测
            raise SkillContentDriftError(slug, manifest.content_digest, "")
        return SkillContent(manifest=manifest, body=body)

    async def _body_for(self, manifest: SkillManifest, *, pin: SkillPin | None) -> str | None:
        """固定版本正文检索：当前工作区摘要一致则用之，否则按记录提交 git show。"""

        current = self._store.load(manifest.slug)
        if (
            current is not None
            and current.manifest.version == manifest.version
            and current.manifest.content_digest == manifest.content_digest
        ):
            return current.body
        if manifest.git_commit:
            at_commit = self._store.load_at_commit(manifest.slug, manifest.git_commit)
            if (
                at_commit is not None
                and at_commit.manifest.content_digest == manifest.content_digest
            ):
                return at_commit.body
        return None
