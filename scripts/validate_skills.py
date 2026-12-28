"""技能校验器 CLI（W07 交付物）：校验 skills/ 全部技能并输出版本清单。

用法（仓库根目录）：
    uv run python scripts/validate_skills.py             # 校验 + 写版本清单
    uv run python scripts/validate_skills.py --publish   # 发布到数据库（DATABASE_URL/Settings）
    uv run python scripts/validate_skills.py --reviewed  # 发布时标记已审核（人工动作）

输出：docs/examples/w07-skills-version-manifest.json（版本清单交付物）。
发布语义：同一 (slug, version) 重复发布保留既有审核状态；--reviewed 显式置为已审核。
校验失败（违规）退出码 1，违规技能不会被发布/加载。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
VERSION_MANIFEST = REPO_ROOT / "docs" / "examples" / "w07-skills-version-manifest.json"


def build_report() -> tuple[list[dict], bool]:
    """校验全部技能，返回 (报告条目, 是否全部通过)。"""

    from atlas.adapters.skills.store import FileSkillStore
    from atlas.adapters.skills.validator import SkillValidator
    from atlas.adapters.tools.samples import build_sample_registry

    registry = build_sample_registry()
    registered = {descriptor.name: descriptor for descriptor in registry.descriptors()}
    store = FileSkillStore(REPO_ROOT)
    validator = SkillValidator(store)

    report: list[dict] = []
    all_ok = True
    for inspection in validator.validate_all(registered):
        content = store.load(inspection.slug) if inspection.loaded else None
        all_ok = all_ok and inspection.ok
        report.append(
            {
                "slug": inspection.slug,
                "name": content.manifest.name if content else "",
                "description": content.manifest.description if content else "",
                "version": inspection.version,
                "content_digest": inspection.content_digest,
                "git_commit": inspection.git_commit,
                "allowed_tools": list(content.manifest.allowed_tools) if content else [],
                "ok": inspection.ok,
                "violations": list(inspection.violations),
            }
        )
    return report, all_ok


async def publish(report: list[dict], *, reviewed_flag: bool) -> list[str]:
    """将通过校验的技能发布到版本库；返回被跳过的 slug 列表。"""

    from sqlalchemy.orm import sessionmaker

    from apps.api.config import Settings
    from atlas.adapters.db import make_engine
    from atlas.adapters.skills.repository import SqlSkillVersionRepository
    from atlas.adapters.skills.store import FileSkillStore
    from atlas.domain.auth import utcnow

    settings = Settings()
    engine = make_engine(settings.database_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    store = FileSkillStore(REPO_ROOT)
    skipped: list[str] = []

    with factory() as db:
        repository = SqlSkillVersionRepository(db)
        for entry in report:
            if not entry["ok"]:
                skipped.append(entry["slug"])
                continue
            content = store.load(entry["slug"])
            assert content is not None  # ok 条目必然可加载
            manifest = content.manifest
            existing = await repository.get_version(entry["slug"], entry["version"])
            reviewed = reviewed_flag or (existing.reviewed if existing else False)
            published_at = existing.published_at if existing else utcnow()
            await repository.upsert(
                replace(
                    manifest,
                    reviewed=reviewed,
                    enabled=True,
                    published_at=published_at,
                )
            )
            print(f"发布：{entry['slug']}@{entry['version']}（reviewed={reviewed}）")
    engine.dispose()
    return skipped


def main() -> int:
    parser = argparse.ArgumentParser(description="技能校验与版本清单")
    parser.add_argument("--publish", action="store_true", help="发布到数据库")
    parser.add_argument("--reviewed", action="store_true", help="发布时标记已审核")
    args = parser.parse_args()

    report, all_ok = build_report()
    VERSION_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    VERSION_MANIFEST.write_text(
        json.dumps(
            {
                "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "generator": "scripts/validate_skills.py",
                "note": "W07 版本清单交付物；审核状态以数据库为准（此处为发布前快照）",
                "skills": report,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    for entry in report:
        mark = "通过" if entry["ok"] else "拒绝"
        detail = "" if entry["ok"] else f"（{', '.join(entry['violations'])}）"
        print(f"{mark}：{entry['slug']}@{entry['version']} {entry['content_digest'][:12]}{detail}")
    print(f"版本清单：{VERSION_MANIFEST.relative_to(REPO_ROOT)}")

    if args.publish:
        skipped = asyncio.run(publish(report, reviewed_flag=args.reviewed))
        if skipped:
            print(f"跳过（校验未通过）：{', '.join(skipped)}")

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
