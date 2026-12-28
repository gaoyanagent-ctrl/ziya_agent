/* 数据层：react-query 钩子 + SSE 事件流钩子（W02 契约：Last-Event-ID 自动续传）。 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { apiRequest, uploadFile } from "./client";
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
  TaskSnapshot,
} from "./types";

export function useTasks() {
  return useQuery({
    queryKey: ["tasks"],
    queryFn: () => apiRequest<TaskListResponse>("/api/v1/tasks?limit=50"),
  });
}

export function useTask(taskId: string) {
  return useQuery({
    queryKey: ["task", taskId],
    queryFn: () => apiRequest<TaskSnapshot>("/api/v1/tasks/" + encodeURIComponent(taskId)),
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

/** SSE 事件流：EventSource 自动携带 Cookie 并在重连时发送 Last-Event-ID。
 * 服务端帧格式：id=seq、event=事件类型、data=JSON 负载（W02 契约）。 */
const SSE_EVENT_TYPES = [
  "task.created",
  "task.status",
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
} {
  const [events, setEvents] = useState<TaskEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const [closed, setClosed] = useState(false);

  useEffect(() => {
    if (!taskId) return;
    const source = new EventSource("/api/v1/tasks/" + encodeURIComponent(taskId) + "/events");
    source.onopen = () => setConnected(true);
    const listeners: Array<[string, (message: MessageEvent) => void]> = [];
    for (const eventType of SSE_EVENT_TYPES) {
      const handler = (message: MessageEvent) => {
        let payload: Record<string, unknown>;
        try {
          payload = JSON.parse(message.data) as Record<string, unknown>;
        } catch {
          return;
        }
        if (eventType === "task.finished") setClosed(true);
        setEvents((previous) => [
          ...previous,
          { id: Number(message.lastEventId), event: eventType, data: payload },
        ]);
      };
      source.addEventListener(eventType, handler);
      listeners.push([eventType, handler]);
    }
    source.onerror = () => setConnected(false);
    return () => {
      for (const [eventType, handler] of listeners) {
        source.removeEventListener(eventType, handler);
      }
      source.close();
    };
  }, [taskId]);

  return { events, connected, closed };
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
