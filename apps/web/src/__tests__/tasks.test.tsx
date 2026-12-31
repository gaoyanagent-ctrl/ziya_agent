/* 任务列表与创建组件测试（MSW 模拟后端）。 */

import { HttpResponse, http } from "msw";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TasksPage } from "../pages/TasksPage";
import { taskFixture } from "../mocks/handlers";
import { server } from "../mocks/server";
import { renderPage } from "./helpers";

describe("TasksPage", () => {
  it("渲染任务列表", async () => {
    renderPage(<TasksPage />, "/");
    await waitFor(() => {
      expect(screen.getByText("整理本周 LangGraph 官方文档变化并附出处")).toBeInTheDocument();
    });
    // W12：状态改为符号+中文标签三重表达（QUEUED → 排队中）
    expect(screen.getByText('排队中')).toBeInTheDocument();
  });

  it("提交创建任务（自动携带 Idempotency-Key）", async () => {
    const user = userEvent.setup();
    renderPage(<TasksPage />, "/");
    await waitFor(() => screen.getByRole("button", { name: "提交任务" }));

    await user.type(screen.getByLabelText("目标"), "调研 frp 0.68 新特性");
    await user.click(screen.getByRole("button", { name: "提交任务" }));

    // MSW 处理器校验 Idempotency-Key；缺失会返回 400 并渲染错误。
    // 提交成功后页面清空目标输入（按钮随之回到禁用态属预期行为）。
    await waitFor(() => {
      expect(screen.getByLabelText("目标")).toHaveValue("");
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("存在活动任务时列表按 2.5s 轮询刷新状态", async () => {
    let calls = 0;
    server.use(
      http.get("/api/v1/tasks", () => {
        calls += 1;
        return HttpResponse.json({ items: [taskFixture], next_cursor: null });
      })
    );
    renderPage(<TasksPage />, "/");
    await waitFor(() => expect(calls).toBe(1), { timeout: 3000 });
    // 活动态（QUEUED）触发 2.5s 轮询：真实定时器下等到第二次请求
    await waitFor(() => expect(calls).toBeGreaterThanOrEqual(2), { timeout: 8000, interval: 200 });
  });
});
