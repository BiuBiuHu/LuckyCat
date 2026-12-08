const API_BASE = (import.meta.env.VITE_API_BASE || "").replace(/\/$/, "");

export function apiUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  return `${API_BASE}${path.startsWith("/") ? path : `/${path}`}`;
}

/** 接口返回的业务错误。code 是后端给的稳定标识（如 AUTH_INVITE_REQUIRED），界面按它分支。 */
export class ApiError extends Error {
  status: number;
  code: string;
  extra: Record<string, unknown>;

  constructor(message: string, status: number, code = "", extra: Record<string, unknown> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.extra = extra;
  }
}

export class AuthRequiredError extends ApiError {
  constructor(message = "未登录", code = "", extra: Record<string, unknown> = {}) {
    super(message, 401, code, extra);
    this.name = "AuthRequiredError";
  }
}

type ParsedError = { message: string; code: string; extra: Record<string, unknown> };

async function parseError(resp: Response): Promise<ParsedError> {
  const text = await resp.text().catch(() => "");
  try {
    const data = JSON.parse(text);
    const detail = data?.detail;
    if (detail && typeof detail === "object" && !Array.isArray(detail)) {
      return {
        message: String(detail.message || ""),
        code: String(detail.code || ""),
        extra: detail as Record<string, unknown>,
      };
    }
    if (Array.isArray(detail)) {
      // FastAPI 的参数校验错误
      return { message: "输入有误，请检查后重试", code: "VALIDATION", extra: {} };
    }
    return { message: String(detail || data?.error || ""), code: "", extra: {} };
  } catch {
    return { message: text.slice(0, 200), code: "", extra: {} };
  }
}

export async function api<T = unknown>(
  path: string,
  init: RequestInit = {}
): Promise<T> {
  const headers = new Headers(init.headers || {});
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(apiUrl(path), {
    ...init,
    headers,
    credentials: "include",
  });
  if (resp.status === 401) {
    const err = await parseError(resp);
    throw new AuthRequiredError(err.message || "未登录", err.code, err.extra);
  }
  if (!resp.ok) {
    const err = await parseError(resp);
    throw new ApiError(err.message || `HTTP ${resp.status}`, resp.status, err.code, err.extra);
  }
  if (resp.status === 204) return undefined as T;
  const ct = resp.headers.get("content-type") || "";
  if (ct.includes("application/json")) return (await resp.json()) as T;
  return (await resp.text()) as T;
}

/** 始终按文本读取（会话/run 文件预览）。 */
export async function apiText(path: string, init: RequestInit = {}): Promise<string> {
  const resp = await fetch(apiUrl(path), { ...init, credentials: "include" });
  if (resp.status === 401) throw new AuthRequiredError("未登录");
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return await resp.text();
}

export { API_BASE };
