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

export const approvalFixture = {
  id: "66666666-6666-4666-8666-666666666666",
  task_id: "22222222-2222-4222-8222-222222222222",
  op_key: "op-key-demo-0001",
  digest: "d".repeat(64),
  risk: "L4",
  data_level: "personal",
  status: "PENDING",
  summary: {
    step_id: "demo-send",
    tool: "mock.sender",
    tool_version: "1.0.0",
    effect: "external_send",
    risk: "L4",
    data_level: "personal",
    target: "demo:inbox",
    params: { body: "演示外发" },
    content_checksum: "c".repeat(64),
    policy_version: "w05-1",
    reasons: ["APPROVAL_REQUIRED_L4"],
    reauth_required: true,
    intent_version: "1",
  },
  expires_at: "2026-12-29T00:00:00+00:00",
  created_at: "2026-12-28T00:00:00+00:00",
  updated_at: "2026-12-28T00:00:00+00:00",
  decided_at: null,
  decided_by: null,
};

export const operationFixture = {
  id: "77777777-7777-4777-8777-777777777777",
  task_id: "22222222-2222-4222-8222-222222222222",
  op_key: "op-key-demo-0001",
  approval_id: "66666666-6666-4666-8666-666666666666",
  tool: "mock.sender",
  tool_version: "1.0.0",
  logical_step: "demo-send",
  intent_version: "1",
  state: "CONFIRMED",
  idempotency_key: "op-key-demo-0001",
  has_receipt: true,
  dispatched_at: "2026-12-28T00:00:00+00:00",
  confirmed_at: "2026-12-28T00:00:00+00:00",
};

export const secondSessionFixture = {
  id: "99999999-9999-4999-8999-999999999999",
  device: "phone",
  current: false,
  created_at: "2026-12-27T00:00:00+00:00",
  expires_at: "2027-01-03T00:00:00+00:00",
  last_seen_at: "2026-12-27T12:00:00+00:00",
};

export const healthFixture = {
  status: "ok",
  version: "0.1.0",
  tz: "Asia/Shanghai",
  integrations: { spark: true, kb: true, executor: false },
};

export const notificationFixture = {
  notification_id: "88888888-8888-4888-8888-888888888888",
  kind: "daily_summary",
  title: "今日概览",
  body: "昨日完成 2 个任务，1 个待审批。",
  channel: "inbox",
  status: "SENT",
  attempt: 1,
  read_at: null as string | null,
  created_at: "2026-12-28T01:00:00+00:00",
};

export const memoryFixture = {
  memory_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
  project_id: "33333333-3333-4333-8333-333333333333",
  state: "proposed",
  content: "用户偏好：周报用中文撰写。",
  source_ref: "kb://personal/doc-1/v1/b2",
  confidence_basis: "explicit",
  supersedes_id: null,
  expires_at: null,
  version: 1,
  created_at: "2026-12-28T00:00:00+00:00",
  updated_at: "2026-12-28T00:00:00+00:00",
};

export const scheduleFixture = {
  schedule_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
  project_id: "33333333-3333-4333-8333-333333333333",
  name: "每日晨报",
  cron_expr: "0 8 * * *",
  timezone: "Asia/Shanghai",
  next_at: "2026-12-29T00:00:00+00:00",
  enabled: true,
  catchup_policy: "catchup_latest",
  workflow_template: { kind: "research", goal: "整理晨报" },
  next_occurrences: [
    { at_utc: "2026-12-29T00:00:00+00:00", local_time: "2026-12-29 08:00" },
    { at_utc: "2026-12-30T00:00:00+00:00", local_time: "2026-12-30 08:00" },
    { at_utc: "2026-12-31T00:00:00+00:00", local_time: "2026-12-31 08:00" },
  ],
  created_at: "2026-12-27T00:00:00+00:00",
  updated_at: "2026-12-27T00:00:00+00:00",
};

