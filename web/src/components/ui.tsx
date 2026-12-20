import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { STATUS, size, speed } from "../format";

// ---------------------------------------------------------------- icônes (traits)
const paths: Record<string, ReactNode> = {
  dash: <><rect x="3" y="3" width="7" height="9" /><rect x="14" y="3" width="7" height="5" /><rect x="14" y="12" width="7" height="9" /><rect x="3" y="16" width="7" height="5" /></>,
  list: <path d="M4 6h16M4 12h16M4 18h10" />,
  file: <><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z" /><path d="M14 3v6h6" /></>,
  cal: <><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M3 10h18M8 3v4M16 3v4" /></>,
  user: <><circle cx="12" cy="8" r="4" /><path d="M4 21a8 8 0 0 1 16 0" /></>,
  plus: <path d="M12 5v14M5 12h14" />,
  check: <path d="M5 12l5 5 9-10" />,
  x: <path d="M6 6l12 12M18 6L6 18" />,
  folder: <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />,
  up: <path d="M12 19V5M5 12l7-7 7 7" />,
  warn: <><path d="M12 3l10 18H2z" /><path d="M12 10v5M12 18v.5" /></>,
};

export function Icon({ name, size: s = 18, color = "currentColor", label }: { name: string; size?: number; color?: string; label?: string }) {
  return (
    <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke={color} strokeWidth={2} strokeLinecap="round"
      strokeLinejoin="round" aria-hidden={label ? undefined : true} role={label ? "img" : undefined} aria-label={label}
      style={{ flex: "none" }}>
      {paths[name]}
    </svg>
  );
}

export function Logo() {
  return (
    <svg width="28" height="28" viewBox="0 0 28 28" aria-hidden="true">
      <rect x="2" y="2" width="24" height="24" rx="7" fill="#2F8CFF" />
      <path d="M8 17l4-6 4 4 4-6" stroke="#fff" strokeWidth="2" fill="none" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export function Status({ status }: { status: string }) {
  const s = STATUS[status] || { label: status, tone: "gray" };
  return <span className={`status s-${s.tone}`}><i />{s.label}</span>;
}

export function Bar({ value, big, color }: { value: number; big?: boolean; color?: string }) {
  return (
    <div className={big ? "bar big" : "bar"} role="progressbar" aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}>
      <div style={{ width: `${Math.max(0, Math.min(100, value))}%`, background: color }} />
    </div>
  );
}

// ---------------------------------------------------------------- notifications
interface ToastMsg { text: string; bad?: boolean }
const ToastCtx = createContext<(text: string, bad?: boolean) => void>(() => undefined);
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [msg, setMsg] = useState<ToastMsg | null>(null);
  const timer = useRef<number>();
  const show = useCallback((text: string, bad?: boolean) => {
    setMsg({ text, bad });
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setMsg(null), bad ? 8000 : 4000);
  }, []);
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {msg && <div className={msg.bad ? "toast bad" : "toast"} role={msg.bad ? "alert" : "status"}>{msg.text}</div>}
    </ToastCtx.Provider>
  );
}

// ---------------------------------------------------------------- rafraîchissement
export function usePoll<T>(path: string | null, intervalMs = 2000): { data: T | null; error: string | null; reload: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!path) return;
    let alive = true;
    let timer: number;
    const load = async () => {
      try {
        const d = await api.get<T>(path);
        if (alive) { setData(d); setError(null); }
      } catch (e) {
        if (alive) setError((e as Error).message);
      }
      if (alive && intervalMs > 0) timer = window.setTimeout(load, document.hidden ? intervalMs * 5 : intervalMs);
    };
    load();
    return () => { alive = false; window.clearTimeout(timer); };
  }, [path, intervalMs, tick]);
  return { data, error, reload: () => setTick((t) => t + 1) };
}

