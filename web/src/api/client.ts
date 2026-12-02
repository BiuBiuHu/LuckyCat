const API_BASE = (import.meta.env.VITE_API_BASE || "").replace(/\/$/, "");

export function apiUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  return `${API_BASE}${path.startsWith("/") ? path : `/${path}`}`;
}

export class AuthRequiredError extends Error {
  constructor(message = "未登录") {
    super(message);
    this.name = "AuthRequiredError";
  }
}

async function parseError(resp: Response): Promise<string> {
  try {
    const data = await resp.json();
    return data.detail || data.error || "";
  } catch {
    return await resp.text().catch(() => "");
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
    throw new AuthRequiredError(await parseError(resp) || "未登录");
  }
  if (!resp.ok) {
    const detail = await parseError(resp);
    throw new Error(detail || `HTTP ${resp.status}`);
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
