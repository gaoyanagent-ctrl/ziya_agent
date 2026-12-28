"""W17 单元测试：对话图（kind=chat → 模型网关）。"""

from __future__ import annotations

import asyncio

import pytest

from atlas.domain.model_gateway import DataLevel, ModelResult
from atlas.graphs.chat import CHAT_STEP_ID, build_chat_graph, map_privacy
from atlas.graphs.runtime import CONTROL_CANCEL, CONTROL_OK, GraphRuntime

pytestmark = pytest.mark.unit


class FakeGateway:
    def __init__(self, *, text: str = "你好，我是 ziya。", error: Exception | None = None):
        self.text = text
        self.error = error
        self.requests = []

    async def generate(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return ModelResult(
            request_id=request.request_id,
            provider="spark",
            model_id="emerald",
            text=self.text,
            finish_reason="stop",
        )


class RecordingRuntime(GraphRuntime):
    def __init__(self, gateway, *, control: str = CONTROL_OK, allowed=frozenset()):
        # dataclass 字段默认值会成为实例属性遮蔽子类方法，这里显式接线
        super().__init__(emit_step=self.emit_step, check_control=self.check_control)
        self.chat_gateway = gateway
        self.chat_allowed_targets = allowed
        self.events: list[dict] = []
        self._control = control

    async def check_control(self) -> str:
        return self._control

    async def emit_step(self, event: dict) -> None:  # type: ignore[override]
        self.events.append(event)


def _run(runtime):
    graph = build_chat_graph(runtime)
    return asyncio.run(
        graph.ainvoke(
            {
                "task_id": "t1",
                "run_id": "r1",
                "graph_version": "w17-chat",
                "owner_id": "o1",
                "kind": "chat",
                "goal": "你好",
                "privacy": "private",
                "errors": [],
            }
        )
    )


class TestChatGraph:
    def test_成功路径回答回写(self):
        gateway = FakeGateway()
        runtime = RecordingRuntime(gateway)
        final = _run(runtime)
        assert final["outcome"] == "succeeded"
        assert final["answer"] == "你好，我是 ziya。"
        assert runtime.events[-1]["step_id"] == CHAT_STEP_ID
        assert runtime.events[-1]["answer"] == "你好，我是 ziya。"
        assert runtime.events[-1]["provider"] == "spark"

    def test_网关缺失诚实失败(self):
        runtime = RecordingRuntime(None)
        final = _run(runtime)
        assert final["outcome"] == "failed"
        assert final["errors"][-1]["code"] == "MODEL_GATEWAY_UNAVAILABLE"

    def test_网关异常转失败不泄漏细节(self):
        gateway = FakeGateway(error=RuntimeError("sk-secret-key 泄漏测试"))
        runtime = RecordingRuntime(gateway)
        final = _run(runtime)
        assert final["outcome"] == "failed"
        assert final["errors"][-1]["code"] == "MODEL_CALL_FAILED"
        assert "sk-secret" not in str(final["errors"])

    def test_取消语义(self):
        runtime = RecordingRuntime(FakeGateway(), control=CONTROL_CANCEL)
        final = _run(runtime)
        assert final["outcome"] == "cancelled"

    def test_隐私映射从严(self):
        assert map_privacy("private") == DataLevel.PERSONAL
        assert map_privacy("public") == DataLevel.PUBLIC
        gateway = FakeGateway()
        runtime = RecordingRuntime(gateway, allowed=frozenset({"myllmapi.naturedao.tech"}))
        _run(runtime)
        request = gateway.requests[0]
        assert request.privacy == DataLevel.PERSONAL
        assert request.purpose == "chat"
        assert request.allowed_targets == frozenset({"myllmapi.naturedao.tech"})
        assert request.context.goal == "你好"


def test_默认注册():
    from atlas.graphs import registry
    from atlas.graphs.chat import register_default

    register_default()
    assert registry.get_builder("w17-chat") is not None