// ---------------------------------------------------------------- graphique du débit
export function ThroughputChart({ points }: { points: { t: number; bps: number; throttled: boolean }[] }) {
  const W = 760, H = 170;
  if (!points.length) {
    return <div className="empty">Le graphique se remplit pendant la copie (un point par minute).</div>;
  }
  const max = Math.max(...points.map((p) => p.bps), 1) * 1.1;
  const n = Math.max(points.length, 48);
  const bw = W / n;
  const start = new Date(points[0].t * 1000);
  const end = new Date(points[points.length - 1].t * 1000);
  const hhmm = (d: Date) => d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  return (
    <svg viewBox={`0 0 ${W} ${H + 24}`} width="100%" role="img"
      aria-label={`Débit de ${hhmm(start)} à ${hhmm(end)}, maximum ${speed(max / 1.1)}`}>
      <line x1="0" y1={H} x2={W} y2={H} stroke="#CFD7E0" />
      <text x="4" y="12" fontSize="11" fill="#5B6774">{speed(max / 1.1)}</text>
      {points.map((p, i) => {
        const h = Math.max(1.5, (p.bps / max) * H);
        const x = (n - points.length + i) * bw;
        return <rect key={i} x={x + 1} y={H - h} width={Math.max(1, bw - 2)} height={h} rx="1.5" fill={p.throttled ? "#C77700" : "#0B5CAD"} />;
      })}
      <text x={(n - points.length) * bw} y={H + 18} fontSize="11" fill="#5B6774">{hhmm(start)}</text>
      <text x={W} y={H + 18} fontSize="11" fill="#5B6774" textAnchor="end">{hhmm(end)}</text>
    </svg>
  );
}

// ---------------------------------------------------------------- choix d'un répertoire du serveur
interface BrowseResult { path: string; parent: string | null; dirs: { name: string; path: string }[] }

export function PathPicker({ initial, onPick, onClose }: { initial: string; onPick: (p: string) => void; onClose: () => void }) {
  const [path, setPath] = useState(initial);
  const [res, setRes] = useState<BrowseResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api.get<BrowseResult>(`/api/browse?path=${encodeURIComponent(path)}`)
      .then((r) => { setRes(r); setErr(null); })
      .catch((e) => { setErr(e.message); if (path) setPath(""); });
  }, [path]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="pp-title" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h2 id="pp-title">Choisir le répertoire source</h2>
          <button className="btn small" onClick={onClose} aria-label="Fermer"><Icon name="x" /></button>
        </div>
        <div className="modal-body">
          <div className="mono" style={{ marginBottom: 8 }}>{res?.path || "Racines autorisées"}</div>
          {err && <div className="error-text">{err}</div>}
          <ul className="dir-list">
            {res && res.parent !== null && (
              <li><button onClick={() => setPath(res.parent || "")}><Icon name="up" />Dossier parent</button></li>
            )}
            {res?.dirs.map((d) => (
              <li key={d.path}><button onClick={() => setPath(d.path)}><Icon name="folder" color="#5B6774" />{d.name}</button></li>
            ))}
            {res && !res.dirs.length && <li className="muted" style={{ padding: 8 }}>Aucun sous-répertoire</li>}
          </ul>
        </div>
        <div className="modal-foot">
          <button className="btn" onClick={onClose}>Annuler</button>
          <button className="btn primary" disabled={!res?.path} onClick={() => { onPick(res!.path); onClose(); }}>Choisir ce répertoire</button>
        </div>
      </div>
    </div>
  );
}

export function ConfirmButton({ label, confirm, onConfirm, className = "btn danger" }: { label: string; confirm: string; onConfirm: () => void; className?: string }) {
  return <button className={className} onClick={() => window.confirm(confirm) && onConfirm()}>{label}</button>;
}

export function fmtCounts(c: { files: number; bytes: number } | undefined): string {
  return c ? `${c.files.toLocaleString("fr-FR")} (${size(c.bytes)})` : "0";
}
