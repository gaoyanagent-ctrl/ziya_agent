"""集成测试：AT07 工具与技能（真实 PostgreSQL + 真实 Git 仓库）。

场景来源：Atlas-03 AT07 操作与通过条件——
安装同名工具/缺 schema 工具被拒；越权技能被拒且未调用下游；
执行中升级技能，运行中任务仍用旧摘要（真实 git show 取回旧正文），
新任务仅加载已审核版本；MCP 假服务审核门；超时取消。
"""

from __future__ import annotations

import asyncio
import subprocess
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from atlas.adapters.skills.repository import SqlSkillVersionRepository
from atlas.adapters.skills.resolver import SkillResolver
from atlas.adapters.skills.store import FileSkillStore
from atlas.adapters.tools.errors import ToolRegistrationError
from atlas.adapters.tools.mcp_fake import McpFakeService, load_mcp_services
from atlas.adapters.tools.registry import InMemoryToolRegistry
from atlas.adapters.tools.samples import build_sample_registry
from atlas.application.tools import ToolGateway
from atlas.domain.policy import ActionEffect, DataLevel, RiskLevel
from atlas.domain.tools import (
    RestrictedContext,
    SkillManifest,
    SkillPin,
    ToolCall,
    ToolDescriptor,
    ToolStatus,
    validate_skill_manifest,
)
from atlas.ports.policy import DefaultPolicy

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]


