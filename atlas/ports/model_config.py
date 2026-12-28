"""模型配置端口（W16）：供应商与路由仓储契约。"""

from __future__ import annotations

from typing import Protocol


class ProviderRecord:
    def __init__(
        self,
        provider_id: str,
        owner_id: str,
        kind: str,
        base_url: str,
        models: list[str],
        api_key_file: str = "",
        quality_score: float = 0.0,
        available: bool = True,
        price: dict | None = None,
        simulated: bool = False,
        notes: str = "",
        created_at: str | None = None,
        updated_at: str | None = None,
    ):
        self.provider_id = provider_id
        self.owner_id = owner_id
        self.kind = kind
        self.base_url = base_url
        self.models = models
        self.api_key_file = api_key_file
        self.quality_score = quality_score
        self.available = available
        self.price = price
        self.simulated = simulated
        self.notes = notes
        self.created_at = created_at
        self.updated_at = updated_at


class RouteRecord:
    def __init__(self, purpose: str, owner_id: str, provider_id: str, model_id: str | None = None):
        self.purpose = purpose
        self.owner_id = owner_id
        self.provider_id = provider_id
        self.model_id = model_id


class ModelProviderRepositoryPort(Protocol):
    async def add(self, record: ProviderRecord) -> ProviderRecord: ...
    async def get(self, owner_id: str, provider_id: str) -> ProviderRecord | None: ...
    async def list_for_owner(self, owner_id: str) -> list[ProviderRecord]: ...
    async def update(self, record: ProviderRecord) -> ProviderRecord: ...
    async def delete(self, owner_id: str, provider_id: str) -> bool: ...


class ModelRouteRepositoryPort(Protocol):
    async def upsert(self, record: RouteRecord) -> RouteRecord: ...
    async def get(self, owner_id: str, purpose: str) -> RouteRecord | None: ...
    async def list_for_owner(self, owner_id: str) -> list[RouteRecord]: ...
    async def delete(self, owner_id: str, purpose: str) -> bool: ...
