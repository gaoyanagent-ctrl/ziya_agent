/* 登录流程组件测试（MSW 模拟后端）。 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { LoginPage } from "../pages/LoginPage";
import { getCsrfToken } from "../api/client";
import { renderPage } from "./helpers";

describe("LoginPage", () => {
  beforeEach(() => {
    sessionStorage.clear();
  });

  it("登录成功后 CSRF 写入 sessionStorage", async () => {
    const user = userEvent.setup();
    renderPage(<LoginPage />, "/login");

    await user.type(screen.getByLabelText("登录名"), "gaoyan");
    await user.type(screen.getByLabelText("口令"), "correct-password");
    await user.type(screen.getByLabelText("设备名"), "test-device");
    await user.click(screen.getByRole("button", { name: "登录" }));

    await waitFor(() => {
      expect(getCsrfToken()).toBe("csrf-test-token");
    });
  });

  it("登录失败展示错误信息", async () => {
    const { server } = await import("../mocks/server");
    const { http, HttpResponse } = await import("msw");
    server.use(
      http.post("/api/v1/sessions", () =>
        HttpResponse.json(
          { code: "AUTH_FAILED", message: "登录名或口令错误", trace_id: "mock", retryable: false },
          { status: 401 },
        ),
      ),
    );
    const user = userEvent.setup();
    renderPage(<LoginPage />, "/login");

    await user.type(screen.getByLabelText("登录名"), "gaoyan");
    await user.type(screen.getByLabelText("口令"), "wrong");
    await user.click(screen.getByRole("button", { name: "登录" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("登录名或口令错误");
    });
    expect(getCsrfToken()).toBeNull();
  });
});
