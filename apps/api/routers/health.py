"""健康与脱敏状态路由。

/livez   进程存活（无依赖检查，匿名）
/readyz  数据库与迁移检查（匿名，最小存活探针）
/api/v1/health  需身份：脱敏服务状态（布尔集成标志，绝不下发明文配置）
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import text

from apps.api.deps import RequestScope, current_session, get_scope
from apps.api.errors import ApiError
from atlas.ports.auth import SessionRecord

router = APIRouter(tags=["health"])
probe_router = APIRouter(tags=["probes"])


@probe_router.get("/livez")
async def livez() -> dict:
    return {"status": "live"}


@probe_router.get("/readyz")
async def readyz(scope: RequestScope = Depends(get_scope)) -> dict:
    try:
        scope.db.execute(text("SELECT 1"))
        version = scope.db.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
    except Exception as exc:
        raise ApiError(503, "DEPENDENCY_UNAVAILABLE", "依赖不可用", retryable=True) from exc
    if version is None:
        raise ApiError(503, "MIGRATION_PENDING", "数据库迁移未完成", retryable=True)
    return {"status": "ready", "schema_version": version}


@router.get("/api/v1/health")
async def health(
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    settings = scope.settings
    return {
        "status": "ok",
        "version": "0.1.0",
        "tz": settings.tz,
        # 只暴露是否配置的布尔值；密钥、地址与令牌一律不下发
        "integrations": {
            "spark": bool(settings.spark_base_url),
            "kb": bool(settings.kb_endpoint),
            "executor": bool(settings.executor_endpoint),
        },
    }
