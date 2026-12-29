"""W19 单元测试：多轮对话图 w19-chat（流式 delta + 历史累积 + 诚实回退）。"""

from __future__ import annotations

import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from atlas.domain.model_gateway import DataLevel, ModelResult, StreamChunk
from atlas.graphs import registry
from atlas.graphs.chat import (
    CHAT_STEP_ID,
    W19_CHAT_GRAPH_VERSION,
    build_chat_multiturn_graph,
)
from atlas.graphs.runtime import CONTROL_OK, GraphRuntime

pytestmark = pytest.mark.unit


class RecordingRuntime(GraphRuntime):
    def __init__(self, gateway, *, control: str = CONTROL_OK, allowed=frozenset()):
        # dataclass 字段默认值会成为实例属性遮蔽子类方法，这里显式接线
        super().__init__(emit_step=self.emit_step, check_control=self.check_control)
        self.chat_gateway = gateway
        self.chat_allowed_targets = allowed
        self.events: list[dict] = []

    async def check_control(self) -> str:
        return CONTROL_OK

    async def emit_step(self, event: dict) -> None:  # type: ignore[override]
        self.events.append(event)


class FakeStreamGateway:
    """流式契约替身：记录请求；按预设块序列产出 delta。"""

    def __init__(self, replies: list[list[str]], *, error: Exception | None = None):
        self._replies = replies
        self._error = error
        self._turn = 0
        self.requests = []

    async def stream(self, request):
        self.requests.append(request)
        if self._error is not None:
            raise self._error
        deltas = self._replies[min(self._turn, len(self._replies) - 1)]
        self._turn += 1
        for delta in deltas:
            yield StreamChunk(
                request_id=request.request_id,
                provider="spark",
                model_id="emerald",
                delta=delta,
            )
        yield StreamChunk(
            request_id=request.request_id,
            provider="spark",
            model_id="emerald",
            finish_reason="stop",
        )


class GenerateOnlyGateway:
    """无 stream 能力的网关（诚实回退路径）。"""

    def __init__(self, text: str = "回退回答"):
        self.text = text
        self.requests = []

    async def generate(self, request):
        self.requests.append(request)
        return ModelResult(
            request_id=request.request_id,
            provider="spark",
            model_id="emerald",
            text=self.text,
            finish_reason="stop",
        )


def _turn_state(task_id: str, run_id: str, goal: str, history: list[dict], turn: int) -> dict:
    return {
        "task_id": task_id,
        "run_id": run_id,
        "graph_version": W19_CHAT_GRAPH_VERSION,
        "owner_id": "o1",
        "kind": "chat",
        "goal": goal,
        "privacy": "private",
        "history": history,
        "turn": turn,
        "errors": [],
    }


class TestChatMultiturn:
    def test_w19_已注册(self):
        from atlas.graphs.chat import register_default

        register_default()
        assert registry.get_builder(W19_CHAT_GRAPH_VERSION) is not None

    def test_流式_delta推送与历史累积(self):
        gateway = FakeStreamGateway([["你好，", "我是 ziya。"], ["第一轮", "已记住"]])
        runtime = RecordingRuntime(gateway)
        graph = build_chat_multiturn_graph(runtime, checkpointer=InMemorySaver())
        config = {"configurable": {"thread_id": "conv-1"}}

        async def run_all():
            first = await graph.ainvoke(
                _turn_state("t1", "r1", "你好", [{"role": "user", "content": "你好"}], 0),
                config,
            )
            history = first["history"]
            second = await graph.ainvoke(
                _turn_state(
                    "t2",
                    "r2",
                    "我叫什么？",
                    history + [{"role": "user", "content": "我叫什么？"}],
                    first["turn"],
                ),
                config,
            )
            return first, second

        first, second = asyncio.run(run_all())
        assert first["outcome"] == "succeeded"
        assert first["answer"] == "你好，我是 ziya。"  # delta 拼接完整
        assert first["history"] == [
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": "你好，我是 ziya。"},
        ]
        assert second["answer"] == "第一轮已记住"
        # 第二轮请求的 recent 段携带完整历史（含本轮用户消息）
        recent = gateway.requests[1].context.recent
        assert recent == (
            {"role": "user", "content": "你好"},
            {"role": "assistant", "content": "你好，我是 ziya。"},
            {"role": "user", "content": "我叫什么？"},
        )
        assert gateway.requests[1].context.goal == "我叫什么？"
        assert gateway.requests[1].privacy is DataLevel.PERSONAL  # private 从严
        # 事件流：partial delta 事件 + 最终 answer 事件
        partials = [e for e in runtime.events if e.get("partial")]
        finals = [e for e in runtime.events if "answer" in e]
        assert len(partials) == 4  # 两轮各 2 个 delta
        assert finals[0]["answer"] == "你好，我是 ziya。"
        assert finals[1]["turn"] == 1
        assert finals[1]["provider"] == "spark"

    def test_无流式能力诚实回退generate(self):
        gateway = GenerateOnlyGateway()
        runtime = RecordingRuntime(gateway)
        graph = build_chat_multiturn_graph(runtime)

        state = asyncio.run(
            graph.ainvoke(
                _turn_state("t1", "r1", "你好", [{"role": "user", "content": "你好"}], 0),
            )
        )
        assert state["outcome"] == "succeeded"
        assert state["answer"] == "回退回答"
        assert not any(e.get("partial") for e in runtime.events)  # 无 delta 事件
        assert any(e.get("answer") == "回退回答" for e in runtime.events)

    def test_网关缺失诚实失败(self):
        runtime = RecordingRuntime(None)
        graph = build_chat_multiturn_graph(runtime)

        state = asyncio.run(
            graph.ainvoke(
                _turn_state("t1", "r1", "你好", [{"role": "user", "content": "你好"}], 0),
            )
        )
        assert state["outcome"] == "failed"
        assert state["errors"][0]["code"] == "MODEL_GATEWAY_UNAVAILABLE"

    def test_网关异常不泄漏细节(self):
        gateway = FakeStreamGateway([["x"]], error=RuntimeError("sk-secret-xyz"))
        runtime = RecordingRuntime(gateway)
        graph = build_chat_multiturn_graph(runtime)

        state = asyncio.run(
            graph.ainvoke(
                _turn_state("t1", "r1", "你好", [{"role": "user", "content": "你好"}], 0),
            )
        )
        assert state["outcome"] == "failed"
        assert state["errors"][0]["code"] == "MODEL_CALL_FAILED"
        assert "sk-secret-xyz" not in str(state["errors"])  # 异常细节不入状态
        assert CHAT_STEP_ID == "chat-answer"
