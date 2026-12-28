"""技能领域与文件存储单元测试（W07 / M07）：清单校验、摘要稳定、版本固定、MCP 审核门。

对照 Atlas-02 §M07 与 AT07 通过条件：越权技能被拒、运行中任务仍用旧摘要、
新任务仅加载已审核版本。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from atlas.adapters.skills.store import FileSkillStore, SkillStoreError, parse_skill_markdown
from atlas.adapters.tools.mcp_fake import McpFakeService
from atlas.domain.policy import ActionEffect, RiskLevel
from atlas.domain.tools import (
    McpServiceSpec,
    SkillManifest,
    SkillPin,
    SkillVersionMissingError,
    ToolDescriptor,
    resolve_skill_pin,
)


def _tool(name: str, effect: ActionEffect, risk: RiskLevel) -> ToolDescriptor:
    return ToolDescriptor(
        name=name,
        version="1.0.0",
        description=name,
        input_schema={"type": "object", "properties": {}},
        effect=effect,
        risk=risk,
    )


def _manifest(**overrides) -> SkillManifest:
    base: dict[str, Any] = dict(
        slug="demo",
        name="演示",
        description="演示技能",
        version="1.0.0",
        allowed_tools=("t.read",),
    )
    base.update(overrides)
    return SkillManifest(**base)


REGISTERED = {
    "t.read": _tool("t.read", ActionEffect.READ_PROJECT, RiskLevel.L1),
    "t.write": _tool("t.write", ActionEffect.WRITE_WORKSPACE, RiskLevel.L2),
    "t.download": _tool("t.download", ActionEffect.DOWNLOAD_DEPENDENCY, RiskLevel.L3),
    "t.secret": _tool("t.secret", ActionEffect.HOST_SECRET, RiskLevel.L5),
}


def test_validate_ok() -> None:
    from atlas.domain.tools import validate_skill_manifest

    assert validate_skill_manifest(_manifest(), REGISTERED) == []


def test_validate_missing_fields() -> None:
    from atlas.domain.tools import validate_skill_manifest

    assert "MANIFEST_INVALID" in validate_skill_manifest(_manifest(slug=""), REGISTERED)
    assert "MANIFEST_INVALID" in validate_skill_manifest(_manifest(version=""), REGISTERED)
    assert "MANIFEST_INVALID" in validate_skill_manifest(_manifest(allowed_tools=()), REGISTERED)


def test_validate_unregistered_tool() -> None:
    from atlas.domain.tools import validate_skill_manifest

    violations = validate_skill_manifest(_manifest(allowed_tools=("t.unknown",)), REGISTERED)
    assert "SKILL_NOT_ALLOWED" in violations


def test_validate_l5_hard_denied() -> None:
    from atlas.domain.tools import validate_skill_manifest

    # L5 效果工具：越权硬拒绝，即使声明 escalation_reviewed 也无例外
    violations = validate_skill_manifest(
        _manifest(allowed_tools=("t.secret",), limits={"escalation_reviewed": True}), REGISTERED
    )
    assert "ESCALATION" in violations


def test_validate_l3_without_review_flag() -> None:
    from atlas.domain.tools import validate_skill_manifest

    # 有效风险 ≥ L3 且未声明 escalation_reviewed → 越权
    violations = validate_skill_manifest(_manifest(allowed_tools=("t.download",)), REGISTERED)
    assert "ESCALATION" in violations
    # 声明 escalation_reviewed 后可加载（仍受策略层审批约束）
    assert (
        validate_skill_manifest(
            _manifest(allowed_tools=("t.download",), limits={"escalation_reviewed": True}),
            REGISTERED,
        )
        == []
    )


def test_parse_skill_markdown() -> None:
    frontmatter, body = parse_skill_markdown("---\nname: 测试\ndescription: 描述\n---\n\n正文\n")
    assert frontmatter == {"name": "测试", "description": "描述"}
    assert body == "正文"


def test_parse_skill_markdown_missing_frontmatter() -> None:
    with pytest.raises(SkillStoreError) as excinfo:
        parse_skill_markdown("没有 frontmatter")
    assert "MANIFEST_INVALID" in excinfo.value.violations


def _write_skill(root: Path, slug: str, body: str, manifest: dict) -> None:
    skill_dir = root / "skills" / slug
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {slug}\ndescription: 测试技能\n---\n\n{body}\n", encoding="utf-8"
    )
    import json

    (skill_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )


def _base_manifest() -> dict:
    return {
        "version": "1.0.0",
        "allowed_tools": ["t.read"],
        "checks": ["只读"],
        "limits": {},
    }


def test_store_load_and_digest_stability(tmp_path: Path) -> None:
    _write_skill(tmp_path, "demo", "正文一", _base_manifest())
    store = FileSkillStore(tmp_path, git_commit="commit-a")
    first = store.load("demo")
    second = store.load("demo")
    assert first is not None and second is not None
    assert first.manifest.content_digest == second.manifest.content_digest
    assert first.manifest.git_commit == "commit-a"
    assert first.body == "正文一"
    # 正文变化 → 摘要变化
    _write_skill(tmp_path, "demo", "正文二", _base_manifest())
    third = store.load("demo")
    assert third is not None
    assert third.manifest.content_digest != first.manifest.content_digest


def test_store_rejects_unknown_and_policy_keys(tmp_path: Path) -> None:
    manifest = _base_manifest()
    manifest["policy"] = {"override": True}
    _write_skill(tmp_path, "demo", "正文", manifest)
    store = FileSkillStore(tmp_path, git_commit="c")
    with pytest.raises(SkillStoreError) as excinfo:
        store.load("demo")
    assert "MANIFEST_INVALID" in excinfo.value.violations


def test_store_missing_slug(tmp_path: Path) -> None:
    store = FileSkillStore(tmp_path, git_commit="c")
    assert store.load("不存在") is None
    assert store.list_slugs() == []


def _git(args: list[str], cwd: Path) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def test_store_load_at_commit_real_git(tmp_path: Path) -> None:
    """真实 Git 仓库：历史提交正文可取回（运行中任务仍用旧摘要的依据）。"""

    _git(["init", "-q"], tmp_path)
    _git(["config", "user.email", "test@local"], tmp_path)
    _git(["config", "user.name", "test"], tmp_path)
    _write_skill(tmp_path, "demo", "旧正文", _base_manifest())
    _git(["add", "-A"], tmp_path)
    _git(["commit", "-qm", "v1"], tmp_path)
    commit_v1 = _git(["rev-parse", "HEAD"], tmp_path)

    manifest_v2 = _base_manifest()
    manifest_v2["version"] = "2.0.0"
    _write_skill(tmp_path, "demo", "新正文", manifest_v2)
    _git(["add", "-A"], tmp_path)
    _git(["commit", "-qm", "v2"], tmp_path)

    store = FileSkillStore(tmp_path)  # git_commit 缺省：rev-parse HEAD
    current = store.load("demo")
    assert current is not None
    assert current.manifest.version == "2.0.0"
    assert current.body == "新正文"

    old = store.load_at_commit("demo", commit_v1)
    assert old is not None
    assert old.manifest.version == "1.0.0"
    assert old.body == "旧正文"
    assert old.manifest.git_commit == commit_v1
    # 不存在的提交 → None（诚实）
    assert store.load_at_commit("demo", "0" * 40) is None


def test_resolve_skill_pin_old_version_after_upgrade() -> None:
    v1 = _manifest(version="1.0.0", content_digest="d1", reviewed=True, enabled=True)
    v2 = _manifest(version="2.0.0", content_digest="d2", reviewed=True, enabled=True)
    by_version = {("demo", "1.0.0"): v1, ("demo", "2.0.0"): v2}
    # 运行中任务固定 v1：升级后仍解析到 v1 旧摘要
    pinned = resolve_skill_pin(
        SkillPin(slug="demo", version="1.0.0", digest="d1"), None, by_version
    )
    assert pinned.content_digest == "d1"


def test_resolve_skill_pin_missing_or_mismatch() -> None:
    v2 = _manifest(version="2.0.0", content_digest="d2", reviewed=True, enabled=True)
    by_version = {("demo", "2.0.0"): v2}
    with pytest.raises(SkillVersionMissingError):
        resolve_skill_pin(SkillPin(slug="demo", version="1.0.0", digest="d1"), None, by_version)
    # 摘要不符（版本存在但内容漂移）同样诚实失败
    with pytest.raises(SkillVersionMissingError):
        resolve_skill_pin(SkillPin(slug="demo", version="2.0.0", digest="wrong"), None, by_version)


def test_resolve_skill_pin_new_task_reviewed_only() -> None:
    reviewed = _manifest(version="1.0.0", content_digest="d1", reviewed=True, enabled=True)
    assert resolve_skill_pin(None, reviewed, {}).content_digest == "d1"
    # 未审核 → 新任务不可加载
    unreviewed = _manifest(version="2.0.0", content_digest="d2", reviewed=False, enabled=True)
    from atlas.domain.tools import SkillNotFoundError

    with pytest.raises(SkillNotFoundError):
        resolve_skill_pin(None, unreviewed, {})
    # 无已审核版本 → 不可加载
    with pytest.raises(SkillNotFoundError):
        resolve_skill_pin(None, None, {})


def test_mcp_review_gate() -> None:
    spec = McpServiceSpec(
        service_id="kb-mcp",
        transport="streamable-http",
        endpoint="https://example.invalid/mcp",
        baseline_tools=("kb_search",),
    )
    service = McpFakeService([spec])
    # 无变化：当前列表即可用
    assert service.change("kb-mcp") is None
    assert service.list_tools("kb-mcp") == ("kb_search",)
    # 远端新增工具：审核前新工具不可用
    service.set_live_tools("kb-mcp", ("kb_search", "kb_write"))
    change = service.change("kb-mcp")
    assert change is not None and change.requires_review
    assert change.added == ("kb_write",)
    assert service.list_tools("kb-mcp") == ("kb_search",)
    # 审核后基线更新，新工具可用
    service.approve_change("kb-mcp")
    assert service.change("kb-mcp") is None
    assert service.list_tools("kb-mcp") == ("kb_search", "kb_write")


def test_mcp_removed_and_unknown_service() -> None:
    spec = McpServiceSpec(
        service_id="kb-mcp",
        transport="streamable-http",
        endpoint="https://example.invalid/mcp",
        baseline_tools=("kb_search", "kb_get"),
        allowed=True,
    )
    denied = McpServiceSpec(
        service_id="denied",
        transport="streamable-http",
        endpoint="https://example.invalid/mcp",
        allowed=False,
    )
    service = McpFakeService([spec, denied])
    # 移除工具：审核前被移除工具不再可用
    service.set_live_tools("kb-mcp", ("kb_search",))
    change = service.change("kb-mcp")
    assert change is not None and change.removed == ("kb_get",)
    assert service.list_tools("kb-mcp") == ("kb_search",)
    # 未配置服务与未允许服务
    assert service.change("unknown") is None
    assert service.list_tools("unknown") == ()
    assert service.list_tools("denied") == ()
