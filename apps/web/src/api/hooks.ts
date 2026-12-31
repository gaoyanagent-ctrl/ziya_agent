/* 数据层：react-query 钩子 + SSE 事件流钩子（W02 契约：Last-Event-ID 自动续传）。 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { apiRequest, uploadFile } from "./client";
import { EventBuffer, type EventEnvelope } from "./events";
import type {
  ApprovalListResponse,
  ArtifactListResponse,
  CommandRequest,
  CreateTaskRequest,
  DecisionResponse,
  ExportManifest,
  OperationListResponse,
  ProjectListResponse,
  ProjectSummary,
  TaskEvent,
  TaskListResponse,
  SessionInfo,
  TaskSnapshot,
} from "./types";

/** Worker 仍在推进的非终态：存在此类任务时 2.5s 轮询刷新（与 useConversation 同节奏），
 * 全部终态后自动停止；创建/命令等本地变更仍走即时失效刷新。 */
const ACTIVE_TASK_STATUSES = new Set(["QUEUED", "RUNNING"]);

export function useTasks() {
  return useQuery({
    queryKey: ["tasks"],
    queryFn: () => apiRequest<TaskListResponse>("/api/v1/tasks?limit=50"),
    refetchInterval: (query) =>
      query.state.data?.items.some((task) => ACTIVE_TASK_STATUSES.has(task.status))
        ? 2500
        : false,
  });
}

export function useTask(taskId: string) {
  return useQuery({
    queryKey: ["task", taskId],
    queryFn: () => apiRequest<TaskSnapshot>("/api/v1/tasks/" + encodeURIComponent(taskId)),
    refetchInterval: (query) =>
      ACTIVE_TASK_STATUSES.has(query.state.data?.status ?? "") ? 2500 : false,
  });
}

export function useCreateTask() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateTaskRequest) =>
      apiRequest<TaskSnapshot>("/api/v1/tasks", {
        method: "POST",
        body,
        idempotencyKey: crypto.randomUUID(),
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tasks"] }),
  });
}

/** W19 会话消息对（用户=任务目标；助手=step 事件最终回答，未生成为 null）。 */
export interface ConversationMessage {
  role: "user" | "assistant";
  task_id: string;
  content: string | null;
  status: string;
  created_at: string;
}

export interface Conversation {
  conversation_id: string;
  messages: ConversationMessage[];
}

/** W19 对话谱系查询：有活动任务（QUEUED/RUNNING）时 2.5s 轮询刷新。 */
export function useConversation(taskId: string | undefined) {
  return useQuery({
    queryKey: ["conversation", taskId],
    queryFn: () =>
      apiRequest<Conversation>(
        "/api/v1/tasks/" + encodeURIComponent(taskId as string) + "/conversation",
      ),
    enabled: !!taskId,
    refetchInterval: (query) => {
      const data = query.state.data;
      const active = data?.messages.some(
        (m) => m.status === "QUEUED" || m.status === "RUNNING",
      );
      return active ? 2500 : false;
    },
  });
}

export function useTaskCommand(taskId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (command: CommandRequest & { version: number }) => {
      const { version, ...body } = command;
      return apiRequest<TaskSnapshot>("/api/v1/tasks/" + encodeURIComponent(taskId) + "/commands", {
        method: "POST",
        body,
        headers: { "If-Match": String(version) },
      });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["task", taskId] });
      // B01：命令可能改变操作账本（逐笔核查），同步刷新账本查询
      queryClient.invalidateQueries({ queryKey: ["operations", taskId] });
    },
  });
}

export function useProjects() {
  return useQuery({
    queryKey: ["projects"],
    queryFn: () => apiRequest<ProjectListResponse>("/api/v1/projects"),
  });
}

export function useProject(projectId: string) {
  return useQuery({
    queryKey: ["project", projectId],
    queryFn: () => apiRequest<ProjectSummary>("/api/v1/projects/" + encodeURIComponent(projectId)),
  });
}

export function useArtifacts(projectId: string) {
  return useQuery({
    queryKey: ["artifacts", projectId],
    queryFn: () =>
      apiRequest<ArtifactListResponse>(
        "/api/v1/projects/" + encodeURIComponent(projectId) + "/artifacts",
      ),
  });
}

