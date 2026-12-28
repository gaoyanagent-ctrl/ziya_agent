"""OpenAI 兼容协议适配器（W04）：真实 Spark 与 HTTP 模拟器共用 wire 协议代码。

覆盖 /v1/chat/completions 的生成、SSE 流式、tools 与 response_format=json_object；
供应商 HTTP 细节在此层映射为领域错误码（ADR-0007 第 7 条）。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence

import httpx

from atlas.domain.model_gateway import (
    CapabilityProbeRecord,
    GatewayError,
    GatewayErrorCode,
    ModelCapability,
    ProbeStatus,
)
from atlas.ports.model_gateway import ProviderGeneration, ProviderStreamEvent


def map_http_error(
    status_code: int, body_text: str, *, retry_after: str | None = None
) -> GatewayError:
    """供应商 HTTP 错误 → 网关错误映射表（错误信息截断，避免放大外部内容）。"""

    message = ""
    try:
        data = json.loads(body_text)
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            message = str(err.get("message", ""))
    except (json.JSONDecodeError, TypeError, ValueError):
        pass
    details: dict = {"status": status_code, "provider_message": message[:500]}
    if retry_after:
        details["retry_after"] = retry_after

    if status_code in (401, 403):
        return GatewayError(
            GatewayErrorCode.PROVIDER_UNAVAILABLE,
            f"供应商鉴权失败或模型未授权（{status_code}）",
            retryable=False,
            details=details,
        )
    if status_code == 429:
        return GatewayError(GatewayErrorCode.RATE_LIMITED, "供应商限流（429）", details=details)
    if status_code in (408, 504):
        return GatewayError(
            GatewayErrorCode.TIMEOUT, f"供应商超时（{status_code}）", details=details
        )
    if status_code >= 500:
        return GatewayError(
            GatewayErrorCode.PROVIDER_UNAVAILABLE,
            f"供应商服务错误（{status_code}）",
            details=details,
        )
    return GatewayError(
        GatewayErrorCode.PROVIDER_UNAVAILABLE,
        f"供应商返回错误（{status_code}）",
        retryable=False,
        details=details,
    )


class OpenAICompatibleAdapter:
    """OpenAI 兼容适配器。

    transport 可注入（httpx.MockTransport）：真实供应商用默认传输，模拟器注入模拟后端。
    api_key 由调用方从密钥文件读出后传入；本类不在任何异常/日志中携带其值。
    """

    def __init__(
        self,
        *,
        provider_id: str,
        base_url: str,
        api_key: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
        probe_model: str = "",
    ):
        self._provider_id = provider_id
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._transport = transport
        self._probe_model = probe_model
        self._client: httpx.AsyncClient | None = None

    @property
    def provider_id(self) -> str:
        return self._provider_id

    def _client_obj(self) -> httpx.AsyncClient:
        if self._client is None:
            headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
            self._client = httpx.AsyncClient(
                base_url=self._base_url, headers=headers, transport=self._transport
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @staticmethod
    def _payload_base(
        model_id: str,
        messages: Sequence[dict],
        tools: Sequence[dict] | None,
        json_mode: bool,
        max_tokens: int | None,
        extra_instructions: str,
    ) -> dict:
        merged = list(messages)
        if extra_instructions:
            merged.append({"role": "system", "content": extra_instructions})
        payload: dict = {"model": model_id, "messages": merged}
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("parameters", {}),
                    },
                }
                for t in tools
            ]
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        if max_tokens:
            payload["max_tokens"] = max_tokens
        return payload

    async def generate(
        self,
        *,
        model_id: str,
        messages: Sequence[dict],
        tools: Sequence[dict] | None,
        json_mode: bool,
        timeout_seconds: float,
        max_tokens: int | None,
        extra_instructions: str = "",
    ) -> ProviderGeneration:
        payload = self._payload_base(
            model_id, messages, tools, json_mode, max_tokens, extra_instructions
        )
        client = self._client_obj()
        try:
            resp = await client.post("/v1/chat/completions", json=payload, timeout=timeout_seconds)
        except httpx.TimeoutException as exc:
            raise GatewayError(
                GatewayErrorCode.TIMEOUT, "供应商响应超时", details={"model": model_id}
            ) from exc
        except httpx.HTTPError as exc:
            raise GatewayError(
                GatewayErrorCode.PROVIDER_UNAVAILABLE,
                f"供应商连接失败：{type(exc).__name__}",
                details={"model": model_id},
            ) from exc

        if resp.status_code != 200:
            raise map_http_error(
                resp.status_code, resp.text, retry_after=resp.headers.get("Retry-After")
            )

        try:
            data = resp.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise GatewayError(
                GatewayErrorCode.PROVIDER_UNAVAILABLE, "供应商返回非 JSON 响应体", retryable=True
            ) from exc
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("choices"), list)
            or not data["choices"]
        ):
            raise GatewayError(
                GatewayErrorCode.PROVIDER_UNAVAILABLE, "供应商响应缺少 choices", retryable=True
            )

        choice = data["choices"][0]
        message = choice.get("message") or {}
        tool_calls = self._parse_tool_calls(message.get("tool_calls"))
        return ProviderGeneration(
            text=message.get("content"),
            tool_calls=tool_calls,
            raw_usage=data.get("usage") if isinstance(data.get("usage"), dict) else None,
            finish_reason=str(choice.get("finish_reason") or ""),
            model_id=str(data.get("model") or model_id),
        )

    @staticmethod
    def _parse_tool_calls(raw: object) -> tuple[dict, ...]:
        if not isinstance(raw, list):
            return ()
        calls: list[dict] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            function = item.get("function") or {}
            name = str(function.get("name") or "")
            arguments = function.get("arguments") or "{}"
            try:
                args = json.loads(arguments) if isinstance(arguments, str) else arguments
            except (json.JSONDecodeError, ValueError):
                # 原生工具调用参数非法 JSON：交网关按格式错误处理（修正最多一次）
                raise GatewayError(
                    GatewayErrorCode.INVALID_OUTPUT_FORMAT,
                    "供应商原生工具调用参数非 JSON",
                    details={"tool": name},
                ) from None
            calls.append(
                {
                    "id": str(item.get("id") or ""),
                    "name": name,
                    "args": args if isinstance(args, dict) else {},
                }
            )
        return tuple(calls)

    async def stream(
        self,
        *,
        model_id: str,
        messages: Sequence[dict],
        tools: Sequence[dict] | None,
        json_mode: bool,
        timeout_seconds: float,
        max_tokens: int | None,
    ) -> AsyncIterator[ProviderStreamEvent]:
        payload = self._payload_base(model_id, messages, tools, json_mode, max_tokens, "")
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
        client = self._client_obj()
        try:
            async with client.stream(
                "POST", "/v1/chat/completions", json=payload, timeout=timeout_seconds
            ) as resp:
                if resp.status_code != 200:
                    body = await resp.aread()
                    raise map_http_error(
                        resp.status_code,
                        body.decode("utf-8", "replace"),
                        retry_after=resp.headers.get("Retry-After"),
                    )
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data_str = line[len("data:") :].strip()
                    if not data_str:
                        continue
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except (json.JSONDecodeError, ValueError):
                        raise GatewayError(
                            GatewayErrorCode.PROVIDER_UNAVAILABLE,
                            "流式响应块非 JSON",
                            retryable=True,
                        ) from None
                    yield self._stream_event(chunk, model_id)
        except httpx.TimeoutException as exc:
            raise GatewayError(GatewayErrorCode.TIMEOUT, "供应商流式响应超时") from exc
        except httpx.HTTPError as exc:
            raise GatewayError(
                GatewayErrorCode.PROVIDER_UNAVAILABLE, f"供应商流式连接失败：{type(exc).__name__}"
            ) from exc

    @staticmethod
    def _stream_event(chunk: dict, model_id: str) -> ProviderStreamEvent:
        choices = chunk.get("choices") or []
        usage = chunk.get("usage")
        if not choices:
            return ProviderStreamEvent(
                raw_usage=usage if isinstance(usage, dict) else None,
                model_id=str(chunk.get("model") or model_id),
            )
        choice = choices[0]
        delta = choice.get("delta") or {}
        tool_call: dict | None = None
        raw_calls = delta.get("tool_calls")
        if isinstance(raw_calls, list) and raw_calls:
            fragment = raw_calls[0] if isinstance(raw_calls[0], dict) else {}
            function = fragment.get("function") or {}
            tool_call = {
                "id": str(fragment.get("id") or ""),
                "name": str(function.get("name") or ""),
                "arguments": function.get("arguments") or "",
            }
        return ProviderStreamEvent(
            delta=str(delta.get("content") or ""),
            tool_call=tool_call,
            raw_usage=usage if isinstance(usage, dict) else None,
            finish_reason=str(choice.get("finish_reason") or ""),
            model_id=str(chunk.get("model") or model_id),
        )

    async def probe(self, capabilities: Sequence[ModelCapability]) -> list[CapabilityProbeRecord]:
        """能力探测：逐项实测记录（Atlas-02 §M04）。视觉/上下文上限/限流默认不压测。"""

        from datetime import UTC, datetime

        records: list[CapabilityProbeRecord] = []
        now = datetime.now(UTC)

        async def record(capability: ModelCapability, status: ProbeStatus, detail: str) -> None:
            records.append(
                CapabilityProbeRecord(
                    provider=self._provider_id,
                    capability=capability,
                    status=status,
                    detail=detail,
                    measured_at=now,
                )
            )

        for capability in capabilities:
            if capability is ModelCapability.GENERATE:
                try:
                    generation = await self.generate(
                        model_id=self._probe_model,
                        messages=[{"role": "user", "content": "回复两个字：收到"}],
                        tools=None,
                        json_mode=False,
                        timeout_seconds=30.0,
                        max_tokens=64,
                    )
                    await record(
                        capability,
                        ProbeStatus.PASS,
                        f"生成正常，finish_reason={generation.finish_reason}",
                    )
                except GatewayError as exc:
                    await record(capability, ProbeStatus.FAIL, f"{exc.code}: {exc.message}")
            elif capability is ModelCapability.STREAM:
                try:
                    chunks = [
                        event
                        async for event in self.stream(
                            model_id=self._probe_model,
                            messages=[{"role": "user", "content": "数到三"}],
                            tools=None,
                            json_mode=False,
                            timeout_seconds=30.0,
                            max_tokens=64,
                        )
                    ]
                    deltas = sum(1 for event in chunks if event.delta)
                    await record(
                        capability,
                        ProbeStatus.PASS,
                        f"流式正常，{len(chunks)} 块（含 delta {deltas}）",
                    )
                except GatewayError as exc:
                    await record(capability, ProbeStatus.FAIL, f"{exc.code}: {exc.message}")
            elif capability is ModelCapability.JSON_MODE:
                try:
                    generation = await self.generate(
                        model_id=self._probe_model,
                        messages=[{"role": "user", "content": '返回 JSON 对象 {"ok": true}'}],
                        tools=None,
                        json_mode=True,
                        timeout_seconds=30.0,
                        max_tokens=128,
                    )
                    json.loads(generation.text or "")
                    await record(capability, ProbeStatus.PASS, "json_object 模式返回合法 JSON")
                except GatewayError as exc:
                    await record(capability, ProbeStatus.FAIL, f"{exc.code}: {exc.message}")
                except (json.JSONDecodeError, ValueError):
                    await record(capability, ProbeStatus.FAIL, "json_object 模式返回非 JSON")
            elif capability is ModelCapability.TOOL_CALLS:
                try:
                    generation = await self.generate(
                        model_id=self._probe_model,
                        messages=[{"role": "user", "content": "请调用工具查询北京天气"}],
                        tools=[
                            {
                                "name": "get_weather",
                                "description": "查询城市天气",
                                "parameters": {
                                    "type": "object",
                                    "properties": {"city": {"type": "string"}},
                                    "required": ["city"],
                                },
                            }
                        ],
                        json_mode=False,
                        timeout_seconds=30.0,
                        max_tokens=256,
                    )
                    await record(
                        capability,
                        ProbeStatus.PASS if generation.tool_calls else ProbeStatus.FAIL,
                        "原生工具调用生效" if generation.tool_calls else "未返回 tool_calls",
                    )
                except GatewayError as exc:
                    await record(capability, ProbeStatus.FAIL, f"{exc.code}: {exc.message}")
            elif capability is ModelCapability.VISION:
                await record(
                    capability,
                    ProbeStatus.UNVERIFIED,
                    "未探测：视觉输入路径复杂，避免放大消耗（如实标记）",
                )
            elif capability is ModelCapability.CONTEXT_LENGTH:
                await record(
                    capability,
                    ProbeStatus.UNVERIFIED,
                    "未压测：上限未知时避免 hammering（issue #3）；预算按保守口径设计",
                )
            elif capability is ModelCapability.RATE_LIMIT:
                await record(
                    capability,
                    ProbeStatus.UNVERIFIED,
                    "未压测：限流行为未知，避免 hammering（issue #3）",
                )
        return records
