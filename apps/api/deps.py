"""FastAPI 依赖：请求作用域的 DB 会话、认证服务、当前会话与 CSRF 守卫。"""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy.orm import Session as DbSession

from apps.api.config import Settings
from apps.api.errors import ApiError
from apps.api.security import csrf_token_matches, is_same_origin, read_session_token
from atlas.adapters.knowledge.repository import SqlMemoryRepository
from atlas.adapters.knowledge.shiye_mcp import ShiyeMcpSource
from atlas.adapters.knowledge.unavailable import UnavailableKnowledgeSource
from atlas.adapters.learning.repository import SqlLessonRepository
from atlas.adapters.model_config.repository import (
    SqlModelProviderRepository,
    SqlModelRouteRepository,
)
from atlas.adapters.repositories import (
    SqlApprovalRepository,
    SqlArtifactRepository,
    SqlAuditSink,
    SqlIdempotencyRepository,
    SqlLoginAttemptRepository,
    SqlOperationRepository,
    SqlProjectRepository,
    SqlRunRepository,
    SqlSessionRepository,
    SqlTaskEventRepository,
    SqlTaskRepository,
    SqlUserRepository,
)
from atlas.adapters.scheduling.repository import (
    SqlNotificationRepository,
    SqlScheduleRepository,
)
from atlas.application.approval import ApprovalService
from atlas.application.artifact import ArtifactService
from atlas.application.auth import AuthError, AuthService
from atlas.application.knowledge import KnowledgeService
from atlas.application.learning import LearningService
from atlas.application.model_config import ModelConfigService
from atlas.application.project import ProjectService
from atlas.application.scheduling import NotificationService, ScheduleService
from atlas.application.task import TaskService
from atlas.domain.auth import SessionPolicy
from atlas.ports.auth import SessionRecord
from atlas.ports.knowledge import KnowledgeSourcePort


@dataclass
class RequestScope:
    settings: Settings
    db: DbSession
    auth: AuthService
    tasks: TaskService
    approvals: ApprovalService
    artifacts: ArtifactService
    projects: ProjectService
    knowledge: KnowledgeService
    schedules: ScheduleService
    lessons: LearningService
    models: ModelConfigService
    notifications: NotificationService
    trace_id: str


def build_policy(settings: Settings) -> SessionPolicy:
    return SessionPolicy(
        idle_seconds=settings.session_idle_seconds,
        absolute_seconds=settings.session_absolute_seconds,
        reauth_window_seconds=settings.reauth_window_seconds,
        max_login_failures=settings.rate_limit_max_failures,
        failure_window_seconds=settings.rate_limit_window_seconds,
    )