export function useUpload(projectId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (file: File) => uploadFile(file, projectId, null),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["artifacts", projectId] }),
  });
}

export function useExport(projectId: string) {
  return useQuery({
    queryKey: ["export", projectId],
    queryFn: () =>
      apiRequest<ExportManifest>("/api/v1/projects/" + encodeURIComponent(projectId) + "/export"),
  });
}

/** SSE 事件流（W12 §M12）：以 task_id 和 seq 去重；发现缺口时先补历史
 * （游标回拨到缺口起点，以 after 重连由服务端重放），再刷新查询缓存；
 * 网络重连后重新读取任务状态。EventSource 自动携带 Cookie。
 * 服务端帧格式：id=seq、event=事件类型、data=JSON 负载（W02 契约）。 */
const SSE_EVENT_TYPES = [
  "task.created",
  "task.status",
  "step", // W17：Worker 步骤事件（对话回答经此实时回写）
  "step.started",
  "step.finished",
  "approval.requested",
  "input.requested",
  "artifact.ready",
  "task.finished",
  "reset",
];

export function useTaskEvents(taskId: string | undefined): {
  events: TaskEvent[];
  connected: boolean;
  closed: boolean;
  gapBackfills: number;
} {
  const queryClient = useQueryClient();
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const [closed, setClosed] = useState(false);
  const [gapBackfills, setGapBackfills] = useState(0);

  useEffect(() => {
    if (!taskId) return;
    const buffer = new EventBuffer(taskId);
    let source: EventSource | null = null;
    let disposed = false;
    let hadError = false;

    const toTaskEvent = (envelope: EventEnvelope): TaskEvent => ({
      id: envelope.seq,
      event: envelope.type,
      data: envelope.payload,
    });

    const openStream = (after: number | null) => {
      if (disposed) return;
      const base = "/api/v1/tasks/" + encodeURIComponent(taskId) + "/events";
      const url = after === null ? base : base + "?after=" + after;
      const next = new EventSource(url);
      source = next;
      next.onopen = () => {
        setConnected(true);
        if (hadError) {
          hadError = false;
          // 网络重连后重新读取任务状态（刷新查询缓存）
          void queryClient.invalidateQueries({ queryKey: ["task", taskId] });
          void queryClient.invalidateQueries({ queryKey: ["tasks"] });
        }
      };
      next.onerror = () => {
        hadError = true;
        setConnected(false);
      };
      for (const eventType of SSE_EVENT_TYPES) {
        next.addEventListener(eventType, (message: MessageEvent) => {
          let payload: Record<string, unknown>;
          try {
            payload = JSON.parse(message.data) as Record<string, unknown>;
          } catch {
            return;
          }
          const seq = Number(message.lastEventId);
          if (!Number.isFinite(seq)) return;
          const outcome = buffer.push({ seq, type: eventType, payload });
          if (!outcome.accepted) return; // 重复事件丢弃（seq 去重）
          if (outcome.gap) {
            // 缺口：游标回拨到缺口起点，重连补历史，再刷新查询缓存
            const cursor = outcome.gap.expected - 1;
            buffer.rewind(cursor);
            setGapBackfills((count) => count + 1);
            next.close();
            openStream(cursor);
            void queryClient.invalidateQueries({ queryKey: ["task", taskId] });
            return;
          }
          if (eventType === "task.finished") setClosed(true);
          setEvents(buffer.all.map(toTaskEvent));
        });
      }
    };

    openStream(null);
    return () => {
      disposed = true;
      if (source) source.close();
    };
  }, [taskId, queryClient]);

  return { events, connected, closed, gapBackfills };
}

/* ---- W05 策略与审批 ---- */

export function useApprovals(taskId: string) {
  return useQuery({
    queryKey: ["approvals", taskId],
    queryFn: () =>
      apiRequest<ApprovalListResponse>(
        "/api/v1/tasks/" + encodeURIComponent(taskId) + "/approvals",
      ),
  });
}

export function useOperations(taskId: string) {
  return useQuery({
    queryKey: ["operations", taskId],
    queryFn: () =>
      apiRequest<OperationListResponse>(
        "/api/v1/tasks/" + encodeURIComponent(taskId) + "/operations",
      ),
  });
}

