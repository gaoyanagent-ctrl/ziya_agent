"""导出 OpenAPI 快照（W02 契约交付物，供 W12 生成客户端）。

用法（仓库根目录）：
    uv run python scripts/dump_openapi.py          # 写入 docs/contracts/openapi.json
    uv run python scripts/dump_openapi.py --check  # 校验与仓库快照一致（contract-check）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = REPO_ROOT / "docs" / "contracts" / "openapi.json"


def generate() -> str:
    from apps.api.config import Settings
    from apps.api.main import create_app

    app = create_app(Settings())
    spec = app.openapi()
    return json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    generated = generate()
    if args.check:
        if not SNAPSHOT.exists():
            print("快照缺失：docs/contracts/openapi.json", file=sys.stderr)
            return 1
        if generated != SNAPSHOT.read_text(encoding="utf-8"):
            print(
                "OpenAPI 快照不一致：请运行 uv run python scripts/dump_openapi.py 并提交结果",
                file=sys.stderr,
            )
            return 1
        print("OpenAPI 快照检查通过")
        return 0
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(generated, encoding="utf-8")
    print(f"OpenAPI 快照已写入：{SNAPSHOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
