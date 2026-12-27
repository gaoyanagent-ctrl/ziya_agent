"""管理员一次性初始化命令（M01：无公开注册）。

用法（仓库根目录）：
    uv run python -m apps.api.admin_cli init-admin --login <登录名> --password-stdin

口令只从标准输入读取（至少12位），不进入命令行参数、shell 历史或日志。
"""

from __future__ import annotations

import argparse
import sys
import uuid

from sqlalchemy.orm import Session

from apps.api.config import Settings
from apps.api.deps import build_policy
from atlas.adapters.clock import SystemClock
from atlas.adapters.db import make_engine, make_session_factory
from atlas.adapters.hashing import Argon2PasswordHasher
from atlas.adapters.repositories import (
    SqlAuditSink,
    SqlLoginAttemptRepository,
    SqlSessionRepository,
    SqlUserRepository,
)
from atlas.application.auth import AuthService


def _build_service(db: Session) -> AuthService:
    settings = Settings()
    return AuthService(
        users=SqlUserRepository(db),
        sessions=SqlSessionRepository(db),
        attempts=SqlLoginAttemptRepository(db),
        audit=SqlAuditSink(db),
        hasher=Argon2PasswordHasher(),
        clock=SystemClock(),
        policy=build_policy(settings),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="atlas-admin", description="Atlas 管理员初始化（本机执行）"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init-admin", help="创建管理员账号")
    init.add_argument("--login", required=True, help="登录名")
    init.add_argument(
        "--password-stdin",
        action="store_true",
        help="从标准输入读取密码（推荐；避免进入 shell 历史）",
    )
    args = parser.parse_args(argv)

    if args.command != "init-admin":
        parser.error(f"未知命令: {args.command}")
        return 2

    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        import getpass

        password = getpass.getpass("密码（至少 12 位）: ")
        confirm = getpass.getpass("再次确认: ")
        if password != confirm:
            print("两次输入不一致", file=sys.stderr)
            return 2

    if not password:
        print("密码为空", file=sys.stderr)
        return 2

    settings = Settings()
    engine = make_engine(settings.database_url)
    factory = make_session_factory(engine)
    db = factory()
    try:
        service = _build_service(db)
        import asyncio

        user = asyncio.run(
            service.create_admin(login=args.login, password=password, trace_id=uuid.uuid4().hex)
        )
        print(f"已创建管理员: login={user.login} id={user.id}")
        return 0
    except Exception as exc:  # AuthError 等
        code = getattr(exc, "code", type(exc).__name__)
        message = getattr(exc, "message", str(exc))
        print(f"初始化失败: {code}: {message}", file=sys.stderr)
        return 1
    finally:
        db.close()
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
