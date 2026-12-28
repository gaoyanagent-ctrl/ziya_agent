/* 项目详情组件测试：成果清单、下载链接、上传（MSW 模拟后端）。 */

import { fireEvent, screen, waitFor } from "@testing-library/react";
import { ProjectDetailPage } from "../pages/ProjectDetailPage";
import { renderPage } from "./helpers";

const PROJECT_ID = "33333333-3333-4333-8333-333333333333";

describe("ProjectDetailPage", () => {
  it("渲染成果清单与下载链接", async () => {
    renderPage(<ProjectDetailPage />, "/projects/" + PROJECT_ID, "/projects/:projectId");
    await waitFor(() => {
      expect(screen.getByText("周报.txt")).toBeInTheDocument();
    });
    expect(screen.getByText("2.0 KiB")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "下载" });
    expect(link).toHaveAttribute(
      "href",
      "/api/v1/artifacts/44444444-4444-4444-8444-444444444444/download",
    );
  });

  it("选择文件后触发上传（自动携带 Idempotency-Key）", async () => {
    renderPage(<ProjectDetailPage />, "/projects/" + PROJECT_ID, "/projects/:projectId");
    await waitFor(() => screen.getByRole("button", { name: "上传文件" }));

    const input = screen.getByLabelText("选择要上传的文件");
    const file = new File(["测试内容"], "新文件.txt", { type: "text/plain" });
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => {
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });
});