export function useDecideApproval(taskId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: {
      approvalId: string;
      decision: "approve" | "reject";
      reauthPassword?: string;
    }) =>
      apiRequest<DecisionResponse>(
        "/api/v1/tasks/" +
          encodeURIComponent(taskId) +
          "/approvals/" +
          encodeURIComponent(body.approvalId) +
          "/decision",
        {
          method: "POST",
          body: {
            decision: body.decision,
            reauth_password: body.reauthPassword ?? null,
          },
        },
      ),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["approvals", taskId] });
      queryClient.invalidateQueries({ queryKey: ["task", taskId] });
    },
  });
}

/* ---- W12 完整：健康 / 站内消息 / 知识 / 记忆 / 计划 / 会话 ---- */

export interface HealthResponse {
  status: string;
  version: string;
  tz: string;
  integrations: { spark: boolean; kb: boolean; executor: boolean };
}

export function useHealth() {
  return useQuery({
    queryKey: ["health"],
    queryFn: () => apiRequest<HealthResponse>("/api/v1/health"),
    retry: 1,
  });
}

export interface NotificationItem {
  notification_id: string;
  kind: string;
  title: string;
  body: string;
  channel: string;
  status: string;
  attempt: number;
  read_at: string | null;
  created_at: string | null;
}

export function useNotifications(status?: string) {
  return useQuery({
    queryKey: ["notifications", status ?? "all"],
    queryFn: () =>
      apiRequest<{ items: NotificationItem[] }>(
        "/api/v1/notifications" + (status ? "?status=" + encodeURIComponent(status) : ""),
      ),
  });
}

export function useMarkNotificationRead() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (notificationId: string) =>
      apiRequest<NotificationItem>(
        "/api/v1/notifications/" + encodeURIComponent(notificationId) + "/read",
        { method: "POST" },
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });
}

export interface KnowledgeHit {
  doc_id: string;
  rev: number;
  block: number;
  title: string;
  excerpt: string;
  citation: string;
  processing_allowed: boolean;
}

export interface MemoryItem {
  memory_id: string;
  project_id: string;
  state: string;
  content: string;
  source_ref: string | null;
  confidence_basis: string | null;
  supersedes_id: string | null;
  expires_at: string | null;
  version: number;
  created_at: string | null;
  updated_at: string | null;
}

export interface KnowledgeSearchResponse {
  query: string;
  project_id: string;
  items: KnowledgeHit[];
  restricted: KnowledgeHit[];
  memories: MemoryItem[];
  model_context_preview: string;
}

export function useKnowledgeSearch() {
  return useMutation({
    mutationFn: (body: { project_id: string; query: string }) =>
      apiRequest<KnowledgeSearchResponse>("/api/v1/knowledge/search", {
        method: "POST",
        body,
      }),
  });
}

export interface NoteDraft {
  draft_id: string;
  source: string;
  title: string;
  body: string;
  tags: string[];
  written: boolean;
}

export interface NoteReceipt {
  doc_id: string;
  rev: number;
  rag: boolean;
  inbox: boolean;
}

export function useCreateNoteDraft() {
  return useMutation({
    mutationFn: (body: { source: string; title: string; body: string; tags: string[] }) =>
      apiRequest<NoteDraft>("/api/v1/knowledge/notes", { method: "POST", body }),
  });
}

export function useConfirmNote() {
  return useMutation({
    mutationFn: (draftId: string) =>
      apiRequest<NoteReceipt>("/api/v1/knowledge/notes/confirm", {
        method: "POST",
        body: { draft_id: draftId },
        idempotencyKey: crypto.randomUUID(),
      }),
  });
}

export function useMemories(projectId: string | undefined) {
  return useQuery({
    queryKey: ["memories", projectId],
    queryFn: () =>
      apiRequest<{ items: MemoryItem[]; next_cursor: string | null }>(
        "/api/v1/memories?project_id=" + encodeURIComponent(projectId ?? ""),
      ),
    enabled: Boolean(projectId),
  });
}

export interface ScheduleOccurrence {
  at_utc: string;
  local_time: string;
}

export interface ScheduleItem {
  schedule_id: string;
  project_id: string;
  name: string;
  cron_expr: string;
  timezone: string;
  next_at: string;
  enabled: boolean;
  catchup_policy: string;
  workflow_template: Record<string, unknown> | null;
  next_occurrences: ScheduleOccurrence[];
  created_at: string | null;
  updated_at: string | null;
}

