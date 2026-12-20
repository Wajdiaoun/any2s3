// Accès à l'API : cookies de session, en-tête anti-CSRF, erreurs lisibles.

export class ApiError extends Error {
  status: number;
  details: { loc: string; msg: string }[];
  constructor(status: number, message: string, details: { loc: string; msg: string }[] = []) {
    super(message);
    this.status = status;
    this.details = details;
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { "X-Requested-With": "nfs2s3" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(path, {
    method,
    headers,
    credentials: "same-origin",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const ctype = res.headers.get("content-type") || "";
  const data = ctype.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) {
    if (res.status === 401 && path !== "/api/auth/login" && path !== "/api/auth/me") {
      window.dispatchEvent(new Event("nfs2s3:logout"));
    }
    const detail = typeof data === "object" && data ? (data as { detail?: unknown }).detail : data;
    if (Array.isArray(detail)) {
      const items = detail as { loc: string; msg: string }[];
      throw new ApiError(res.status, items.map((d) => `${d.loc} : ${d.msg}`).join(" · "), items);
    }
    throw new ApiError(res.status, String(detail || res.statusText));
  }
  return data as T;
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, body ?? {}),
  put: <T>(path: string, body: unknown) => request<T>("PUT", path, body),
  del: <T>(path: string) => request<T>("DELETE", path),
};

// ---------------------------------------------------------------- types
export type Role = "viewer" | "operator" | "admin";
export interface Me { username: string; role: Role; version: string }

export interface Counts { [status: string]: { files: number; bytes: number } }

export interface JobState {
  name: string;
  running: boolean;
  status: string;
  error: string | null;
  counts: Counts;
  phase?: string;
  paused?: boolean;
  total_bytes?: number;
  total_files?: number;
  progress_bytes?: number;
  files_done?: number;
  files_skipped?: number;
  files_failed?: number;
  bytes_sent?: number;
  bytes_resumed?: number;
  throughput?: number;
  rate_limit?: number | null;
  eta?: string | null;
  started_at?: number | null;
  active?: { path: string }[];
  history?: { t: number; bps: number; throttled: boolean }[];
  result?: { status: string; error: string | null; seconds: number; report: string | null };
  last_run?: string;
}

export interface ProfileSummary {
  name: string;
  source?: string;
  endpoint?: string | null;
  bucket?: string;
  prefix?: string;
  job?: JobState;
  invalid?: string;
  rate?: string | null;
  schedule?: { timezone: string; windows: Window[] };
}

export interface Window { days: string[]; from: string; to: string; rate: string }

export interface ProfileData {
  version?: number;
  name: string;
  source: { path: string; follow_symlinks?: boolean; min_age?: string; exclude?: string[] };
  destination: {
    endpoint?: string; region?: string; bucket: string; prefix?: string; credentials?: string;
    storage_class?: string; addressing_style?: string; verify_tls?: boolean; ca_bundle?: string;
  };
  network?: { proxy?: string; proxy_credentials?: string; no_proxy?: string[]; connect_timeout?: number; read_timeout?: number };
  copy?: {
    workers?: number; part_concurrency?: number; part_size?: string; multipart_threshold?: string;
    max_part_size?: string; max_parts?: number; max_object_size?: string; memory_budget?: string;
    verify?: string; overwrite?: string; rate?: string; preserve_metadata?: boolean; check_etag?: boolean; retries?: number;
  };
  schedule?: { timezone?: string; windows?: Window[] };
}

export interface FileRow { id: number; path: string; key: string | null; size: number; error: string | null; attempts: number }
export interface Check { name: string; ok: boolean; detail: string }