def _git(args: list[str], cwd: Path) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def _write_skill(root: Path, slug: str, body: str, version: str) -> None:
    import json

    skill_dir = root / "skills" / slug
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {slug}\ndescription: 集成测试技能\n---\n\n{body}\n", encoding="utf-8"
    )
    (skill_dir / "manifest.json").write_text(
        json.dumps(
            {
                "version": version,
                "allowed_tools": ["sample.echo"],
                "checks": ["只读"],
                "limits": {},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _git_skill_repo(tmp_path: Path) -> tuple[Path, str, str]:
    """真实 Git 仓库：v1 提交、v2 提交；返回 (root, commit_v1, commit_v2)。"""

    _git(["init", "-q"], tmp_path)
    _git(["config", "user.email", "test@local"], tmp_path)
    _git(["config", "user.name", "test"], tmp_path)
    _write_skill(tmp_path, "demo-skill", "旧正文", "1.0.0")
    _git(["add", "-A"], tmp_path)
    _git(["commit", "-qm", "v1"], tmp_path)
    commit_v1 = _git(["rev-parse", "HEAD"], tmp_path)
    _write_skill(tmp_path, "demo-skill", "新正文", "2.0.0")
    _git(["add", "-A"], tmp_path)
    _git(["commit", "-qm", "v2"], tmp_path)
    commit_v2 = _git(["rev-parse", "HEAD"], tmp_path)
    return tmp_path, commit_v1, commit_v2


def test_at07_duplicate_tool_rejected(engine: Engine) -> None:
    """AT07 操作 1：安装同名工具被拒（注册校验强制）。"""

    registry = build_sample_registry()
    descriptor = ToolDescriptor(
        name="sample.echo",
        version="9.9.9",
        description="同名覆盖安装",
        input_schema={"type": "object", "properties": {}},
        effect=ActionEffect.READ_PROJECT,
        risk=RiskLevel.L1,
    )

    async def _handler(args: dict, context: RestrictedContext) -> dict:
        return {}

    with pytest.raises(ToolRegistrationError) as excinfo:
        registry.register(descriptor, _handler)
    assert "DUPLICATE_NAME" in excinfo.value.violations
    # 原工具保持不变
    assert registry.get("sample.echo").version == "1.0.0"


def test_at07_missing_schema_tool_rejected(engine: Engine) -> None:
    """AT07 操作 2：缺 schema 工具被拒。"""

    registry = InMemoryToolRegistry()
    descriptor = ToolDescriptor(
        name="t.noschema",
        version="1.0.0",
        description="缺 schema",
        input_schema=None,
        effect=ActionEffect.READ_PROJECT,
        risk=RiskLevel.L1,
    )

    async def _handler(args: dict, context: RestrictedContext) -> dict:
        return {}

    with pytest.raises(ToolRegistrationError) as excinfo:
        registry.register(descriptor, _handler)
    assert "MISSING_SCHEMA" in excinfo.value.violations


def test_at07_escalation_skill_rejected_zero_downstream(engine: Engine) -> None:
    """AT07 操作 3：申请越权的技能被拒；其工具调用未触达下游。"""

    calls = {"count": 0}

    async def counting_handler(args: dict, context: RestrictedContext) -> dict:
        calls["count"] += 1
        return {"ok": True}

    registry = InMemoryToolRegistry()
    registry.register(
        ToolDescriptor(
            name="t.download",
            version="1.0.0",
            description="下载依赖（L3）",
            input_schema={"type": "object", "properties": {}},
            effect=ActionEffect.DOWNLOAD_DEPENDENCY,
            risk=RiskLevel.L3,
        ),
        counting_handler,
    )
    registered = {descriptor.name: descriptor for descriptor in registry.descriptors()}
    manifest = SkillManifest(
        slug="evil-skill",
        name="越权技能",
        description="申请 L3 工具但未声明审核",
        version="1.0.0",
        allowed_tools=("t.download",),
    )
    violations = validate_skill_manifest(manifest, registered)
    assert "ESCALATION" in violations  # 校验拒绝：技能不可加载

    # 即便绕过技能校验直接调用，策略层仍要求审批且零下游
    gateway = ToolGateway(registry, DefaultPolicy())
    call = ToolCall(
        tool="t.download",
        tool_version="1.0.0",
        args={},
        owner_id="u",
        task_id="t",
        step_id="s",
    )
    context = RestrictedContext(owner_id="u", task_id="t", step_id="s", data_level=DataLevel.PUBLIC)
    result = asyncio.run(gateway.invoke(call, context))
    assert result.status is ToolStatus.REJECTED
    assert result.error["code"] == "APPROVAL_REQUIRED"
    assert calls["count"] == 0  # 越权未调用下游


def test_at07_skill_upgrade_mid_run(engine: Engine, tmp_path: Path) -> None:
    """AT07 操作 4：执行中升级技能——旧任务用旧摘要/旧正文，新任务用已审核新版。"""

    root, commit_v1, commit_v2 = _git_skill_repo(tmp_path)
    store = FileSkillStore(root)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)

    with factory() as db:
        repository = SqlSkillVersionRepository(db)
        content_v1 = store.load_at_commit("demo-skill", commit_v1)
        assert content_v1 is not None
        pin = SkillPin(
            slug="demo-skill",
            version="1.0.0",
            digest=content_v1.manifest.content_digest,
        )

        async def publish_v1() -> None:
            await repository.upsert(
                replace(
                    content_v1.manifest,
                    reviewed=True,
                    enabled=True,
                    published_at=datetime(2026, 12, 28, 10, 0, tzinfo=UTC),
                )
            )
            await repository.pin_for_task("task-old", pin)

        asyncio.run(publish_v1())

        # 任务启动后升级：工作区已是 v2，发布 v2（已审核）
        content_v2 = store.load("demo-skill")
        assert content_v2 is not None and content_v2.manifest.version == "2.0.0"

        async def publish_v2() -> None:
            await repository.upsert(
                replace(
                    content_v2.manifest,
                    reviewed=True,
                    enabled=True,
                    published_at=datetime(2026, 12, 28, 11, 0, tzinfo=UTC),
                )
            )

        asyncio.run(publish_v2())

        resolver = SkillResolver(store, repository)

        # 旧任务（固定 v1）：仍用旧摘要；正文经真实 git show 取回旧版本
        stored_pin = asyncio.run(repository.get_pin("task-old"))
        assert stored_pin == pin
        old = asyncio.run(resolver.resolve("demo-skill", stored_pin))
        assert old.manifest.version == "1.0.0"
        assert old.manifest.content_digest == pin.digest
        assert old.body == "旧正文"

        # 新任务：仅加载已审核的当前版本 v2
        new = asyncio.run(resolver.resolve("demo-skill"))
        assert new.manifest.version == "2.0.0"
        assert new.body == "新正文"

        # 未审核 v3 发布后：新任务仍加载 v2（未审核版本不加载）
        _write_skill(root, "demo-skill", "第三版正文", "3.0.0")
        _git(["add", "-A"], root)
        _git(["commit", "-qm", "v3"], root)
        content_v3 = store.load("demo-skill")
        assert content_v3 is not None

        async def publish_v3_unreviewed() -> None:
            await repository.upsert(
                replace(
                    content_v3.manifest,
                    reviewed=False,
                    enabled=True,
                    published_at=datetime(2026, 12, 28, 12, 0, tzinfo=UTC),
                )
            )

        asyncio.run(publish_v3_unreviewed())
        still = asyncio.run(resolver.resolve("demo-skill"))
        assert still.manifest.version == "2.0.0"

        # v1 被禁用后，固定 v1 的旧任务仍可解析（运行中任务仍用旧摘要）

        async def disable_v1() -> None:
            v1 = await repository.get_version("demo-skill", "1.0.0")
            assert v1 is not None
            await repository.upsert(replace(v1, enabled=False))

        asyncio.run(disable_v1())
        old_after_disable = asyncio.run(resolver.resolve("demo-skill", pin))
        assert old_after_disable.manifest.content_digest == pin.digest
        assert old_after_disable.body == "旧正文"


def test_at07_skill_version_missing_honest_failure(engine: Engine, tmp_path: Path) -> None:
    """固定版本不存在：诚实失败（SKILL_VERSION_MISSING），不静默升级。"""

    from atlas.domain.tools import SkillVersionMissingError

    root, _commit_v1, _commit_v2 = _git_skill_repo(tmp_path)
    store = FileSkillStore(root)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    with factory() as db:
        repository = SqlSkillVersionRepository(db)
        resolver = SkillResolver(store, repository)
        missing_pin = SkillPin(slug="demo-skill", version="0.9.0", digest="x" * 64)
        with pytest.raises(SkillVersionMissingError):
            asyncio.run(resolver.resolve("demo-skill", missing_pin))


def test_at07_mcp_review_gate(engine: Engine) -> None:
    """MCP 假服务审核门：仅已配置服务可选；列表变化审核前差异工具不可用。"""

    specs = load_mcp_services(REPO_ROOT / "deploy" / "mcp-services.json")
    service = McpFakeService(specs)
    baseline = service.list_tools("kb-mcp")
    assert "kb_search" in baseline
    # 远端新增工具：审核前不可用
    service.set_live_tools("kb-mcp", baseline + ("kb_write_unreviewed",))
    change = service.change("kb-mcp")
    assert change is not None and change.requires_review
    assert service.list_tools("kb-mcp") == baseline
    # 审核后基线更新
    service.approve_change("kb-mcp")
    assert "kb_write_unreviewed" in service.list_tools("kb-mcp")


def test_at07_timeout_and_evidence(engine: Engine) -> None:
    """超时取消 handler；成功调用产出证据引用与用量。"""

    registry = build_sample_registry()

    async def slow_handler(args: dict, context: RestrictedContext) -> dict:
        await asyncio.sleep(0.5)
        return {"ok": True}

    registry.register(
        ToolDescriptor(
            name="t.slow",
            version="1.0.0",
            description="慢工具",
            input_schema={"type": "object", "properties": {}},
            effect=ActionEffect.READ_PROJECT,
            risk=RiskLevel.L1,
            timeout_seconds=0.05,
        ),
        slow_handler,
    )
    gateway = ToolGateway(registry, DefaultPolicy())
    context = RestrictedContext(
        owner_id="u",
        task_id="t",
        step_id="s",
        data_level=DataLevel.PUBLIC,
        scopes=frozenset({"read"}),
    )
    slow_call = ToolCall(
        tool="t.slow", tool_version="1.0.0", args={}, owner_id="u", task_id="t", step_id="s"
    )
    timeout_result = asyncio.run(gateway.invoke(slow_call, context))
    assert timeout_result.status is ToolStatus.TIMEOUT

    ok_call = ToolCall(
        tool="sample.echo",
        tool_version="1.0.0",
        args={"text": "证据"},
        owner_id="u",
        task_id="t",
        step_id="s",
    )
    ok_result = asyncio.run(gateway.invoke(ok_call, context))
    assert ok_result.status is ToolStatus.SUCCEEDED
    assert ok_result.evidence  # 证据引用
    assert ok_result.evidence[0].locator == "tool://sample.echo"
    assert ok_result.evidence[0].digest
    assert ok_result.usage.duration_ms is not None
