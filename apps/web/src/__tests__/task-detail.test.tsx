/* 任务详情组件测试：命令按钮 + SSE 事件渲染（EventSource 桩）。 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TaskDetailPage } from "../pages/TaskDetailPage";
import { renderPage } from "./helpers";

class TestEventSource {
  static instances: TestEventSource[] = [];
  listeners = new Map<string, Set<(message: MessageEvent) => void>>();
  closed = false;

  constructor(public url: string) {
    TestEventSource.instances.push(this);
  }
  addEventListener(type: string, handler: (message: MessageEvent) => void) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type)?.add(handler);
  }
  removeEventListener(type: string, handler: (message: MessageEvent) => void) {
    this.listeners.get(type)?.delete(handler);
  }
  close() {
    this.closed = true;
  }
  emit(type: string, data: Record<string, unknown>) {
    const message = { data: JSON.stringify(data), lastEventId: "1" } as MessageEvent;
    for (const handler of this.listeners.get(type) ?? []) handler(message);
  }
}

describe("TaskDetailPage", () => {
  beforeEach(() => {
    TestEventSource.instances = [];
    globalThis.EventSource = TestEventSource as unknown as typeof EventSource;
  });

  it("渲染快照与可用命令", async () => {
    renderPage(<TaskDetailPage />, "/tasks/abc", "/tasks/:taskId");
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "取消" })).toBeEnabled();
    });
    expect(screen.getByText("整理本周 LangGraph 官方文档变化并附出处")).toBeInTheDocument();
  });

  it("发送取消命令（携带 If-Match）", async () => {
    const user = userEvent.setup();
    renderPage(<TaskDetailPage />, "/tasks/abc", "/tasks/:taskId");
    await waitFor(() => screen.getByRole("button", { name: "取消" }));
    await user.click(screen.getByRole("button", { name: "取消" }));
    await waitFor(() => {
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });

  it("渲染对话回答事件（W17 answer 字段）", async () => {
    renderPage(<TaskDetailPage />, "/tasks/abc", "/tasks/:taskId");
    await waitFor(() => {
      expect(TestEventSource.instances.length).toBeGreaterThan(0);
    });
    const source = TestEventSource.instances[TestEventSource.instances.length - 1];
    source.emit("step", {
      seq: 3,
      status: "RUNNING",
      step_id: "chat-answer",
      answer: "你好，我是 ziya。",
      provider: "spark",
    });
    await waitFor(() => {
      expect(screen.getByText("你好，我是 ziya。")).toBeInTheDocument();
    });
  });

  it("渲染流式 delta 增量片段（W19）", async () => {
    renderPage(<TaskDetailPage />, "/tasks/abc", "/tasks/:taskId");
    await waitFor(() => {
      expect(TestEventSource.instances.length).toBeGreaterThan(0);
    });
    const source = TestEventSource.instances[TestEventSource.instances.length - 1];
    source.emit("step", {
      seq: 3,
      status: "RUNNING",
      step_id: "chat-answer",
      delta: "你好，",
      partial: true,
    });
    await waitFor(() => {
      expect(screen.getByText("你好，")).toBeInTheDocument();
    });
  });

  it("渲染 SSE 事件流", async () => {
    renderPage(<TaskDetailPage />, "/tasks/abc", "/tasks/:taskId");
    await waitFor(() => {
      expect(TestEventSource.instances.length).toBeGreaterThan(0);
    });
    const source = TestEventSource.instances[TestEventSource.instances.length - 1];
    source.emit("task.status", { seq: 2, status: "RUNNING", version: 2 });
    await waitFor(() => {
      expect(screen.getByText("task.status")).toBeInTheDocument();
      expect(screen.getByText("RUNNING")).toBeInTheDocument();
    });
  });
});
