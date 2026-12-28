/* MSW 请求处理器：按 OpenAPI 契约模拟后端（W12 先用 MSW 联调，再切真实 API）。 */

import { http, HttpResponse } from "msw";

const CSRF = "csrf-test-token";

export const sessionFixture = {
  id: "11111111-1111-4111-8111-111111111111",
  device: "web",
  current: true,
  created_at: "2026-12-28T00:00:00+00:00",
  expires_at: "2027-01-04T00:00:00+00:00",
  last_seen_at: "2026-12-28T00:00:00+00:00",
};

export const taskFixture = {
  id: "22222222-2222-4222-8222-222222222222",
  project_id: "33333333-3333-4333-8333-333333333333",
  kind: "research",
  goal: "整理本周 LangGraph 官方文档变化并附出处",
  status: "QUEUED",
  version: 1,
  privacy: "private",
  priority: 0,
  available_actions: ["cancel"],
  last_seq: 1,
  created_at: "2026-12-28T00:00:00+00:00",
  updated_at: "2026-12-28T00:00:00+00:00",
};

export const artifactFixture = {
  id: "44444444-4444-4444-8444-444444444444",
  task_id: "",
  filename: "周报.txt",
  mime: "text/plain",
  sha256: "a".repeat(64),
  size: 2048,
  created_at: "2026-12-28T00:00:00+00:00",
};

export const handlers = [
  http.post("/api/v1/sessions", async () => {
    return HttpResponse.json({ session: sessionFixture, csrf_token: CSRF });
  }),
  http.get("/api/v1/sessions", () => HttpResponse.json([sessionFixture])),
  http.delete("/api/v1/sessions/:sessionId", () => new HttpResponse(null, { status: 204 })),

  http.get("/api/v1/tasks", () =>
    HttpResponse.json({ items: [taskFixture], next_cursor: null }),
  ),
  http.post("/api/v1/tasks", async ({ request }) => {
    if (!request.headers.get("Idempotency-Key")) {
      return HttpResponse.json(
        {
          code: "IDEMPOTENCY_KEY_REQUIRED",
          message: "创建任务必须携带 Idempotency-Key 头",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 400 },
      );
    }
    return HttpResponse.json({ ...taskFixture, status: "QUEUED" }, { status: 202 });
  }),
  http.get("/api/v1/tasks/:taskId", () => HttpResponse.json(taskFixture)),
  http.post("/api/v1/tasks/:taskId/commands", async ({ request }) => {
    if (!request.headers.get("If-Match")) {
      return HttpResponse.json(
        {
          code: "IF_MATCH_REQUIRED",
          message: "命令必须携带 If-Match",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 400 },
      );
    }
    return HttpResponse.json({ ...taskFixture, status: "CANCELLED" }, { status: 202 });
  }),

  http.get("/api/v1/projects", () =>
    HttpResponse.json({
      items: [
        {
          id: taskFixture.project_id,
          name: "个人收件箱",
          privacy: "private",
          created_at: "2026-12-28T00:00:00+00:00",
          updated_at: "2026-12-28T00:00:00+00:00",
          progress: { artifact_count: 1, task_count: 1 },
        },
      ],
      next_cursor: null,
    }),
  ),
  http.get("/api/v1/projects/:projectId", () =>
    HttpResponse.json({
      id: taskFixture.project_id,
      name: "个人收件箱",
      privacy: "private",
      created_at: "2026-12-28T00:00:00+00:00",
      updated_at: "2026-12-28T00:00:00+00:00",
      progress: { artifact_count: 1, task_count: 1 },
    }),
  ),
  http.get("/api/v1/projects/:projectId/artifacts", () =>
    HttpResponse.json({ items: [artifactFixture], next_cursor: null }),
  ),
  http.post("/api/v1/uploads", async ({ request }) => {
    if (!request.headers.get("Idempotency-Key")) {
      return HttpResponse.json(
        {
          code: "IDEMPOTENCY_KEY_REQUIRED",
          message: "上传必须携带 Idempotency-Key 头",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 400 },
      );
    }
    return HttpResponse.json({ ...artifactFixture, id: "55555555-5555-4555-8555-555555555555" }, { status: 201 });
  }),
  http.get("/api/v1/artifacts/:artifactId/download", () =>
    new HttpResponse("模拟文件内容", {
      headers: {
        "Content-Type": "text/plain; charset=utf-8",
        "Content-Disposition": "attachment; filename=\"artifact\"; filename*=UTF-8''%E5%91%A8%E6%8A%A5.txt",
        "Cache-Control": "no-store",
      },
    }),
  ),
];