export const knowledgeSearchFixture = {
  query: "frp",
  project_id: "33333333-3333-4333-8333-333333333333",
  items: [
    {
      doc_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      rev: 1,
      block: 2,
      title: "frp 部署笔记",
      excerpt: "frp 0.68 支持新版认证配置…",
      citation: "kb://personal/cccccccc-cccc-4ccc-8ccc-cccccccccccc/v1/b2",
      processing_allowed: true,
    },
  ],
  restricted: [
    {
      doc_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
      rev: 1,
      block: 1,
      title: "机密合同（受限）",
      excerpt: "",
      citation: "kb://personal/dddddddd-dddd-4ddd-8ddd-dddddddddddd/v1/b1",
      processing_allowed: false,
    },
  ],
  memories: [memoryFixture],
  model_context_preview: "[kb://personal/cccc…/v1/b2] frp 0.68 支持新版认证配置…",
};

export const noteDraftFixture = {
  draft_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
  source: "manual",
  title: "演示笔记",
  body: "这是一条演示笔记。",
  tags: ["demo"],
  written: false,
};

export const noteReceiptFixture = {
  doc_id: "ffffffff-ffff-4fff-8fff-ffffffffffff",
  rev: 1,
  rag: false,
  inbox: true,
};

const notificationState: { current: typeof notificationFixture } = {
  current: { ...notificationFixture },
};

export const lessonFixture = {
  lesson_id: "23232323-2323-4323-8323-232323232323",
  project_id: "33333333-3333-4333-8333-333333333333",
  material_name: "Python 入门",
  material_rev: 1,
  fingerprint: "f".repeat(64),
  status: "active",
  chapters: [
    {
      chapter_id: "ch-001-第一章 变量与类型",
      title: "第一章 变量与类型",
      goal: "理解 Python 基础变量与类型",
      example: "x = 42",
      exercise: "表达式 2 ** 10 的值是多少？",
      exercise_kind: "objective",
      reference_answer: "",
      rubric: [],
      uncertain: "",
    },
    {
      chapter_id: "ch-002-第二章 条件与循环",
      title: "第二章 条件与循环",
      goal: "掌握 if/for 的基本用法",
      example: "for i in range(3): print(i)",
      exercise: "range(3) 依次输出哪三个数？",
      exercise_kind: "objective",
      reference_answer: "",
      rubric: [],
      uncertain: "",
    },
  ],
  progress: {
    schema_version: "w14-1",
    current_chapter_id: "ch-001-第一章 变量与类型",
    chapter_states: {
      "ch-001-第一章 变量与类型": "in_progress",
      "ch-002-第二章 条件与循环": "not_started",
    },
    attempts: [] as Array<{
      attempt_no: number;
      chapter_id: string;
      answer: string;
      correct: boolean | null;
      feedback: string;
      at: string;
    }>,
  },
  created_at: "2026-12-28T00:00:00+00:00",
  updated_at: "2026-12-28T00:00:00+00:00",
};

const lessonState = { current: structuredClone(lessonFixture) };

// ---- W16 模型配置（有状态夹具） ----

export interface MockModelProvider extends Record<string, unknown> {
  provider_id: string;
  kind: "private_net" | "cloud";
  base_url: string;
  models: string[];
  api_key_file: string;
  quality_score: number;
  available: boolean;
  price: Record<string, unknown> | null;
  simulated: boolean;
  notes: string;
  created_at: string;
  updated_at: string;
}

export const modelProviderFixtures: MockModelProvider[] = [
  {
    provider_id: "spark",
    kind: "private_net",
    base_url: "https://myllmapi.naturedao.tech",
    models: ["emerald"],
    api_key_file: "~/.codex/emerald.key",
    quality_score: 8.0,
    available: true,
    price: null,
    simulated: false,
    notes: "私有出口（myllmapi）",
    created_at: "2026-12-28T00:00:00+00:00",
    updated_at: "2026-12-28T00:00:00+00:00",
  },
  {
    provider_id: "commercial-sim",
    kind: "cloud",
    base_url: "https://commercial-sim.example.invalid",
    models: ["commercial-sim-1"],
    api_key_file: "",
    quality_score: 6.0,
    available: true,
    price: null,
    simulated: true,
    notes: "HTTP 模拟器（诚实标记）",
    created_at: "2026-12-28T00:00:00+00:00",
    updated_at: "2026-12-28T00:00:00+00:00",
  },
];

