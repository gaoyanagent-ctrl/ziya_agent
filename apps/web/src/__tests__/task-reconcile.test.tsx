/* B01 前端测试（W20 第二轮复查）：NEEDS_REVIEW 任务逐笔列出 UNKNOWN 操作，
 * 核查必须选定目标笔，命令体携带 op_key；未选目标时前端先行拦截。 */

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { TaskDetailPage } from "../pages/TaskDetailPage";
import { renderPage } from "./helpers";

const needsReviewTask = {
  id: "22222222-2222-4222-8222-222222222222",
  project_id: "33333333-3333-4333-8333-333333333333",
  kind: "research",
  goal: "B01 双操作核查演示",
  status: "NEEDS_REVIEW",
  version: 3,
  privacy: "private",
  priority: 0,
  available_actions: ["reconcile", "cancel"],
  last_seq: 5,
  created_at: "2026-12-28T00:00:00+00:00",
  updated_at: "2026-12-29T00:00:00+00:00",
};

function unknownOperation(opKey: string, step: string) {
  return {
    id: "op-" + opKey,
    task_id: needsReviewTask.id,
    op_key: opKey,
    approval_id: "66666666-6666-4666-8666-666666666666",
    tool: "mock.sender",
    tool_version: "1.0.0",
    logical_step: step,
    intent_version: "1",
    state: "UNKNOWN",
    idempotency_key: opKey,
    has_receipt: false,
    dispatched_at: "2026-12-28T00:00:00+00:00",
    confirmed_at: null,
  };
}

async function mountDoubleUnknown() {
  const { server } = await import("../mocks/server");
  const { http, HttpResponse } = await import("msw");
  const commandBodies: Array<Record<string, unknown>> = [];
  server.use(
    http.get("/api/v1/tasks/:taskId", () => HttpResponse.json(needsReviewTask)),
    http.get("/api/v1/tasks/:taskId/operations", () =>
      HttpResponse.json({
        items: [
          unknownOperation("op-key-0001", "send-mail"),
          unknownOperation("op-key-0001-second", "send-mail-2"),
        ],
      }),
    ),
    http.post("/api/v1/tasks/:taskId/commands", async ({ request }) => {
      commandBodies.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ ...needsReviewTask, status: "QUEUED" }, { status: 202 });
    }),
  );
  const user = userEvent.setup();
  renderPage(<TaskDetailPage />, "/tasks/abc", "/tasks/:taskId");
  await waitFor(() => screen.getByRole("button", { name: "核查" }));
  return { user, commandBodies };
}

describe("B01 逐笔核查（页面）", () => {
  it("逐笔列出全部 UNKNOWN 操作并展示工具/步骤/op_key", async () => {
    await mountDoubleUnknown();
    expect(screen.getByText("待核查操作（2 笔）：")).toBeInTheDocument();
    expect(
      screen.getByRole("radio", { name: /send-mail（op-key-0001）/ }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("radio", { name: /send-mail-2（op-key-0001-second）/ }),
    ).toBeInTheDocument();
  });

  it("未选定目标笔时前端拦截且不发命令", async () => {
    const { user, commandBodies } = await mountDoubleUnknown();
    await user.selectOptions(screen.getByLabelText(/核查结论/), "succeeded");
    await user.type(
      screen.getByLabelText(/核查证据/),
      "下游管理页回执 external_id=ext-1，人工核对一致",
    );
    await user.click(screen.getByRole("button", { name: "核查" }));
    await waitFor(() => {
      expect(screen.getByText(/请先选择核查目标笔/)).toBeInTheDocument();
    });
    expect(commandBodies).toHaveLength(0);
  });

  it("选定目标笔后命令体携带 op_key/结论/证据", async () => {
    const { user, commandBodies } = await mountDoubleUnknown();
    await user.click(screen.getByRole("radio", { name: /send-mail-2/ }));
    await user.selectOptions(screen.getByLabelText(/核查结论/), "succeeded");
    await user.type(
      screen.getByLabelText(/核查证据/),
      "下游管理页回执 external_id=ext-2，人工核对一致",
    );
    await user.click(screen.getByRole("button", { name: "核查" }));
    await waitFor(() => {
      expect(commandBodies).toHaveLength(1);
    });
    expect(commandBodies[0]["op_key"]).toBe("op-key-0001-second");
    expect(commandBodies[0]["resolution"]).toBe("succeeded");
    expect(commandBodies[0]["evidence"]).toContain("ext-2");
  });
});
