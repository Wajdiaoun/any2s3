import { lang, t } from "./i18n";
// Accès à l'API : cookies de session, en-tête anti-CSRF, erreurs lisibles.

export class ApiError extends Error {
  status: number;
  details: { loc: string; msg: string }[];
  data: Record<string, unknown> | null;
  constructor(status: number, message: string, details: { loc: string; msg: string }[] = [], data: Record<string, unknown> | null = null) {
    super(message);
    this.status = status;
    this.details = details;
    this.data = data;
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  // la langue des messages du serveur suit celle de l'interface
  const headers: Record<string, string> = { "X-Requested-With": "any2s3", "Accept-Language": lang };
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
      window.dispatchEvent(new Event("any2s3:logout"));
    }
    const detail = typeof data === "object" && data ? (data as { detail?: unknown }).detail : data;
    if (Array.isArray(detail)) {
      const items = detail as { loc: string; msg: string }[];
      throw new ApiError(res.status, items.map((d) => `${d.loc} : ${d.msg}`).join(" · "), items);
    }
    if (detail && typeof detail === "object") {
      const obj = detail as Record<string, unknown>;
      throw new ApiError(res.status, String(obj.message || res.statusText), [], obj);
    }
    if (typeof detail === "string" && detail.trim().startsWith("<")) {
      // page d'erreur HTML d'un proxy (nginx 502/504...)
      throw new ApiError(res.status, res.status === 504 ? t("Le serveur n'a pas répondu à temps (délai dépassé)") : t("Erreur {status} du serveur web", { status: res.status }));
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
export interface Me { username: string; role: Role; version: string; lang?: string | null }

export interface Counts { [status: string]: { files: number; bytes: number } }

export interface ActiveFile {
  path: string; size: number; step: string; step_label: string; done: number; total: number;
  parts_total: number; parts_done: number; seconds: number; step_seconds: number;
}
export interface HistoryPoint { t: number; dt?: number; bps: number; fps?: number; throttled: boolean; limit?: number | null }
export interface PhaseSpan { phase: string; label: string; start: number; end: number | null }
export interface Outage { kind: "source" | "s3"; since: number; end?: number; reason: string; checks: number; stopped?: boolean }
export interface OutageLive { kind: "source" | "s3"; label: string; since: number; seconds: number; reason: string; checks: number; next_check: number; give_up_at: number | null }
export interface Resilience {
  source_unavailable?: "wait" | "stop"; s3_unavailable?: "wait" | "stop"; check_every?: string; max_wait?: string;
  after_restart?: "auto" | "manual"; quick_resume?: boolean; retry_passes?: number;
}
export interface ScanLive { files: number; bytes: number; excluded: number; deferred: number; dirs: number; errors: number; seconds: number; current: string }

export interface RunSummary {
  status: string; error: string | null; seconds: number; report: string | null; run_id?: string;
  started_at?: string; finished_at?: string; files_done?: number; files_skipped?: number; files_failed?: number;
  bytes_sent?: number; bytes_resumed?: number; avg_bps?: number; avg_files_per_sec?: number; peak_bps?: number;
  scan_seconds?: number; copy_seconds?: number; scan?: { files: number; bytes: number; dirs: number } | null;
  bottleneck?: Bottleneck | null; history?: HistoryPoint[]; phases?: PhaseSpan[]; has_log?: boolean; outages?: Outage[]; quick_resume?: boolean;
}

export interface JobState {
  name: string;
  running: boolean;
  status: string;
  error: string | null;
  counts: Counts;
  run_id?: string;
  phase?: string;
  phase_label?: string;
  phase_since?: number;
  paused?: boolean;
  total_bytes?: number;
  total_files?: number;
  progress_bytes?: number;
  files_done?: number;
  files_skipped?: number;
  files_failed?: number;
  files_active?: number;
  bytes_sent?: number;
  bytes_resumed?: number;
  throughput?: number;
  throughput_avg?: number;
  throughput_peak?: number;
  files_rate?: number;
  files_rate_avg?: number;
  copy_seconds?: number;
  rate_limit?: number | null;
  eta?: string | null;
  started_at?: number | null;
  last_activity?: number;
  scan?: ScanLive | null;
  log_level?: string;
  active?: ActiveFile[];
  history?: HistoryPoint[];
  spark?: HistoryPoint[];
  phases?: PhaseSpan[];
  outage?: OutageLive | null;
  outages?: Outage[];
  bottleneck?: Bottleneck | null;
  quick_resume?: boolean;
  resilience?: Resilience;
  interrupted_by_restart?: number | null;
  resume?: { quick: boolean; left?: number; scan_finished_at?: string | null };
  result?: RunSummary;
  last_run?: string;
}

/** Où passe le temps des fils de copie, et ce qui limite la copie. */
export interface Bottleneck {
  cause: "read" | "send" | "throttle" | "memory" | "control" | "balanced"; seconds: number;
  shares: { read: number; send: number; throttle: number; memory: number; control: number };
}

export interface ActivityTotals { bytes: number; files: number; skipped: number; busy_seconds: number; avg_bps: number | null; peak_bps: number }
export interface PastRun {
  job: string; run_id: string; started: number; finished: number; status: string; files_done: number; files_skipped: number; files_failed: number;
  bytes_sent: number; copy_seconds: number; avg_bps: number; outages: number; error: string | null;
}
export interface Overview {
  period: string; edges: number[]; now: number; since: number | null;
  jobs: { name: string; bytes: number[]; files: number[]; total_bytes: number; total_files: number }[];
  totals: ActivityTotals; previous: ActivityTotals | null; recent: PastRun[];
  runs: { count: number; completed: number; failed: number; interrupted: number; outages: number; outage_seconds: number };
}
export interface SystemView {
  cpus: number | null; mem_total: number | null; load: number | null; disk: { total: number; free: number } | null; interfaces: string[];
  points: { t: number; cpu: number; iowait: number; app_cpu: number; mem: number; app_mem: number; rx: number; tx: number }[];
}
export interface Part { files: number; bytes: number; copied_files: number; copied_bytes: number; failed_files: number; failed_bytes: number }
export interface Ranking { items: (Part & { name: string | null })[]; count: number; other: Part | null }
export interface Insights {
  total: Part; dirs: Ranking; types: Ranking; years: (Part & { year: number })[]; computed_at: number; seconds: number;
  sizes: (Part & { low: number; high: number | null; avg_seconds: number | null; rate: number | null })[];
  failures: { code: string | null; files: number; bytes: number; example_id: number; message: string | null; diagnosis: Diagnosis | null }[];
  slowest: { id: number; path: string; size: number; seconds: number }[];
}
export interface InsightsView { data: Insights | null; computing: boolean; error: string | null }

export interface ProfileSummary {
  name: string;
  source?: string;
  source_type?: "files" | "s3";
  endpoint?: string | null;
  bucket?: string;
  prefix?: string;
  job?: JobState;
  invalid?: string;
  rate?: string | null;
  schedule?: { timezone: string; windows: Window[] };
}

export interface Window { days: string[]; from: string; to: string; rate: string }

export interface S3Location {
  endpoint?: string; region?: string; bucket: string; prefix?: string; credentials?: string;
  addressing_style?: string; verify_tls?: boolean; ca_bundle?: string;
}

export interface ProfileData {
  version?: number;
  name: string;
  source: {
    type?: "files" | "s3"; path?: string; s3?: S3Location; follow_symlinks?: boolean; min_age?: string; exclude?: string[];
  };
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
  logs?: { level?: string; keep_runs?: number; max_size?: string; max_files?: number; compress?: boolean; lang?: "fr" | "en" | "" };
  resilience?: Resilience;
}

export interface FileRow {
  id: number; path: string; key: string | null; size: number; error: string | null; attempts: number;
  status: string; mtime: number | null; started: number | null; finished: number | null; duration: number | null;
  rate: number | null; sha256: string | null;
}

export interface IndexInfo { state: "ready" | "building" | "waiting" | "small" | "off" | "unsupported" | "disk"; percent: number; files: number; size: number; converting: boolean }
export interface FileSearch { rows: FileRow[]; more: boolean; partial: boolean; found: number | null; index: IndexInfo }

export interface FileEvent { at: number; run: string | null; kind: string; code: string | null; step: string | null; message: string }
export interface Diagnosis { title: string; advice: string }
export interface FileDetail {
  file: FileRow & {
    source_path: string; etag: string | null; uid: number | null; gid: number | null; mode: string | null;
    updated: number; status_label: string; source_type: "files" | "s3";
  };
  events: FileEvent[];
  diagnosis: Diagnosis | null;
}
export interface FileCheck {
  ok: boolean; path: string; code: string | null; changed?: boolean;
  steps: { label: string; ok: boolean; detail: string; code: string | null }[];
  diagnosis: Diagnosis | null;
}
export interface LogSearch {
  lines: { run: string; t: string; level: string; thread: string; msg: string }[];
  truncated: boolean; runs_searched: number; runs: string[]; next: string | null; erased: ErasedLogs[];
}

export interface ProbeStep { id: string; label: string; status: "pending" | "running" | "ok" | "warn" | "fail" | "skip"; detail: string; hint: string; ms: number | null }
export interface ProbeState { id: string; profile: string; steps: ProbeStep[]; done: boolean; ok: boolean; failures: number; warnings: number; current: string | null; elapsed: number }

export interface LogLine { t: string; level: string; thread: string; msg: string }
export interface ErasedLogs { run: string; files: number; before: string }
export interface LogResult { run: string | null; runs: string[]; lines: LogLine[]; truncated: boolean; erased: ErasedLogs | null }

export interface TargetInfo {
  code: "target_changed"; message: string; changed: string[];
  old: Record<string, string | null>; new: Record<string, string | null>;
  copied_files: number; copied_bytes: number; open_uploads: number;
}
