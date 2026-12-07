// API client: bearer token + workspace header, transparent refresh-token rotation,
// structured errors. Tokens live in localStorage (desktop app: Tauri secure store later).

export const API_BASE = (process.env.NEXT_PUBLIC_API_URL ?? "").replace(/\/$/, "");

export type Workspace = {
  workspace_id: string;
  workspace_name: string;
  tenant_id: string;
  tenant_name: string;
  account_type: string;
  role: string;
  role_name_gu?: string | null;
  permissions: string[];
};

export type Session = {
  access_token: string;
  refresh_token: string;
  user_id: string;
  workspaces: Workspace[];
};

const SESSION_KEY = "scp.session";
const WORKSPACE_KEY = "scp.workspace";
const DEVICE_KEY = "scp.device";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
  ) {
    super(message);
  }
}

const isBrowser = () => typeof window !== "undefined";

export function loadSession(): Session | null {
  if (!isBrowser()) return null;
  try {
    return JSON.parse(localStorage.getItem(SESSION_KEY) || "null");
  } catch {
    return null;
  }
}

export function saveSession(s: Session | null) {
  if (!isBrowser()) return;
  if (s) localStorage.setItem(SESSION_KEY, JSON.stringify(s));
  else localStorage.removeItem(SESSION_KEY);
  window.dispatchEvent(new Event("scp-session"));
}

export function currentWorkspaceId(): string | null {
  if (!isBrowser()) return null;
  return localStorage.getItem(WORKSPACE_KEY);
}

export function setWorkspaceId(id: string) {
  localStorage.setItem(WORKSPACE_KEY, id);
  window.dispatchEvent(new Event("scp-session"));
}

export function deviceId(): string {
  let id = localStorage.getItem(DEVICE_KEY);
  if (!id) {
    id = `web-${crypto.randomUUID()}`;
    localStorage.setItem(DEVICE_KEY, id);
  }
  return id;
}

type Options = {
  method?: string;
  body?: unknown;
  form?: FormData;
  query?: Record<string, string | number | boolean | null | undefined>;
  raw?: boolean; // return the Response (downloads)
  auth?: boolean;
};

let refreshing: Promise<boolean> | null = null;

async function refresh(): Promise<boolean> {
  const s = loadSession();
  if (!s) return false;
  refreshing ??= (async () => {
    try {
      const r = await fetch(`${API_BASE}/api/v1/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: s.refresh_token }),
      });
      if (!r.ok) return false;
      const t = await r.json();
      saveSession({ ...s, access_token: t.access_token, refresh_token: t.refresh_token });
      return true;
    } catch {
      return false;
    } finally {
      setTimeout(() => (refreshing = null), 0);
    }
  })();
  return refreshing;
}

async function toError(r: Response): Promise<ApiError> {
  let body: any = null;
  try {
    body = await r.json();
  } catch {
    /* not JSON */
  }
  const err = body?.error ?? body?.detail;
  if (err && typeof err === "object" && !Array.isArray(err)) {
    return new ApiError(r.status, err.code ?? "error", err.message ?? JSON.stringify(err), err.details ?? err.errors);
  }
  if (Array.isArray(err)) {
    const msg = err.map((e: any) => `${(e.loc ?? []).slice(1).join(".")}: ${e.msg}`).join("; ");
    return new ApiError(r.status, "validation", msg, err);
  }
  return new ApiError(r.status, "error", typeof err === "string" ? err : r.statusText);
}

export async function api<T = any>(path: string, opts: Options = {}, retried = false): Promise<T> {
  const s = loadSession();
  const headers: Record<string, string> = {};
  if (opts.auth !== false && s) headers.Authorization = `Bearer ${s.access_token}`;
  const ws = currentWorkspaceId();
  if (ws) headers["X-Workspace-Id"] = ws;
  if (isBrowser()) headers["X-Device-Id"] = deviceId();
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const qs = opts.query
    ? "?" +
      new URLSearchParams(
        Object.entries(opts.query)
          .filter(([, v]) => v !== undefined && v !== null && v !== "")
          .map(([k, v]) => [k, String(v)]),
      ).toString()
    : "";
  let r: Response;
  try {
    r = await fetch(`${API_BASE}/api/v1${path}${qs}`, { method: opts.method ?? "GET", headers, body });
  } catch {
    throw new ApiError(0, "offline", "Server unreachable / સર્વર સાથે જોડાણ નથી");
  }
  if (r.status === 401 && opts.auth !== false && !retried && s) {
    if (await refresh()) return api<T>(path, opts, true);
    saveSession(null);
  }
  if (!r.ok) throw await toError(r);
  if (opts.raw) return r as unknown as T;
  if (r.status === 204) return undefined as T;
  return r.json();
}

export async function download(path: string, body: unknown | undefined, filename: string) {
  const r = await api<Response>(path, { method: body === undefined ? "GET" : "POST", body, raw: true });
  const blob = await r.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
