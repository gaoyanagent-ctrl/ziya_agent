"""模型配置路由（W16 契约）。

GET    /api/v1/models/providers            供应商列表（首次访问触发 JSON 引导种子）
POST   /api/v1/models/providers            创建供应商（CSRF + 必须 Idempotency-Key）
PATCH  /api/v1/models/providers/{id}       更新供应商（CSRF；密钥只改路径）
DELETE /api/v1/models/providers/{id}       删除供应商（被路由引用 → 409）
GET    /api/v1/models/routes               用途路由列表
PUT    /api/v1/models/routes               路由 upsert（provider/model 一致性校验）
DELETE /api/v1/models/routes/{purpose}     删除用途路由
GET    /api/v1/models/effective            默认用途 → 生效路由视图
GET    /api/v1/models/routing-log          路由日志尾部（只读；上限 200 行）

诚实标记：密钥只以文件路径出现，API 绝不读取/回显密钥内容；运行时按用途
路由分派待 worker 图编排批次（问题清单 #31）。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict

from apps.api.deps import RequestScope, csrf_guard, current_session, get_scope
from apps.api.errors import ApiError
from atlas.domain.model_config import ModelConfigError
from atlas.ports.auth import SessionRecord

router = APIRouter(prefix="/api/v1/models", tags=["models"])


class CreateProviderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_id: str
    kind: str = "cloud"
    base_url: str
    models: list[str]
    api_key_file: str = ""
    quality_score: float = 0.0
    available: bool = True
    price: dict | None = None
    simulated: bool = False
    notes: str = ""


class UpdateProviderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str | None = None
    base_url: str | None = None
    models: list[str] | None = None
    api_key_file: str | None = None
    quality_score: float | None = None
    available: bool | None = None
    price: dict | None = None
    simulated: bool | None = None
    notes: str | None = None


class RouteUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str
    provider_id: str
    model_id: str | None = None


def _map_error(exc: ModelConfigError) -> ApiError:
    return ApiError(exc.status, exc.code, exc.message)


def _require_idempotency(key: str | None) -> str:
    if not key or not key.strip():
        raise ApiError(400, "IDEMPOTENCY_KEY_REQUIRED", "该操作必须携带 Idempotency-Key 头")
    return key.strip()


@router.get("/providers")
async def list_providers(
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    await scope.models.bootstrap(record.user_id)
    return {"providers": await scope.models.list_providers(record.user_id)}


@router.post("/providers", status_code=201)
async def create_provider(
    body: CreateProviderRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    try:
        return await scope.models.create_provider(
            owner_id=record.user_id,
            body=body.model_dump(),
            idempotency_key=_require_idempotency(idempotency_key),
        )
    except ModelConfigError as exc:
        raise _map_error(exc) from exc


@router.patch("/providers/{provider_id}")
async def update_provider(
    provider_id: str,
    body: UpdateProviderRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        patch = {key: value for key, value in body.model_dump().items() if value is not None}
        return await scope.models.update_provider(
            owner_id=record.user_id, provider_id=provider_id, body=patch
        )
    except ModelConfigError as exc:
        raise _map_error(exc) from exc


@router.delete("/providers/{provider_id}", status_code=204)
async def delete_provider(
    provider_id: str,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
) -> None:
    try:
        await scope.models.delete_provider(owner_id=record.user_id, provider_id=provider_id)
    except ModelConfigError as exc:
        raise _map_error(exc) from exc


@router.get("/routes")
async def list_routes(
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    return {"routes": await scope.models.list_routes(record.user_id)}


@router.put("/routes")
async def upsert_route(
    body: RouteUpsertRequest,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    try:
        return await scope.models.upsert_route(owner_id=record.user_id, body=body.model_dump())
    except ModelConfigError as exc:
        raise _map_error(exc) from exc


@router.delete("/routes/{purpose}", status_code=204)
async def delete_route(
    purpose: str,
    record: SessionRecord = Depends(csrf_guard),
    scope: RequestScope = Depends(get_scope),
) -> None:
    try:
        await scope.models.delete_route(owner_id=record.user_id, purpose=purpose)
    except ModelConfigError as exc:
        raise _map_error(exc) from exc


@router.get("/effective")
async def effective_routes(
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    await scope.models.bootstrap(record.user_id)
    return {"routes": await scope.models.effective_routes(record.user_id)}


@router.get("/routing-log")
async def routing_log(
    limit: int = 50,
    record: SessionRecord = Depends(current_session),
    scope: RequestScope = Depends(get_scope),
) -> dict:
    return {"entries": await scope.models.routing_log(limit=limit)}