def get_scope(request: Request) -> Generator[RequestScope, None, None]:
    state = request.app.state
    db: DbSession = state.session_factory()
    try:
        auth = AuthService(
            users=SqlUserRepository(db),
            sessions=SqlSessionRepository(db),
            attempts=SqlLoginAttemptRepository(db),
            audit=SqlAuditSink(db),
            hasher=state.hasher,
            clock=state.clock,
            policy=build_policy(state.settings),
        )
        task_service = TaskService(
            tasks=SqlTaskRepository(db),
            events=SqlTaskEventRepository(db),
            idempotency=SqlIdempotencyRepository(db),
            projects=SqlProjectRepository(db),
            runs=SqlRunRepository(db),
            clock=state.clock,
            db=db,
            # A01：核查命令同步 UNKNOWN 操作账本并写审计
            operations=SqlOperationRepository(db),
            audit=SqlAuditSink(db),
        )
        approval_service = ApprovalService(
            tasks=SqlTaskRepository(db),
            approvals=SqlApprovalRepository(db),
            operations=SqlOperationRepository(db),
            task_service=task_service,
            audit=SqlAuditSink(db),
            clock=state.clock,
            db=db,
            password_verifier=lambda user_id, password: auth.verify_password(
                user_id=user_id, password=password
            ),
        )
        artifact_service = ArtifactService(
            artifacts=SqlArtifactRepository(db),
            projects=SqlProjectRepository(db),
            idempotency=SqlIdempotencyRepository(db),
            store=state.store,
            clock=state.clock,
            db=db,
        )
        project_service = ProjectService(
            projects=SqlProjectRepository(db),
            artifacts=SqlArtifactRepository(db),
            tasks=SqlTaskRepository(db),
            idempotency=SqlIdempotencyRepository(db),
            clock=state.clock,
            db=db,
        )
        # W06 知识源：端点与令牌文件齐备 → 拾页 MCP 真实适配；否则诚实拒绝
        # （KB_SOURCE_UNAVAILABLE），绝不以合成资料冒充真实数据（ADR-0010）。
        kb_source: KnowledgeSourcePort
        if state.settings.kb_endpoint and state.settings.kb_token_file:
            kb_source = ShiyeMcpSource(
                endpoint=state.settings.kb_endpoint, token_file=state.settings.kb_token_file
            )
        else:
            kb_source = UnavailableKnowledgeSource()
        knowledge_service = KnowledgeService(
            source=kb_source,
            memories=SqlMemoryRepository(db),
            draft_store=state.knowledge_draft_store,
            confirmed_store=state.knowledge_confirmed_store,
        )
        schedule_repo = SqlScheduleRepository(db)
        schedule_service = ScheduleService(
            schedules=schedule_repo,
            projects=SqlProjectRepository(db),
            idempotency=SqlIdempotencyRepository(db),
            clock=state.clock,
            db=db,
        )
        notification_service = NotificationService(
            notifications=SqlNotificationRepository(db),
            clock=state.clock,
            db=db,
        )
        lesson_service = LearningService(
            lessons=SqlLessonRepository(db),
            projects=SqlProjectRepository(db),
            idempotency=SqlIdempotencyRepository(db),
            clock=state.clock,
            db=db,
        )
        model_config_service = ModelConfigService(
            providers=SqlModelProviderRepository(db),
            routes=SqlModelRouteRepository(db),
            idempotency=SqlIdempotencyRepository(db),
            providers_config_path=state.settings.model_providers_config,
            routing_log_path=state.settings.model_routing_log_path,
            clock=state.clock,
            db=db,
        )
        yield RequestScope(
            settings=state.settings,
            db=db,
            auth=auth,
            tasks=task_service,
            approvals=approval_service,
            artifacts=artifact_service,
            projects=project_service,
            knowledge=knowledge_service,
            schedules=schedule_service,
            lessons=lesson_service,
            models=model_config_service,
            notifications=notification_service,
            trace_id=getattr(request.state, "trace_id", ""),
        )
    finally:
        db.close()


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _map_auth_error(exc: AuthError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message, retryable=exc.retryable, details=exc.details)


async def current_session(
    request: Request, scope: RequestScope = Depends(get_scope)
) -> SessionRecord:
    """认证依赖：Cookie 令牌 → 会话记录。无效/过期/已撤销一律 401。"""
    token = read_session_token(request)
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "未登录或会话已失效")
    try:
        record = await scope.auth.authenticate(token, trace_id=scope.trace_id)
    except AuthError as exc:
        raise _map_auth_error(exc) from exc
    await scope.auth.touch_if_stale(record)
    return record


async def csrf_guard(request: Request, scope: RequestScope = Depends(get_scope)) -> SessionRecord:
    """写请求守卫：同源 + CSRF 令牌（与会话绑定摘要一致）。"""
    record = await current_session(request, scope)
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return record
    if not is_same_origin(request, scope.settings.public_origin):
        raise ApiError(403, "ORIGIN_MISMATCH", "跨源请求被拒绝")
    if not csrf_token_matches(request, record.csrf_hash):
        raise ApiError(403, "CSRF_FAILED", "CSRF 校验失败")
    return record