const modelState = {
  providers: modelProviderFixtures.map((item) => ({ ...item })),
  routes: [] as Array<{ purpose: string; provider_id: string; model_id: string | null }>,
  log: [
    { ts: "2026-12-28T02:00:00+00:00", purpose: "chat", provider_id: "spark", model_id: "emerald" },
  ] as Array<Record<string, unknown>>,
};

export function resetModelState() {
  modelState.providers = modelProviderFixtures.map((item) => ({ ...item }));
  modelState.routes = [];
  modelState.log = [
    {
      ts: "2026-12-28T02:00:00+00:00",
      purpose: "chat",
      provider_id: "spark",
      model_id: "emerald",
    },
  ];
}

const DEFAULT_PURPOSES_MOCK = ["chat", "research", "knowledge", "build", "learn", "summary", "notify"];

export const modelHandlers = [
  http.get("/api/v1/models/providers", () => HttpResponse.json({ providers: modelState.providers })),
  http.post("/api/v1/models/providers", async ({ request }) => {
    if (!request.headers.get("Idempotency-Key")) {
      return HttpResponse.json(
        {
          code: "IDEMPOTENCY_KEY_REQUIRED",
          message: "创建供应商必须携带 Idempotency-Key 头",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 400 },
      );
    }
    const body = (await request.json()) as Record<string, unknown>;
    const providerId = String(body["provider_id"] ?? "");
    if (modelState.providers.some((item) => item.provider_id === providerId)) {
      return HttpResponse.json(
        {
          code: "PROVIDER_EXISTS",
          message: "供应商 id 已存在",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 409 },
      );
    }
    const created: MockModelProvider = {
      provider_id: providerId,
      kind: (body["kind"] === "private_net" ? "private_net" : "cloud") as "private_net" | "cloud",
      base_url: String(body["base_url"] ?? ""),
      models: (body["models"] ?? []) as string[],
      api_key_file: String(body["api_key_file"] ?? ""),
      quality_score: Number(body["quality_score"] ?? 0),
      available: body["available"] === undefined ? true : Boolean(body["available"]),
      price: (body["price"] ?? null) as Record<string, unknown> | null,
      simulated: Boolean(body["simulated"] ?? false),
      notes: String(body["notes"] ?? ""),
      created_at: "2026-12-28T03:00:00+00:00",
      updated_at: "2026-12-28T03:00:00+00:00",
    };
    modelState.providers = [...modelState.providers, created];
    return HttpResponse.json(created, { status: 201 });
  }),
  http.patch("/api/v1/models/providers/:providerId", async ({ request, params }) => {
    const body = (await request.json()) as Record<string, unknown>;
    const providerId = String(params["providerId"]);
    const index = modelState.providers.findIndex((item) => item.provider_id === providerId);
    if (index < 0) {
      return HttpResponse.json(
        {
          code: "PROVIDER_NOT_FOUND",
          message: "供应商不存在或不可见",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 404 },
      );
    }
    const updated = { ...modelState.providers[index], ...body };
    modelState.providers = modelState.providers.map((item, i) => (i === index ? updated : item));
    return HttpResponse.json(updated);
  }),
  http.delete("/api/v1/models/providers/:providerId", ({ params }) => {
    const providerId = String(params["providerId"]);
    if (modelState.routes.some((route) => route.provider_id === providerId)) {
      return HttpResponse.json(
        {
          code: "PROVIDER_IN_USE",
          message: "供应商被用途路由引用",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 409 },
      );
    }
    modelState.providers = modelState.providers.filter((item) => item.provider_id !== providerId);
    return new HttpResponse(null, { status: 204 });
  }),
  http.get("/api/v1/models/routes", () => HttpResponse.json({ routes: modelState.routes })),
  http.put("/api/v1/models/routes", async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    const providerId = String(body["provider_id"] ?? "");
    const provider = modelState.providers.find((item) => item.provider_id === providerId);
    if (!provider) {
      return HttpResponse.json(
        {
          code: "PROVIDER_NOT_FOUND",
          message: "供应商不存在或不可见",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 404 },
      );
    }
    const modelId = body["model_id"] == null ? null : String(body["model_id"]);
    if (modelId !== null && !provider.models.includes(modelId)) {
      return HttpResponse.json(
        {
          code: "MODEL_NOT_LISTED",
          message: "model_id 不在供应商的模型列表中",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 422 },
      );
    }
    const route = { purpose: String(body["purpose"] ?? ""), provider_id: providerId, model_id: modelId };
    modelState.routes = [...modelState.routes.filter((item) => item.purpose !== route.purpose), route];
    return HttpResponse.json(route);
  }),
  http.delete("/api/v1/models/routes/:purpose", ({ params }) => {
    const purpose = String(params["purpose"]);
    if (!modelState.routes.some((route) => route.purpose === purpose)) {
      return HttpResponse.json(
        {
          code: "ROUTE_NOT_FOUND",
          message: "用途路由不存在",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 404 },
      );
    }
    modelState.routes = modelState.routes.filter((route) => route.purpose !== purpose);
    return new HttpResponse(null, { status: 204 });
  }),
  http.get("/api/v1/models/effective", () =>
    HttpResponse.json({
      routes: DEFAULT_PURPOSES_MOCK.map((purpose) => {
        const route = modelState.routes.find((item) => item.purpose === purpose);
        const provider = route
          ? modelState.providers.find((item) => item.provider_id === route.provider_id)
          : undefined;
        return {
          purpose,
          provider_id: route?.provider_id ?? null,
          model_id: route?.model_id ?? null,
          provider_available: provider ? provider.available : null,
          provider_kind: provider ? provider.kind : null,
        };
      }),
    }),
  ),
  http.get("/api/v1/models/routing-log", () => HttpResponse.json({ entries: modelState.log })),
];

