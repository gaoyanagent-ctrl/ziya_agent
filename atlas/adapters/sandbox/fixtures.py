"""夹具注册表（W09）：fixtures/sandbox/<slug> → 作业规格。

夹具为仓库内已审核的固定代码——无合格隔离节点时的唯一可运行内容
（§M09 / W00 回退：不运行未知代码）。test_args=None 表示仅运行阶段
（验证以退出码为准；预置测试仅 repair-demo / flaky-demo 提供）。
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES_DIR = REPO_ROOT / "fixtures" / "sandbox"

DEFAULT_IMAGE = "python:3.12-slim"

# slug → (运行参数, 测试参数或 None)
_TEST_COMMAND = ("python", "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v")
FIXTURE_COMMANDS: dict[str, tuple[tuple[str, ...], tuple[str, ...] | None]] = {
    "repair-demo": (("python", "app.py"), _TEST_COMMAND),
    "timeout-demo": (("python", "app.py"), None),
    "net-probe": (("python", "app.py"), None),
    "path-probe": (("python", "app.py"), None),
    "flaky-demo": (("python", "app.py"), _TEST_COMMAND),
}


def known_slugs() -> list[str]:
    return sorted(FIXTURE_COMMANDS)


def load_fixture_files(slug: str) -> dict[str, str]:
    """夹具全部文本文件（相对路径 → 内容）；目录不存在抛 FileNotFoundError。"""

    base = FIXTURES_DIR / slug
    if not base.is_dir():
        raise FileNotFoundError(f"夹具不存在：{slug}")
    files: dict[str, str] = {}
    for path in sorted(base.rglob("*")):
        if path.is_file() and path.suffix in (".py", ".md"):
            files[path.relative_to(base).as_posix()] = path.read_text(encoding="utf-8")
    return files


def load_fixture_readme(slug: str) -> str:
    readme = FIXTURES_DIR / slug / "README.md"
    return readme.read_text(encoding="utf-8") if readme.is_file() else ""
