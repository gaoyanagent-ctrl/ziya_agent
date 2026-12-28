"""技能文件存储（W07）：skills/<slug>/SKILL.md + manifest.json 解析与摘要。

契约（Atlas-02 §M07 + ADR-0008 第 7 条）：
- SKILL.md 含 frontmatter（name、description）与正文（操作步骤）；
  manifest.json 单独保存 version、allowed_tools、input_schema、output_schema、
  checks、limits；清单不接受策略字段或未知键（MANIFEST_INVALID）。
- 内容摘要 = SHA-256(规范化正文 ‖ 规范化清单去除运行期字段)；
  Git 提交经 git rev-parse HEAD 记录；运行期字段（git_commit、content_digest、
  reviewed、enabled、published_at）不参与摘要。
- load_at_commit 经 git show 取回历史版本正文：运行中任务仍用旧摘要的依据。
- 默认不执行技能附带脚本：本存储只读文本，无任何执行路径。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from pathlib import Path

from atlas.domain.tools import (
    SkillContent,
    SkillManifest,
    ToolErrorCode,
    content_digest,
)


class SkillStoreError(Exception):
    """技能文件存储错误：携带机器可读违规代码列表。"""

    def __init__(self, violations: list[str], message: str):
        super().__init__(message)
        self.violations = violations


# manifest.json 允许的键（清单契约）；其余键（含任何策略字段）一律拒绝。
_MANIFEST_ALLOWED_KEYS = frozenset(
    {
        "version",
        "allowed_tools",
        "input_schema",
        "output_schema",
        "checks",
        "limits",
    }
)


def _git(args: list[str], cwd: Path) -> str | None:
    """执行 git 只读命令；失败（非仓库/对象缺失）返回 None，由调用方诚实处理。"""

    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout


def parse_skill_markdown(text: str) -> tuple[dict[str, str], str]:
    """解析 SKILL.md：返回 (frontmatter, 正文)。

    frontmatter 形如：
    ---
    name: 每日摘要
    description: 汇总当日要点
    ---
    正文……
    """

    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillStoreError(
            [str(ToolErrorCode.MANIFEST_INVALID)], "SKILL.md 缺少 frontmatter 起始行 '---'"
        )
    end: int | None = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        raise SkillStoreError(
            [str(ToolErrorCode.MANIFEST_INVALID)], "SKILL.md frontmatter 缺少结束行 '---'"
        )
    frontmatter: dict[str, str] = {}
    for line in lines[1:end]:
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        frontmatter[key.strip()] = value.strip()
    body = "\n".join(lines[end + 1 :]).strip()
    return frontmatter, body


class FileSkillStore:
    """文件系统技能存储：root/skills/<slug>/{SKILL.md, manifest.json}。"""

    def __init__(self, root: Path, *, git_commit: str | None = None):
        self._root = Path(root)
        # git_commit 可注入（测试确定性）；默认经 git rev-parse HEAD 记录。
        self._git_commit = git_commit

    @property
    def skills_dir(self) -> Path:
        return self._root / "skills"

    def _current_git_commit(self) -> str:
        if self._git_commit is not None:
            return self._git_commit
        output = _git(["rev-parse", "HEAD"], self._root)
        return output.strip() if output else ""

    def list_slugs(self) -> list[str]:
        directory = self.skills_dir
        if not directory.is_dir():
            return []
        return sorted(
            entry.name
            for entry in directory.iterdir()
            if entry.is_dir() and (entry / "SKILL.md").is_file()
        )

    def load(self, slug: str) -> SkillContent | None:
        """加载当前工作区版本；slug 目录或文件缺失返回 None。"""

        skill_dir = self.skills_dir / slug
        skill_md = skill_dir / "SKILL.md"
        manifest_json = skill_dir / "manifest.json"
        if not skill_md.is_file() or not manifest_json.is_file():
            return None
        return self._build(skill_dir, slug, self._current_git_commit())

    def load_at_commit(self, slug: str, git_commit: str) -> SkillContent | None:
        """经 git show 取回历史提交版本的技能内容（版本固定旧正文检索）。"""

        skill_md_text = _git(["show", f"{git_commit}:skills/{slug}/SKILL.md"], self._root)
        manifest_text = _git(["show", f"{git_commit}:skills/{slug}/manifest.json"], self._root)
        if skill_md_text is None or manifest_text is None:
            return None
        return self._build_from_text(slug, skill_md_text, manifest_text, git_commit)

    def _build(self, skill_dir: Path, slug: str, git_commit: str) -> SkillContent:
        skill_md_text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        manifest_text = (skill_dir / "manifest.json").read_text(encoding="utf-8")
        return self._build_from_text(slug, skill_md_text, manifest_text, git_commit)

    def _build_from_text(
        self, slug: str, skill_md_text: str, manifest_text: str, git_commit: str
    ) -> SkillContent:
        frontmatter, body = parse_skill_markdown(skill_md_text)
        try:
            raw = json.loads(manifest_text)
        except json.JSONDecodeError as exc:
            raise SkillStoreError(
                [str(ToolErrorCode.MANIFEST_INVALID)], f"manifest.json 不是合法 JSON：{exc}"
            ) from exc
        if not isinstance(raw, dict):
            raise SkillStoreError(
                [str(ToolErrorCode.MANIFEST_INVALID)], "manifest.json 顶层必须是对象"
            )
        unknown = sorted(set(raw) - _MANIFEST_ALLOWED_KEYS)
        if unknown:
            raise SkillStoreError(
                [str(ToolErrorCode.MANIFEST_INVALID)],
                f"manifest.json 含未知/策略字段（拒绝）：{', '.join(unknown)}",
            )
        version = str(raw.get("version", ""))
        allowed_tools = raw.get("allowed_tools")
        if not isinstance(allowed_tools, list) or not all(
            isinstance(item, str) and item for item in allowed_tools
        ):
            raise SkillStoreError(
                [str(ToolErrorCode.MANIFEST_INVALID)],
                "manifest.json allowed_tools 必须是非空字符串列表",
            )
        checks_raw = raw.get("checks", [])
        if not isinstance(checks_raw, list) or not all(
            isinstance(item, str) for item in checks_raw
        ):
            raise SkillStoreError(
                [str(ToolErrorCode.MANIFEST_INVALID)], "manifest.json checks 必须是字符串列表"
            )
        limits = raw.get("limits", {})
        if not isinstance(limits, dict):
            raise SkillStoreError(
                [str(ToolErrorCode.MANIFEST_INVALID)], "manifest.json limits 必须是对象"
            )
        input_schema = raw.get("input_schema")
        if input_schema is not None and not isinstance(input_schema, dict):
            raise SkillStoreError(
                [str(ToolErrorCode.MANIFEST_INVALID)],
                "manifest.json input_schema 必须是对象或 null",
            )
        output_schema = raw.get("output_schema")
        if output_schema is not None and not isinstance(output_schema, dict):
            raise SkillStoreError(
                [str(ToolErrorCode.MANIFEST_INVALID)],
                "manifest.json output_schema 必须是对象或 null",
            )

        manifest = SkillManifest(
            slug=slug,
            name=frontmatter.get("name", ""),
            description=frontmatter.get("description", ""),
            version=version,
            allowed_tools=tuple(allowed_tools),
            input_schema=input_schema,
            output_schema=output_schema,
            checks=tuple(checks_raw),
            limits=limits,
            git_commit=git_commit,
        )
        digest = content_digest(_normalize_body(body), _manifest_for_digest(manifest))
        return SkillContent(
            manifest=replace(manifest, content_digest=digest),
            body=body,
        )


def _normalize_body(body: str) -> str:
    """正文规范化：统一换行、去首尾空白（摘要口径稳定）。"""

    return body.replace("\r\n", "\n").strip()


def _manifest_for_digest(manifest: SkillManifest) -> str:
    """清单摘要口径：去除运行期字段后的键排序紧凑 JSON。"""

    payload = {
        "slug": manifest.slug,
        "name": manifest.name,
        "description": manifest.description,
        "version": manifest.version,
        "allowed_tools": list(manifest.allowed_tools),
        "input_schema": manifest.input_schema,
        "output_schema": manifest.output_schema,
        "checks": list(manifest.checks),
        "limits": manifest.limits,
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