export const handlers = [
  ...modelHandlers,
  http.post("/api/v1/sessions", async () => {
    return HttpResponse.json({ session: sessionFixture, csrf_token: CSRF });
  }),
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
  http.get("/api/v1/tasks/:taskId/conversation", () =>
    HttpResponse.json({
      conversation_id: "11111111-1111-4111-8111-111111111111",
      messages: [
        {
          role: "user",
          task_id: "11111111-1111-4111-8111-111111111111",
          content: "你好，介绍一下你自己",
          status: "SUCCEEDED",
          created_at: "2026-12-29T00:00:00+00:00",
        },
        {
          role: "assistant",
          task_id: "11111111-1111-4111-8111-111111111111",
          content: "你好，我是 ziya。",
          status: "SUCCEEDED",
          created_at: "2026-12-29T00:00:05+00:00",
        },
      ],
    }),
  ),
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

  http.get("/api/v1/tasks/:taskId/approvals", () =>
    HttpResponse.json({ items: [approvalFixture] }),
  ),
  http.post("/api/v1/tasks/:taskId/approvals/:approvalId/decision", async ({ request }) => {
    const body = (await request.json()) as {
      decision?: string;
      reauth_password?: string | null;
    };
    if (
      body.decision === "approve" &&
      approvalFixture.summary.reauth_required &&
      !body.reauth_password
    ) {
      return HttpResponse.json(
        {
          code: "REAUTH_REQUIRED",
          message: "L4 审批需要重新认证：请提供 reauth_password",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 403 },
      );
    }
    const status = body.decision === "approve" ? "APPROVED" : "REJECTED";
    return HttpResponse.json({
      approval: { ...approvalFixture, status, decided_at: "2026-12-28T00:00:00+00:00" },
    });
  }),
  http.get("/api/v1/tasks/:taskId/operations", () =>
    HttpResponse.json({ items: [operationFixture] }),
  ),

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
  http.get("/api/v1/health", () => HttpResponse.json(healthFixture)),

  http.get("/api/v1/sessions", () =>
    HttpResponse.json([sessionFixture, secondSessionFixture]),
  ),

  http.get("/api/v1/notifications", () =>
    HttpResponse.json({ items: [notificationState.current] }),
  ),
  http.post("/api/v1/notifications/:notificationId/read", () => {
    notificationState.current = {
      ...notificationState.current,
      read_at: "2026-12-28T02:00:00+00:00",
    };
    return HttpResponse.json(notificationState.current);
  }),

  http.post("/api/v1/knowledge/search", () => HttpResponse.json(knowledgeSearchFixture)),
  http.post("/api/v1/knowledge/notes", () => HttpResponse.json(noteDraftFixture, { status: 201 })),
  http.post("/api/v1/knowledge/notes/confirm", async ({ request }) => {
    if (!request.headers.get("Idempotency-Key")) {
      return HttpResponse.json(
        {
          code: "IDEMPOTENCY_KEY_REQUIRED",
          message: "确认入库必须携带 Idempotency-Key 头",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 400 },
      );
    }
    return HttpResponse.json(noteReceiptFixture, { status: 201 });
  }),

  http.get("/api/v1/memories", () =>
    HttpResponse.json({ items: [memoryFixture], next_cursor: null }),
  ),

  http.get("/api/v1/schedules", () => HttpResponse.json({ items: [scheduleFixture] })),
  http.post("/api/v1/schedules", async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    return HttpResponse.json(
      { ...scheduleFixture, schedule_id: "12121212-1212-4121-8121-121212121212", name: String(body["name"] ?? scheduleFixture.name) },
      { status: 201 },
    );
  }),
  http.patch("/api/v1/schedules/:scheduleId", async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    return HttpResponse.json({ ...scheduleFixture, ...body });
  }),
  http.delete("/api/v1/schedules/:scheduleId", () => new HttpResponse(null, { status: 204 })),
  http.get("/api/v1/lessons", () =>
    HttpResponse.json({ items: [lessonState.current] }),
  ),
  http.get("/api/v1/lessons/:lessonId", () => HttpResponse.json(lessonState.current)),
  http.post("/api/v1/lessons", async ({ request }) => {
    if (!request.headers.get("Idempotency-Key")) {
      return HttpResponse.json(
        {
          code: "IDEMPOTENCY_KEY_REQUIRED",
          message: "导入材料必须携带 Idempotency-Key 头",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 400 },
      );
    }
    const body = (await request.json()) as Record<string, unknown>;
    lessonState.current = {
      ...lessonState.current,
      material_name: String(body["material_name"] ?? lessonState.current.material_name),
    };
    return HttpResponse.json(lessonState.current, { status: 201 });
  }),
  http.post("/api/v1/lessons/:lessonId/answers", async ({ request }) => {
    if (!request.headers.get("Idempotency-Key")) {
      return HttpResponse.json(
        {
          code: "IDEMPOTENCY_KEY_REQUIRED",
          message: "提交答案必须携带 Idempotency-Key 头",
          trace_id: "mock",
          retryable: false,
          details: {},
        },
        { status: 400 },
      );
    }
    const body = (await request.json()) as { chapter_id?: string; answer?: string };
    const correct = body.answer === "1024";
    const attempts = [
      ...lessonState.current.progress.attempts,
      {
        attempt_no: lessonState.current.progress.attempts.length + 1,
        chapter_id: body.chapter_id ?? "",
        answer: body.answer ?? "",
        correct,
        feedback: correct ? "回答正确。" : "回答不正确。参考答案：1024",
        at: "2026-12-28T03:00:00+00:00",
      },
    ];
    lessonState.current = {
      ...lessonState.current,
      progress: {
        ...lessonState.current.progress,
        attempts,
        current_chapter_id: correct
          ? "ch-002-第二章 条件与循环"
          : lessonState.current.progress.current_chapter_id,
      },
    };
    return HttpResponse.json({
      correct,
      feedback: correct ? "回答正确。" : "回答不正确。参考答案：1024",
      attempt_no: attempts.length,
      lesson: lessonState.current,
    });
  }),

];
