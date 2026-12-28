"""FastAPI 应用入口（apps/api）。

职责：JSON 日志、trace_id 中间件、契约异常处理、应用状态装配
（DB 会话工厂、口令哈希器、时钟、配置）。
日志纪律：绝不记录请求体、Cookie、口令或令牌。
"""

from __future__ import annotations

import json
import logging
import sys
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from apps.api.config import Settings
from apps.api.errors import ApiError
from apps.api.routers import approvals as approvals_router
from apps.api.routers import artifacts as artifacts_router
from apps.api.routers import health, sessions, tasks
from apps.api.routers import knowledge as knowledge_router
from apps.api.routers import lessons as lessons_router
from apps.api.routers import models as models_router
from apps.api.routers import notifications as notifications_router
from apps.api.routers import projects as projects_router
from apps.api.routers import schedules as schedules_router
from atlas.adapters.clock import SystemClock
from atlas.adapters.db import make_engine, make_session_factory
from atlas.adapters.hashing import Argon2PasswordHasher
from atlas.adapters.storage import LocalObjectStore


class JsonFormatter(logging.Formatter):
    """单行 JSON 日志；trace_id 仅通过 extra 传入，绝不读取请求体。"""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        trace_id = getattr(record, "trace_id", None)
        if trace_id:
            payload["trace_id"] = trace_id
        return json.dumps(payload, ensure_ascii=False)


_logging_configured = False


def setup_logging(level: str = "INFO") -> None:
    """幂等日志初始化：重复调用不叠加 handler（测试多 app 场景）。"""
    global _logging_configured
    if _logging_configured:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    _logging_configured = True


class TraceMiddleware(BaseHTTPMiddleware):
    """为每个请求分配 trace_id（可复用入站 x-trace-id），记录脱敏访问日志。"""

    async def dispatch(self, request: Request, call_next):
        trace_id = request.headers.get("x-trace-id") or uuid.uuid4().hex
        request.state.trace_id = trace_id
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["x-trace-id"] = trace_id
        elapsed_ms = (time.perf_counter() - started) * 1000
        logging.getLogger("atlas.access").info(
            "%s %s -> %d (%.1fms)",
            request.method,
            request.url.path,
            response.status_code,
            elapsed_ms,
            extra={"trace_id": trace_id},
        )
        return response


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        trace_id = getattr(request.state, "trace_id", "")
        return JSONResponse(
            status_code=exc.status,
            content=exc.body(trace_id),
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # 契约：422；绝不回显请求输入（可能含口令等敏感字段），只给出位置与类型
        trace_id = getattr(request.state, "trace_id", "")
        body: dict[str, object] = {
            "code": "VALIDATION_ERROR",
            "message": "请求参数校验失败",
            "trace_id": trace_id,
            "retryable": False,
            "details": {
                "errors": [
                    {"loc": list(err.get("loc", [])), "type": err.get("type", "")}
                    for err in exc.errors()
                ]
            },
        }
        return JSONResponse(status_code=422, content=body)

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        trace_id = getattr(request.state, "trace_id", "")
        logging.getLogger("atlas.error").exception(
            "未处理异常", exc_info=exc, extra={"trace_id": trace_id}
        )
        body: dict[str, object] = {
            "code": "INTERNAL_ERROR",
            "message": "内部服务错误",
            "trace_id": trace_id,
            "retryable": False,
            "details": {},
        }
        return JSONResponse(status_code=500, content=body)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # W03 起在此管理引擎 dispose 等生命周期资源
        yield

    app = FastAPI(title="Atlas API", version="0.1.0", lifespan=lifespan)
    engine = make_engine(settings.database_url)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.hasher = Argon2PasswordHasher()
    app.state.clock = SystemClock()
    # 成果文件卷（W10）：禁止经 HTTP 直接映射，下载一律走鉴权接口
    app.state.store = LocalObjectStore(settings.artifact_root)
    # W06 笔记草稿与确认回执的进程内共享存储（单进程部署；多 worker 限制见 ADR-0010）
    app.state.knowledge_draft_store = {}
    app.state.knowledge_confirmed_store = {}

    setup_logging(settings.log_level)
    app.add_middleware(TraceMiddleware)
    register_exception_handlers(app)

    app.include_router(sessions.router)
    app.include_router(tasks.router)
    app.include_router(approvals_router.router)
    app.include_router(artifacts_router.router)
    app.include_router(projects_router.router)
    app.include_router(knowledge_router.router)
    app.include_router(schedules_router.router)
    app.include_router(lessons_router.router)
    app.include_router(models_router.router)
    app.include_router(notifications_router.router)
    app.include_router(health.probe_router)
    app.include_router(health.router)

    # W12 骨架：前端构建产物存在时挂载 SPA（注册顺序在全部 API 路由之后）。
    # 静态资源直接回文件；未知前端路径回 index.html（客户端路由）；
    # api/ 前缀保持契约 404 JSON，不落入 SPA 回退。
    web_dist = Path(__file__).resolve().parents[2] / "apps" / "web" / "dist"
    if (web_dist / "index.html").exists():
        dist_resolved = web_dist.resolve()

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise ApiError(404, "NOT_FOUND", "资源不存在")
            candidate = (web_dist / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(dist_resolved):
                return FileResponse(candidate)
            return FileResponse(web_dist / "index.html")

    return app


# 模块级应用：供 uvicorn apps.api.main:app 与容器镜像使用；
# 测试通过 create_app(Settings(...)) 构造独立实例，不受此默认配置影响。
app = create_app()
