"""模型配置应用服务（W16）：供应商管理、用途路由偏好、引导种子与路由日志。

纪律：
- 密钥只以文件路径出现；本服务绝不读取密钥文件内容；
- DB 为准 + JSON 引导：表空时用受信配置（deploy/model-providers.json）种子导入；
- 路由是「偏好」：最终选择仍经 W04 隐私过滤与质量排序，不能把私有任务
  强制路由到云供应商；
- 删除被路由引用的供应商 → 409 PROVIDER_IN_USE（阻断而非静默改路由）。

诚实标记：provider_specs() 供网关消费；worker 图编排按用途路由分派待后续
批次落地（见问题清单 #31）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from sqlalchemy.orm import Session

from atlas.adapters.model_gateway.registry import load_registry
from atlas.application.task import IDEMPOTENCY_RETENTION, request_hash
from atlas.domain.model_config import (
    DEFAULT_PURPOSES,
    ModelConfigError,
    validate_api_key_file,
    validate_base_url,
    validate_kind,
    validate_models,
    validate_notes,
    validate_price,
    validate_provider_id,
    validate_purpose,
    validate_quality,
)
from atlas.domain.model_gateway import PriceSpec, ProviderKind, ProviderSpec
from atlas.ports.auth import Clock
from atlas.ports.model_config import (
    ModelProviderRepositoryPort,
    ModelRouteRepositoryPort,
    ProviderRecord,
    RouteRecord,
)
from atlas.ports.task import IdempotencyRecord, IdempotencyRepository

logger = logging.getLogger(__name__)

ROUTE_CREATE_PROVIDER = "POST /models/providers"
MAX_ROUTING_LOG_LINES = 200


class ModelConfigService:
    """供应商 CRUD、用途路由与路由日志（API 消费）。"""

    def __init__(
        self,
        *,
        providers: ModelProviderRepositoryPort,
        routes: ModelRouteRepositoryPort,
        idempotency: IdempotencyRepository,
        providers_config_path: str,
        routing_log_path: str,
        clock: Clock,
        db: Session,
    ):
        self._providers = providers
        self._routes = routes
        self._idempotency = idempotency
        self._providers_config_path = providers_config_path
        self._routing_log_path = routing_log_path
        self._clock = clock
        self._db = db

    # -- 引导 --

    async def bootstrap(self, owner_id: str) -> None:
        """表空时用受信 JSON 配置种子导入；失败不阻断（记日志）。"""
        existing = await self._providers.list_for_owner(owner_id)
        if existing:
            return
        try:
            specs = load_registry(self._providers_config_path)
        except (OSError, ValueError) as exc:
            logger.warning("模型配置引导失败（跳过）：%s", exc)
            return
        for spec in specs:
            try:
                await self._providers.add(
                    ProviderRecord(
                        provider_id=spec.provider_id,
                        owner_id=owner_id,
                        kind=str(spec.kind),
                        base_url=spec.base_url,
                        models=list(spec.models),
                        api_key_file=spec.api_key_file,
                        quality_score=spec.quality_score,
                        available=spec.available,
                        price=(
                            {
                                "input": spec.price.input_price,
                                "output": spec.price.output_price,
                                "currency": spec.price.currency,
                                "version": spec.price.version,
                            }
                            if spec.price
                            else None
                        ),
                        simulated=spec.simulated,
                        notes=spec.notes,
                    )
                )
            except Exception as exc:  # noqa: BLE001 —— 引导尽力而为
                logger.warning("种子导入供应商 %s 失败：%s", spec.provider_id, exc)

    # -- 供应商 --

    @staticmethod
    def _to_dict(record: ProviderRecord) -> dict:
        return {
            "provider_id": record.provider_id,
            "kind": record.kind,
            "base_url": record.base_url,
            "models": list(record.models),
            "api_key_file": record.api_key_file,
            "quality_score": record.quality_score,
            "available": record.available,
            "price": record.price,
            "simulated": record.simulated,
            "notes": record.notes,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }

    @staticmethod
    def _normalize_price(price) -> dict | None:
        if price is None:
            return None
        if not isinstance(price, dict):
            raise ModelConfigError("VALIDATION_ERROR", "price 须为对象或 null", 422)
        return validate_price(price)

    async def list_providers(self, owner_id: str) -> list[dict]:
        records = await self._providers.list_for_owner(owner_id)
        return [self._to_dict(item) for item in records]

    async def create_provider(self, *, owner_id: str, body: dict, idempotency_key: str) -> dict:
        provider_id = validate_provider_id(body.get("provider_id", ""))
        digest = request_hash({"provider_id": provider_id, "body": body})
        existing_key = await self._idempotency.get(owner_id, ROUTE_CREATE_PROVIDER, idempotency_key)
        if existing_key is not None:
            if existing_key.request_hash == digest:
                return existing_key.response
            raise ModelConfigError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", 409)
        existing = await self._providers.get(owner_id, provider_id)
        if existing is not None:
            raise ModelConfigError("PROVIDER_EXISTS", "供应商 id 已存在", 409)
        record = ProviderRecord(
            provider_id=provider_id,
            owner_id=owner_id,
            kind=validate_kind(str(body.get("kind", "cloud"))),
            base_url=validate_base_url(str(body.get("base_url", ""))),
            models=validate_models(body.get("models") or []),
            api_key_file=validate_api_key_file(str(body.get("api_key_file", ""))),
            quality_score=validate_quality(body.get("quality_score", 0.0)),
            available=bool(body.get("available", True)),
            price=self._normalize_price(body.get("price")),
            simulated=bool(body.get("simulated", False)),
            notes=validate_notes(str(body.get("notes", ""))),
        )
        saved = await self._providers.add(record)
        response = self._to_dict(saved)
        inserted = await self._idempotency.insert(
            IdempotencyRecord(
                owner_id=owner_id,
                route=ROUTE_CREATE_PROVIDER,
                key=idempotency_key,
                request_hash=digest,
                status_code=201,
                response=response,
                expires_at=self._clock.now() + IDEMPOTENCY_RETENTION,
            )
        )
        if not inserted:
            # 并发同键：返回已有结果或报冲突
            prior = await self._idempotency.get(owner_id, ROUTE_CREATE_PROVIDER, idempotency_key)
            if prior is not None and prior.request_hash == digest:
                return prior.response
            raise ModelConfigError("IDEMPOTENCY_CONFLICT", "幂等键已用于不同内容", 409)
        self._db.commit()
        return response

    async def update_provider(self, *, owner_id: str, provider_id: str, body: dict) -> dict:
        current = await self._providers.get(owner_id, provider_id)
        if current is None:
            raise ModelConfigError("PROVIDER_NOT_FOUND", "供应商不存在或不可见", 404)
        record = ProviderRecord(
            provider_id=provider_id,
            owner_id=owner_id,
            kind=validate_kind(str(body.get("kind", current.kind))),
            base_url=validate_base_url(str(body.get("base_url", current.base_url))),
            models=validate_models(body.get("models") or current.models),
            api_key_file=validate_api_key_file(str(body.get("api_key_file", current.api_key_file))),
            quality_score=validate_quality(body.get("quality_score", current.quality_score)),
            available=bool(body.get("available", current.available)),
            price=self._normalize_price(body["price"]) if "price" in body else current.price,
            simulated=bool(body.get("simulated", current.simulated)),
            notes=validate_notes(str(body.get("notes", current.notes))),
        )
        saved = await self._providers.update(record)
        return self._to_dict(saved)

    async def delete_provider(self, *, owner_id: str, provider_id: str) -> None:
        routes = await self._routes.list_for_owner(owner_id)
        referenced = [route.purpose for route in routes if route.provider_id == provider_id]
        if referenced:
            raise ModelConfigError(
                "PROVIDER_IN_USE",
                f"供应商被用途路由引用：{', '.join(sorted(referenced))}",
                409,
            )
        deleted = await self._providers.delete(owner_id, provider_id)
        if not deleted:
            raise ModelConfigError("PROVIDER_NOT_FOUND", "供应商不存在或不可见", 404)

    # -- 路由 --

    async def list_routes(self, owner_id: str) -> list[dict]:
        records = await self._routes.list_for_owner(owner_id)
        return [
            {"purpose": item.purpose, "provider_id": item.provider_id, "model_id": item.model_id}
            for item in records
        ]

    async def upsert_route(self, *, owner_id: str, body: dict) -> dict:
        purpose = validate_purpose(body.get("purpose", ""))
        provider_id = validate_provider_id(body.get("provider_id", ""))
        provider = await self._providers.get(owner_id, provider_id)
        if provider is None:
            raise ModelConfigError("PROVIDER_NOT_FOUND", "供应商不存在或不可见", 404)
        model_id = body.get("model_id")
        if model_id is not None and str(model_id) not in provider.models:
            raise ModelConfigError(
                "MODEL_NOT_LISTED", f"model_id 不在供应商 {provider_id} 的模型列表中", 422
            )
        saved = await self._routes.upsert(
            RouteRecord(
                purpose=purpose,
                owner_id=owner_id,
                provider_id=provider_id,
                model_id=str(model_id) if model_id is not None else None,
            )
        )
        return {
            "purpose": saved.purpose,
            "provider_id": saved.provider_id,
            "model_id": saved.model_id,
        }

    async def delete_route(self, *, owner_id: str, purpose: str) -> None:
        purpose = validate_purpose(purpose)
        deleted = await self._routes.delete(owner_id, purpose)
        if not deleted:
            raise ModelConfigError("ROUTE_NOT_FOUND", "用途路由不存在", 404)

    async def effective_routes(self, owner_id: str) -> list[dict]:
        """用途 → 供应商视图：路由偏好 + 默认用途清单。"""
        routes = {item.purpose: item for item in await self._routes.list_for_owner(owner_id)}
        providers = {
            item.provider_id: item for item in await self._providers.list_for_owner(owner_id)
        }
        result = []
        for purpose in DEFAULT_PURPOSES:
            route = routes.get(purpose)
            provider = providers.get(route.provider_id) if route else None
            result.append(
                {
                    "purpose": purpose,
                    "provider_id": route.provider_id if route else None,
                    "model_id": route.model_id if route else None,
                    "provider_available": bool(provider.available) if provider else None,
                    "provider_kind": provider.kind if provider else None,
                }
            )
        return result

    # -- 路由日志 --

    async def routing_log(self, *, limit: int = 50) -> list[dict]:
        limit = max(1, min(int(limit), MAX_ROUTING_LOG_LINES))
        path = Path(self._routing_log_path)
        try:
            raw = path.read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError):
            return []
        entries: list[dict] = []
        for line in raw[-limit:]:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                entries.append(data)
        return entries

    # -- 网关消费 --

    def provider_specs(self, records: list[ProviderRecord]) -> list[ProviderSpec]:
        """DB 记录 → 网关 ProviderSpec（worker/网关消费入口；诚实标记见模块头）。"""
        specs: list[ProviderSpec] = []
        for record in records:
            price = None
            if isinstance(record.price, dict):
                price = PriceSpec(
                    input_price=record.price.get("input"),
                    output_price=record.price.get("output"),
                    currency=record.price.get("currency"),
                    version=record.price.get("version"),
                )
            specs.append(
                ProviderSpec(
                    provider_id=record.provider_id,
                    kind=ProviderKind(record.kind),
                    base_url=record.base_url,
                    models=tuple(record.models),
                    api_key_file=record.api_key_file,
                    quality_score=record.quality_score,
                    available=record.available,
                    price=price,
                    simulated=record.simulated,
                    notes=record.notes,
                )
            )
        return specs

    async def specs_for_owner(self, owner_id: str) -> list[ProviderSpec]:
        return self.provider_specs(await self._providers.list_for_owner(owner_id))