export interface ScheduleCreateBody {
  project_id: string;
  name: string;
  cron_expr: string;
  timezone: string;
  catchup_policy: "catchup_latest" | "skip";
  workflow_template?: Record<string, unknown> | null;
}

export interface ScheduleUpdateBody {
  name?: string;
  cron_expr?: string;
  timezone?: string;
  workflow_template?: Record<string, unknown> | null;
  catchup_policy?: "catchup_latest" | "skip";
  enabled?: boolean;
}

export function useSchedules() {
  return useQuery({
    queryKey: ["schedules"],
    queryFn: () => apiRequest<{ items: ScheduleItem[] }>("/api/v1/schedules"),
  });
}

export function useCreateSchedule() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ScheduleCreateBody) =>
      apiRequest<ScheduleItem>("/api/v1/schedules", { method: "POST", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["schedules"] }),
  });
}

export function useUpdateSchedule() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { scheduleId: string; patch: ScheduleUpdateBody }) =>
      apiRequest<ScheduleItem>("/api/v1/schedules/" + encodeURIComponent(body.scheduleId), {
        method: "PATCH",
        body: body.patch,
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["schedules"] }),
  });
}

export function useDeleteSchedule() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (scheduleId: string) =>
      apiRequest<void>("/api/v1/schedules/" + encodeURIComponent(scheduleId), {
        method: "DELETE",
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["schedules"] }),
  });
}

export function useSessions() {
  return useQuery({
    queryKey: ["sessions"],
    queryFn: () => apiRequest<SessionInfo[]>("/api/v1/sessions"),
  });
}

export function useRevokeSession() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: string) =>
      apiRequest<void>("/api/v1/sessions/" + encodeURIComponent(sessionId), {
        method: "DELETE",
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["sessions"] }),
  });
}

/* ---- W14 学习助手（/api/v1/lessons） ---- */

export interface LessonChapter {
  chapter_id: string;
  title: string;
  goal: string;
  example: string;
  exercise: string;
  exercise_kind: 'objective' | 'open';
  reference_answer: string;
  rubric: string[];
  uncertain: string;
}

export interface LessonAttempt {
  attempt_no: number;
  chapter_id: string;
  answer: string;
  correct: boolean | null;
  feedback: string;
  at: string;
}

export interface LessonProgress {
  schema_version: string;
  current_chapter_id: string | null;
  chapter_states: Record<string, string>;
  attempts: LessonAttempt[];
  pending_change?: Record<string, unknown> | null;
  remapped_reset?: string[];
}

export interface LessonItem {
  lesson_id: string;
  project_id: string;
  material_name: string;
  material_rev: number;
  fingerprint: string;
  status: string;
  chapters: LessonChapter[];
  progress: LessonProgress;
  created_at: string | null;
  updated_at: string | null;
}

export interface MaterialChangeView {
  added: string[];
  removed: string[];
  changed: string[];
  mapping: Record<string, string | null>;
  requires_confirmation: boolean;
}

export function useLessons(projectId?: string) {
  return useQuery({
    queryKey: ['lessons', projectId ?? 'all'],
    queryFn: () =>
      apiRequest<{ items: LessonItem[] }>(
        '/api/v1/lessons' + (projectId ? '?project_id=' + encodeURIComponent(projectId) : ''),
      ),
  });
}

export function useImportLesson() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: {
      project_id: string;
      material_name: string;
      filename: string;
      content: string;
    }) =>
      apiRequest<LessonItem>('/api/v1/lessons', {
        method: 'POST',
        body,
        idempotencyKey: crypto.randomUUID(),
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['lessons'] }),
  });
}

export function useLesson(lessonId: string | undefined) {
  return useQuery({
    queryKey: ['lesson', lessonId],
    queryFn: () =>
      apiRequest<LessonItem>('/api/v1/lessons/' + encodeURIComponent(lessonId ?? '')),
    enabled: Boolean(lessonId),
  });
}

export interface AnswerResult {
  correct: boolean | null;
  feedback: string;
  attempt_no: number;
  lesson: LessonItem;
}

export function useAnswerLesson(lessonId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { chapter_id: string; answer: string }) =>
      apiRequest<AnswerResult>('/api/v1/lessons/' + encodeURIComponent(lessonId) + '/answers', {
        method: 'POST',
        body,
        idempotencyKey: crypto.randomUUID(),
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['lesson', lessonId] }),
  });
}

