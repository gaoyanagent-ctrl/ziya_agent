"""W13 恢复演练脚本：将最近备份恢复到空库并核验。

步骤（Atlas-02 §M13 恢复纪律）：
1. 创建目标空库（存在则先删除重建——演练绝不污染既有库）；
2. pg_restore 恢复 dump；
3. 核验：清单内全部文件 SHA-256 一致；关键表行数与备份元数据一致；
4. 撤销旧会话（恢复后先核对任务再开放流量；演练直接置 revoked_at）；
5. 输出核验报告；--cleanup 删除演练库。

演练环境零真实外发：本脚本不触达任何外部服务。

用法：
  uv run python scripts/restore_drill.py --backup-dir /tmp/atlas-backup \\
      --target-db atlas_drill [--container atlas-postgres] [--cleanup]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path


def run_psql(container: str, db: str | None, sql: str) -> str:
    cmd = ["docker", "exec", container, "psql", "-U", "atlas", "-t", "-A"]
    if db:
        cmd += ["-d", db]
    cmd += ["-c", sql]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def ensure_empty_database(container: str, target_db: str) -> None:
    run_psql(container, "postgres", "DROP DATABASE IF EXISTS " + target_db)
    run_psql(container, "postgres", "CREATE DATABASE " + target_db)


def restore(container: str, dump_path: Path, target_db: str) -> None:
    with dump_path.open("rb") as handle:
        subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                container,
                "pg_restore",
                "-U",
                "atlas",
                "-d",
                target_db,
                "--no-owner",
                "--no-acl",
            ],
            stdin=handle,
            check=True,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Atlas W13 恢复演练")
    parser.add_argument("--backup-dir", required=True)
    parser.add_argument("--target-db", default="atlas_drill")
    parser.add_argument("--container", default="atlas-postgres")
    parser.add_argument("--cleanup", action="store_true")
    args = parser.parse_args()

    backup_dir = Path(args.backup_dir)
    manifests = sorted(backup_dir.glob("manifest-*.json"))
    if not manifests:
        print("未找到备份清单（manifest-*.json）", file=sys.stderr)
        return 1
    manifest = json.loads(manifests[-1].read_text(encoding="utf-8"))
    dump_path = backup_dir / manifest["dump"]

    # 备份年龄门禁（RPO ≤ 24h）
    from datetime import UTC, datetime

    age = datetime.now(UTC) - datetime.fromisoformat(manifest["created_at"])
    backup_age_ok = age.total_seconds() <= 24 * 3600

    ensure_empty_database(args.container, args.target_db)
    restore(args.container, dump_path, args.target_db)

    # 核验 1：关键表行数
    row_checks = {}
    for table, expected in manifest["row_counts"].items():
        actual = int(run_psql(args.container, args.target_db, "SELECT count(*) FROM app." + table))
        row_checks[table] = {"expected": expected, "actual": actual, "ok": actual == expected}

    # 核验 2：文件哈希
    file_checks = {}
    for name, digest in manifest["files"].items():
        path = Path(name)
        actual = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        file_checks[name] = {"expected": digest, "actual": actual, "ok": actual == digest}

    # 核验 3：撤销旧会话
    run_psql(
        args.container,
        args.target_db,
        "UPDATE app.sessions SET revoked_at = now() WHERE revoked_at IS NULL",
    )
    active = int(
        run_psql(
            args.container,
            args.target_db,
            "SELECT count(*) FROM app.sessions WHERE revoked_at IS NULL",
        )
    )

    report = {
        "backup": manifest["dump"],
        "backup_age_seconds": age.total_seconds(),
        "backup_age_ok": backup_age_ok,
        "row_checks": row_checks,
        "file_checks": file_checks,
        "sessions_revoked": active == 0,
        "all_ok": (
            backup_age_ok
            and all(item["ok"] for item in row_checks.values())
            and all(item["ok"] for item in file_checks.values())
            and active == 0
        ),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))

    if args.cleanup:
        run_psql(args.container, "postgres", "DROP DATABASE IF EXISTS " + args.target_db)
    return 0 if report["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
