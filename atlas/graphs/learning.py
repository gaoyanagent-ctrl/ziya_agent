"""学习子图（M14 / W14；LangGraph 编排 LearningService 阶段）。

节点划分：
- present：讲解当前章节（目标 → 示例 → 练习）；无当前章节 → completed
- wait_answer：等待用户输入。**等待期间释放执行租约**（interrupt 语义由
  Worker 检查点在任务层落地：WAITING_INPUT 状态不持有租约）
- grade：提交答案并判题（客观题参考答案；开放题评分要点，不自动判分）；
  答错 → 回到 present 重试（历史保留）；答对/开放题收口 → 推进或完成

W20 B02：子图已注册图版本 w14-learn 并接入 Worker 分派（kind=learn →
LEARN_GRAPH_VERSION）；interrupt 载荷携带 reason="input"，Worker 据此进入
任务层 WAITING_INPUT 并释放租约，回复经 pending_input 恢复消费一次。
租约释放经任务层 WAITING_INPUT 状态实现，本子图以 interrupt 边界表达等待语义。
"""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from atlas.application.learning import LearningService
from atlas.domain.learning import LearningError
from atlas.graphs import registry

#: W20 B02：学习图版本（Worker 分派 kind=learn 时使用；旧版本诚实拒绝策略不变）
LEARN_GRAPH_VERSION = "w14-learn"


class LearnGraphState(TypedDict, total=False):
    """学习子图状态：所有字段 JSON 可序列化（检查点持久化纪律）。"""

    owner_id: str
    lesson_id: str
    chapter_id: str
    answer: str
    outcome: str  # presented / graded / completed / error
    correct: bool | None
    feedback: str
    errors: list[dict]
    lesson_view: dict | None


def build_learn_graph(
    service: LearningService,
    *,
    checkpointer: Any = None,
    graph_version: str = LEARN_GRAPH_VERSION,
):
    """构建编译后的学习子图。checkpointer 由 Worker 注入（W20 B02 已接入分派）。"""

    async def present(state: LearnGraphState) -> dict:
        owner_id = state.get("owner_id", "")
        lesson_id = state.get("lesson_id", "")
        try:
            view = await service.get_lesson(owner_id, lesson_id)
        except LearningError as exc:
            return {
                "outcome": "error",
                "errors": [{"code": exc.code, "message": exc.message, "status": exc.status}],
                "lesson_view": None,
            }
        current = (view.get("progress") or {}).get("current_chapter_id")
        if current is None:
            return {"outcome": "completed", "errors": [], "lesson_view": view}
        return {
            "outcome": "presented",
            "chapter_id": current,
            "errors": [],
            "lesson_view": view,
        }

    async def wait_answer(state: LearnGraphState) -> dict:
        """等待用户输入边界：真实任务层在此进入 WAITING_INPUT 并释放租约。

        子图内以 interrupt 表达（Worker 注入 checkpointer 后生效）。
        reason="input" 供 Worker 中断分派识别等待输入类中断（B02）。
        """
        from langgraph.types import interrupt

        payload = interrupt(
            {
                "type": "learn.answer_requested",
                "reason": "input",
                "chapter_id": state.get("chapter_id"),
            }
        )
        answer = payload.get("answer", "") if isinstance(payload, dict) else str(payload)
        return {"answer": answer}

    async def grade(state: LearnGraphState) -> dict:
        owner_id = state.get("owner_id", "")
        lesson_id = state.get("lesson_id", "")
        chapter_id = state.get("chapter_id", "")
        answer = state.get("answer", "")
        import uuid

        try:
            result = await service.submit_answer(
                owner_id=owner_id,
                lesson_id=lesson_id,
                chapter_id=chapter_id,
                answer=answer,
                idempotency_key=str(uuid.uuid4()),
            )
        except LearningError as exc:
            return {
                "outcome": "error",
                "errors": [{"code": exc.code, "message": exc.message, "status": exc.status}],
            }
        status = (result.get("lesson") or {}).get("status")
        if result.get("correct") is True and status == "completed":
            return {
                "outcome": "completed",
                "correct": True,
                "feedback": result.get("feedback", ""),
                "errors": [],
                "lesson_view": result.get("lesson"),
            }
        return {
            "outcome": "graded",
            "correct": result.get("correct"),
            "feedback": result.get("feedback", ""),
            "errors": [],
            "lesson_view": result.get("lesson"),
        }

    def route_after_grade(state: LearnGraphState) -> str:
        if state.get("outcome") == "error":
            return "finish"
        if state.get("correct") is True:
            # 答对推进：若还有当前章节则继续讲，否则完成
            current = (state.get("lesson_view") or {}).get("progress", {}).get("current_chapter_id")
            return "present" if current else "finish"
        return "finish"  # 答错/开放题：本轮结束，反馈已返回（重试经任务入口再入）

    builder = StateGraph(LearnGraphState)
    builder.add_node("present", present)
    builder.add_node("wait_answer", wait_answer)
    builder.add_node("grade", grade)
    builder.add_node("finish", lambda state: {})
    builder.set_entry_point("present")
    # B02 修复：present 只保留条件路由——presented → wait_answer，
    # completed/error → finish。此前并存的静态边会使 completed 路径也进入
    # wait_answer 中断（无当前章节仍索要答案）。
    builder.add_conditional_edges(
        "present",
        lambda state: "wait_answer" if state.get("outcome") == "presented" else "finish",
        {"wait_answer": "wait_answer", "finish": "finish"},
    )
    builder.add_edge("wait_answer", "grade")
    builder.add_conditional_edges(
        "grade", route_after_grade, {"present": "present", "finish": "finish"}
    )
    builder.add_edge("finish", END)
    return builder.compile(checkpointer=checkpointer)


def register_default() -> None:
    registry.register(LEARN_GRAPH_VERSION, build_learn_graph)


register_default()
