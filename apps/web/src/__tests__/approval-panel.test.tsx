/* 审批面板组件测试（W05）：待审摘要、L4 重新认证、批准/拒绝、操作账本。 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TaskDetailPage } from "../pages/TaskDetailPage";
import { renderPage } from "./helpers";

describe("ApprovalPanel", () => {
  it("渲染待审批摘要与 L4 重新认证输入", async () => {
    renderPage(<TaskDetailPage />, "/tasks/abc", "/tasks/:taskId");
    await waitFor(() => {
      expect(screen.getByText("待审批")).toBeInTheDocument();
    });
    expect(screen.getByText("L4")).toBeInTheDocument();
    expect(screen.getAllByText("mock.sender").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/demo:inbox/)).toBeInTheDocument();
    expect(screen.getByLabelText("重新认证口令（L4 必需）")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "批准" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "拒绝" })).toBeEnabled();
  });

  it("无口令批准提示需要重新认证", async () => {
    const user = userEvent.setup();
    renderPage(<TaskDetailPage />, "/tasks/abc", "/tasks/:taskId");
    await waitFor(() => screen.getByRole("button", { name: "批准" }));
    await user.click(screen.getByRole("button", { name: "批准" }));
    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("重新认证");
    });
  });

  it("输入口令后批准成功", async () => {
    const user = userEvent.setup();
    renderPage(<TaskDetailPage />, "/tasks/abc", "/tasks/:taskId");
    await waitFor(() => screen.getByRole("button", { name: "批准" }));
    await user.type(screen.getByLabelText("重新认证口令（L4 必需）"), "correct-password");
    await user.click(screen.getByRole("button", { name: "批准" }));
    await waitFor(() => {
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });

  it("渲染操作账本", async () => {
    renderPage(<TaskDetailPage />, "/tasks/abc", "/tasks/:taskId");
    await waitFor(() => {
      expect(screen.getByText("操作账本")).toBeInTheDocument();
      expect(screen.getByText("已确认")).toBeInTheDocument();
    });
  });
});
