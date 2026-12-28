"""W13 备份脚本：数据库 pg_dump（-Fc）+ 成果清单哈希 + 元数据。

口径（Atlas-02 §M13）：备份期间冻结清理由调用方保证；恢复演练见
scripts/restore_drill.py。备份产物含：dump 文件、manifest.json（文件
SHA-256 清单 + 关键表行数 + 时间戳）。

用法：
  uv run python scripts/backup_w13.py --out-dir /tmp/atlas-backup [--db atlas] \\
      [--container atlas-postgres] [--artifact-root deploy/artifacts]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

COUNTED_TABLES = (
    "tasks",
    "task_events",
    "projects",
    "artifacts",
    "sources",
    "approvals",
    "operations",
    "schedules",
    "notifications",
    "lessons",
    "memories",
    "sessions",
)


def run_psql(container: str, db: str, sql: str) -> str:
    result = subprocess.run(
        ["docker", "exec", container, "psql", "-U", "atlas", "-d", db, "-t", "-A", "-c", sql],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def dump_database(container: str, db: str, out_path: Path) -> None:
    with out_path.open("wb") as handle:
        subprocess.run(
            ["docker", "exec", container, "pg_dump", "-Fc", "-U", "atlas", db],
            stdout=handle,
            check=True,
        )


def file_manifest(artifact_root: Path) -> dict[str, str]:
    manifest: dict[str, str] = {}
    if not artifact_root.is_dir():
        return manifest
    for path in sorted(artifact_root.rglob("*")):
        if path.is_file():
            manifest[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Atlas W13 备份")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--db", default="atlas")
    parser.add_argument("--container", default="atlas-postgres")
    parser.add_argument("--artifact-root", default="")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dump_path = out_dir / ("backup-" + stamp + ".dump")

    dump_database(args.container, args.db, dump_path)
    counts = {
        table: int(run_psql(args.container, args.db, "SELECT count(*) FROM app." + table))
        for table in COUNTED_TABLES
    }
    manifest = {
        "created_at": datetime.now(UTC).isoformat(),
        "database": args.db,
        "container": args.container,
        "dump": dump_path.name,
        "dump_sha256": hashlib.sha256(dump_path.read_bytes()).hexdigest(),
        "row_counts": counts,
        "files": file_manifest(Path(args.artifact_root)) if args.artifact_root else {},
    }
    manifest_path = out_dir / ("manifest-" + stamp + ".json")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("备份完成：" + str(dump_path))
    print("清单：" + str(manifest_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
