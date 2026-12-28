"""HTTP 模拟器（W04 / Atlas-02 §M04）：接口兼容性未证实时先行支持。

与真实供应商说同一套 OpenAI 兼容 wire 协议（httpx.MockTransport 注入），
支持故障注入（429、错误 JSON、缺 usage、5xx）与请求记录——AT04 用请求记录
监听商业及搜索出口是否为零。模拟器的探测结论一律标记 simulated（如实）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

from atlas.adapters.model_gateway.openai_compat import OpenAICompatibleAdapter
from atlas.domain.model_gateway import (
    CapabilityProbeRecord,
    ModelCapability,
    ProbeStatus,
)


@dataclass
class FaultSpec:
    """故障注入：kind 决定行为，times 决定注入次数（用尽后恢复正常）。"""

    kind: str  # rate_limit / bad_json / missing_usage / server_error / timeout
    times: int = 1


@dataclass
class SimulatedBackend:
    """可编程模拟后端：默认回复 + 故障队列 + 全量请求记录（出口审计）。"""

    default_text: str = "模拟回复：收到。"
    faults: list[FaultSpec] = field(default_factory=list)
    tool_arguments: str = "{}"
    tool_call_reply: bool = True  # False 时即便请求带 tools 也返回文本（测文本动作提案路径）
    requests: list[httpx.Request] = field(default_factory=list)  # 到达本模拟器的全部请求
    call_count: int = 0

    # -- 故障队列 -----------------------------------------------------------
    def _next_fault(self, kind: str) -> FaultSpec | None:
        for fault in self.faults:
            if fault.kind == kind and fault.times > 0:
                fault.times -= 1
                return fault
        return None

    def inject(self, kind: str, times: int = 1) -> None:
        self.faults.append(FaultSpec(kind=kind, times=times))

    # -- 出口监听 -----------------------------------------------------------
    def egress_log(self) -> list[tuple[str, str]]:
        """(方法, URL) 列表：AT04 据此断言私密请求期间云/搜索出口为零。"""

        return [(request.method, str(request.url)) for request in self.requests]

    # -- wire 协议 -----------------------------------------------------------
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.call_count += 1
        try:
            payload = json.loads(request.content.decode("utf-8")) if request.content else {}
        except (json.JSONDecodeError, ValueError):
            payload = {}

        if self._next_fault("server_error"):
            return httpx.Response(500, json={"error": {"message": "模拟服务错误"}})
        if self._next_fault("rate_limit"):
            return httpx.Response(
                429,
                json={"error": {"message": "模拟限流"}},
                headers={"Retry-After": "1"},
            )
        if self._next_fault("timeout"):
            raise httpx.ReadTimeout("模拟超时", request=request)
        if self._next_fault("auth_error"):
            return httpx.Response(401, json={"error": {"message": "模拟鉴权失败"}})

        if payload.get("stream"):
            return self._stream_response(payload)

        missing_usage = self._next_fault("missing_usage") is not None
        bad_json = self._next_fault("bad_json") is not None

        tools = payload.get("tools") or []
        message: dict[str, Any] = {}
        if tools and self.tool_call_reply:
            first = tools[0] if isinstance(tools[0], dict) else {}
            function = first.get("function") or {}
            message["tool_calls"] = [
                {
                    "id": "call_sim_1",
                    "type": "function",
                    "function": {
                        "name": function.get("name", ""),
                        "arguments": self.tool_arguments,
                    },
                }
            ]
            message["content"] = None
        elif bad_json:
            message["content"] = "{这不是合法 JSON"
        else:
            message["content"] = self.default_text

        body: dict[str, Any] = {
            "id": "chatcmpl-sim",
            "model": payload.get("model", "sim-model"),
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
                }
            ],
        }
        if not missing_usage:
            body["usage"] = {
                "prompt_tokens": 11,
                "completion_tokens": 7,
                "total_tokens": 18,
                "completion_tokens_details": {"reasoning_tokens": 3},
            }
        return httpx.Response(200, json=body)

    def _stream_response(self, payload: dict) -> httpx.Response:
        bad_json = self._next_fault("bad_json") is not None
        chunks: list[str] = []
        if bad_json:
            deltas = ["{这不是", "合法 JSON"]
        else:
            deltas = list(
                self.default_text[i : i + 4] for i in range(0, len(self.default_text), 4)
            ) or ["模拟"]
        for delta in deltas:
            chunks.append(
                json.dumps(
                    {
                        "model": payload.get("model", "sim-model"),
                        "choices": [
                            {"index": 0, "delta": {"content": delta}, "finish_reason": None}
                        ],
                    },
                    ensure_ascii=False,
                )
            )
        chunks.append(
            json.dumps(
                {
                    "model": payload.get("model", "sim-model"),
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 9, "completion_tokens": 5, "total_tokens": 14},
                },
                ensure_ascii=False,
            )
        )
        body = "".join(f"data: {chunk}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


async def probe_simulated(
    capabilities: list[ModelCapability], provider_id: str
) -> list[CapabilityProbeRecord]:
    """模拟供应商探测：行为验证但结论一律 simulated（不冒充真实能力）。"""

    from datetime import UTC, datetime

    records: list[CapabilityProbeRecord] = []
    now = datetime.now(UTC)
    for capability in capabilities:
        records.append(
            CapabilityProbeRecord(
                provider=provider_id,
                capability=capability,
                status=ProbeStatus.SIMULATED,
                detail="模拟器行为验证（非真实供应商能力）",
                measured_at=now,
            )
        )
    return records


def build_simulated_adapter(
    *, provider_id: str, base_url: str, model_id: str, backend: SimulatedBackend | None = None
) -> tuple[OpenAICompatibleAdapter, SimulatedBackend]:
    """构造模拟适配器：返回（适配器, 后端），后端用于故障注入与出口监听。"""

    backend = backend or SimulatedBackend()
    adapter = OpenAICompatibleAdapter(
        provider_id=provider_id,
        base_url=base_url,
        api_key="simulated-key",
        transport=backend.transport(),
        probe_model=model_id,
    )
    return adapter, backend