export function useLessonProgress(lessonId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { action: 'skip' | 'restudy' | 'complete'; chapter_id?: string }) =>
      apiRequest<LessonItem>('/api/v1/lessons/' + encodeURIComponent(lessonId) + '/progress', {
        method: 'POST',
        body,
        idempotencyKey: crypto.randomUUID(),
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['lesson', lessonId] }),
  });
}

export function useReplaceMaterial(lessonId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { filename: string; content: string }) =>
      apiRequest<{ change: MaterialChangeView; lesson: LessonItem }>(
        '/api/v1/lessons/' + encodeURIComponent(lessonId) + '/material',
        { method: 'POST', body, idempotencyKey: crypto.randomUUID() },
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['lesson', lessonId] }),
  });
}

export function useConfirmMapping(lessonId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () =>
      apiRequest<{ lesson: LessonItem; reset: string[] }>(
        '/api/v1/lessons/' + encodeURIComponent(lessonId) + '/confirm-mapping',
        { method: 'POST', body: {}, idempotencyKey: crypto.randomUUID() },
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['lesson', lessonId] }),
  });
}

// ---- W16 模型配置 ----

export interface ModelProviderItem {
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
  created_at: string | null;
  updated_at: string | null;
}

export interface ModelProviderCreateBody {
  provider_id: string;
  kind: "private_net" | "cloud";
  base_url: string;
  models: string[];
  api_key_file?: string;
  quality_score?: number;
  available?: boolean;
  price?: Record<string, unknown> | null;
  simulated?: boolean;
  notes?: string;
}

export interface ModelRouteItem {
  purpose: string;
  provider_id: string;
  model_id: string | null;
}

export interface EffectiveRouteItem {
  purpose: string;
  provider_id: string | null;
  model_id: string | null;
  provider_available: boolean | null;
  provider_kind: string | null;
}

export interface RoutingLogEntry {
  ts?: string;
  purpose?: string;
  provider_id?: string;
  model_id?: string | null;
  [key: string]: unknown;
}

export function useModelProviders() {
  return useQuery({
    queryKey: ["models", "providers"],
    queryFn: () => apiRequest<{ providers: ModelProviderItem[] }>("/api/v1/models/providers"),
  });
}

export function useCreateModelProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: ModelProviderCreateBody) =>
      apiRequest<ModelProviderItem>("/api/v1/models/providers", {
        method: "POST",
        body,
        idempotencyKey: crypto.randomUUID(),
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["models"] }),
  });
}

export function useUpdateModelProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { providerId: string; patch: Partial<ModelProviderCreateBody> }) =>
      apiRequest<ModelProviderItem>("/api/v1/models/providers/" + encodeURIComponent(body.providerId), {
        method: "PATCH",
        body: body.patch,
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["models"] }),
  });
}

export function useDeleteModelProvider() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (providerId: string) =>
      apiRequest<void>("/api/v1/models/providers/" + encodeURIComponent(providerId), {
        method: "DELETE",
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["models"] }),
  });
}

export function useModelRoutes() {
  return useQuery({
    queryKey: ["models", "routes"],
    queryFn: () => apiRequest<{ routes: ModelRouteItem[] }>("/api/v1/models/routes"),
  });
}

export function useUpsertModelRoute() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { purpose: string; provider_id: string; model_id?: string | null }) =>
      apiRequest<ModelRouteItem>("/api/v1/models/routes", { method: "PUT", body }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["models"] }),
  });
}

export function useDeleteModelRoute() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (purpose: string) =>
      apiRequest<void>("/api/v1/models/routes/" + encodeURIComponent(purpose), {
        method: "DELETE",
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["models"] }),
  });
}

export function useEffectiveRoutes() {
  return useQuery({
    queryKey: ["models", "effective"],
    queryFn: () => apiRequest<{ routes: EffectiveRouteItem[] }>("/api/v1/models/effective"),
  });
}

export function useModelRoutingLog(limit = 50) {
  return useQuery({
    queryKey: ["models", "routing-log", limit],
    queryFn: () =>
      apiRequest<{ entries: RoutingLogEntry[] }>("/api/v1/models/routing-log?limit=" + limit),
  });
}
