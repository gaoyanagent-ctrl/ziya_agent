/* API 客户端：同源 Cookie 会话 + CSRF 头 + 契约错误体映射（Atlas-02 §6）。 */

export interface ApiErrorBody {
  code: string;
  message: string;
  trace_id: string;
  retryable: boolean;
  details?: Record<string, unknown>;
}

export class ApiClientError extends Error {
  status: number;
  code: string;
  traceId: string;
  retryable: boolean;

  constructor(body: ApiErrorBody, status: number) {
    super(body.message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = body.code;
    this.traceId = body.trace_id;
    this.retryable = body.retryable;
  }
}

/** CSRF 令牌携带通道（double-submit）：优先读非 HttpOnly 的 atlas_csrf cookie——
 * 它与会话 cookie 在每次登录时同步写入，关页/新标签页/跨标签页重登录均存活，
 * 且始终与当前会话绑定；服务端仍以会话摘要校验，cookie 本身不足以通过。
 * cookie 不可用（隐私模式等）时回退 sessionStorage（旧通道，关页即清）。 */
const CSRF_STORAGE_KEY = "atlas_csrf_token";
const CSRF_COOKIE_NAME = "atlas_csrf";

function readCsrfCookie(): string | null {
  try {
    for (const part of document.cookie.split(";")) {
      const idx = part.indexOf("=");
      if (idx < 0) continue;
      if (part.slice(0, idx).trim() === CSRF_COOKIE_NAME) {
        return decodeURIComponent(part.slice(idx + 1).trim());
      }
    }
  } catch {
    /* 非浏览器环境忽略 */
  }
  return null;
}

export function getCsrfToken(): string | null {
  const fromCookie = readCsrfCookie();
  if (fromCookie) return fromCookie;
  try {
    return sessionStorage.getItem(CSRF_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setCsrfToken(token: string | null): void {
  try {
    if (token) sessionStorage.setItem(CSRF_STORAGE_KEY, token);
    else sessionStorage.removeItem(CSRF_STORAGE_KEY);
  } catch {
    /* 隐私模式下忽略 */
  }
}

export interface RequestOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  idempotencyKey?: string;
  signal?: AbortSignal;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { ...(options.headers ?? {}) };
  const method = options.method ?? "GET";
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (options.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  if (method !== "GET" && method !== "HEAD") {
    const csrf = getCsrfToken();
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    signal: options.signal,
  });
  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get("content-type") ?? "";
  if (!contentType.includes("application/json")) {
    if (!response.ok) throw new ApiClientError({ code: "HTTP_" + response.status, message: "请求失败", trace_id: "", retryable: false }, response.status);
    return (await response.text()) as unknown as T;
  }
  const data = await response.json();
  if (!response.ok) {
    throw new ApiClientError(data as ApiErrorBody, response.status);
  }
  return data as T;
}

/** 上传（multipart）：Idempotency-Key 必填（契约）。 */
export async function uploadFile(
  file: File,
  projectId: string | null,
  taskId: string | null,
): Promise<Record<string, unknown>> {
  const form = new FormData();
  form.append("file", file);
  if (projectId) form.append("project_id", projectId);
  if (taskId) form.append("task_id", taskId);
  const headers: Record<string, string> = {};
  headers["Idempotency-Key"] = crypto.randomUUID();
  const csrf = getCsrfToken();
  if (csrf) headers["X-CSRF-Token"] = csrf;
  const response = await fetch("/api/v1/uploads", {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: form,
  });
  const data = await response.json();
  if (!response.ok) throw new ApiClientError(data as ApiErrorBody, response.status);
  return data as Record<string, unknown>;
}

export function downloadUrl(artifactId: string): string {
  return "/api/v1/artifacts/" + encodeURIComponent(artifactId) + "/download";
}
