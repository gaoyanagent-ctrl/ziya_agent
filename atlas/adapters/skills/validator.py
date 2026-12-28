"""技能校验器（W07 交付物）：对照工具注册表校验全部技能清单。

输出每个技能的 (slug, version, digest, git_commit, violations) 报告；
违规技能不可发布/加载（其工具永不被调用）。Git 提交可注入（测试确定性）。
"""

from __future__ import annotations

from dataclasses import dataclass

from atlas.adapters.skills.store import FileSkillStore, SkillStoreError
from atlas.domain.tools import ToolDescriptor, ToolErrorCode, validate_skill_manifest


@dataclass(frozen=True)
class SkillInspection:
    """单个技能的校验报告条目。"""

    slug: str
    version: str
    content_digest: str
    git_commit: str
    violations: tuple[str, ...]
    loaded: bool  # 文件可解析（False 时 violations 含 MANIFEST_INVALID）

    @property
    def ok(self) -> bool:
        return self.loaded and not self.violations


class SkillValidator:
    """技能校验器：store 提供内容，注册表提供工具描述符。"""

    def __init__(self, store: FileSkillStore):
        self._store = store

    def inspect(self, slug: str, registered: dict[str, ToolDescriptor]) -> SkillInspection:
        try:
            content = self._store.load(slug)
        except SkillStoreError as exc:
            return SkillInspection(
                slug=slug,
                version="",
                content_digest="",
                git_commit="",
                violations=tuple(exc.violations),
                loaded=False,
            )
        if content is None:
            return SkillInspection(
                slug=slug,
                version="",
                content_digest="",
                git_commit="",
                violations=(str(ToolErrorCode.MANIFEST_INVALID),),
                loaded=False,
            )
        violations = validate_skill_manifest(content.manifest, registered)
        manifest = content.manifest
        return SkillInspection(
            slug=slug,
            version=manifest.version,
            content_digest=manifest.content_digest,
            git_commit=manifest.git_commit,
            violations=tuple(violations),
            loaded=True,
        )

    def validate_all(self, registered: dict[str, ToolDescriptor]) -> list[SkillInspection]:
        return [self.inspect(slug, registered) for slug in self._store.list_slugs()]
