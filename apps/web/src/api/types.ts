/* 响应侧本地类型：后端响应 DTO 未进入 OpenAPI components，按契约快照行为定义。
 * 请求侧类型使用 src/api/schema.d.ts（openapi-typescript 生成）。 */

import type { components } from "./schema";

export type LoginRequest = components["schemas"]["LoginRequest"];
export type CreateTaskRequest = components["schemas"]["CreateTaskRequest"];
export type CommandRequest = components["schemas"]["CommandRequest"];
export type CreateProjectRequest = components["schemas"]["CreateProjectRequest"];
export type SessionInfo = components["schemas"]["SessionInfo"];

export interface LoginResponse {
  session: SessionInfo;
  csrf_token: string;
}

export interface TaskSnapshot {
  id: string;
  project_id: string;
  kind: string;
  goal: string;
  status: string;
  version: number;
  privacy: string;
  priority: number;
  parent_id?: string | null;
  available_actions: string[];
  last_seq?: number;
  events_url?: string;
  created_at: string;
  updated_at: string;
}

export interface TaskListItem {
  id: string;
  project_id: string;
  kind: string;
  status: string;
  version: number;
  available_actions: string[];
  created_at: string;
  updated_at: string;
  goal?: string;
}

export interface TaskListResponse {
  items: TaskListItem[];
  next_cursor: string | null;
}

export interface TaskEvent {
  id: number;
  event: string;
  data: Record<string, unknown>;
}

export interface ProjectSummary {
  id: string;
  name: string;
  privacy: string;
  created_at: string;
  updated_at: string;
  progress: { artifact_count: number; task_count: number };
}

export interface ProjectListResponse {
  items: ProjectSummary[];
  next_cursor: string | null;
}

export interface ArtifactItem {
  id: string;
  task_id: string;
  filename: string;
  mime: string;
  sha256: string;
  size: number;
  created_at: string;
}

export interface ArtifactListResponse {
  items: ArtifactItem[];
  next_cursor: string | null;
}

export interface ExportManifest {
  schema_version: number;
  exported_at: string;
  project: { id: string; name: string; privacy: string };
  artifacts: Array<Record<string, unknown>>;
  hash_verified: boolean;
}
