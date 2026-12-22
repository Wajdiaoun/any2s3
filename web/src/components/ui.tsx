import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { STATUS, size } from "../format";
import { LOCALE, t } from "../i18n";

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
  minus: <path d="M7 12h10" />,
  download: <path d="M12 4v12M6 10l6 6 6-6M4 20h16" />,
  refresh: <><path d="M20 11a8 8 0 1 0-2.3 5.7" /><path d="M20 5v6h-6" /></>,
  search: <><circle cx="11" cy="11" r="7" /><path d="M20 20l-4-4" /></>,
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

/** Logo « Confluence » : plusieurs flux (NFS, SMB, S3…) qui se rejoignent dans un seau S3.
 *  « dark » : sur fond sombre (menu), pastille bleue ; « light » : sur fond clair, pastille bleu nuit. */
export function Logo({ size = 30, variant = "dark" }: { size?: number; variant?: "dark" | "light" }) {
  const dark = variant === "dark";
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true" style={{ flex: "none" }}>
      <rect width="64" height="64" rx="15" fill={dark ? "#2F80ED" : "#0F1B2D"} />
      <path d="M11 19 C 24 19, 26 32, 39 32" fill="none" stroke={dark ? "#FFFFFF" : "#38BDF8"} strokeWidth="5" strokeLinecap="round" />
      <path d="M11 32 L 39 32" fill="none" stroke="#FFFFFF" strokeWidth="5" strokeLinecap="round" />
      <path d="M11 45 C 24 45, 26 32, 39 32" fill="none" stroke={dark ? "#FFFFFF" : "#5B8DEF"} strokeWidth="5" strokeLinecap="round" />
      <path d="M40 22 H 55 L 53 44 Q 47.5 47 42 44 Z" fill={dark ? "#0F1B2D" : "#2F80ED"} />
      {!dark && <ellipse cx="47.5" cy="22" rx="7.5" ry="2.6" fill="#8CC4FF" />}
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

// ---------------------------------------------------------------- onglets, fenêtre, état d'une étape
export function Tabs<T extends string>({ tabs, value, onChange, label }: { tabs: [T, string][]; value: T; onChange: (t: T) => void; label: string }) {
  return (
    <div className="tabs" role="tablist" aria-label={label}>
      {tabs.map(([k, l]) => (
        <button key={k} role="tab" aria-selected={value === k} className={value === k ? "tab on" : "tab"} onClick={() => onChange(k)}>{l}</button>
      ))}
    </div>
  );
}

export function Modal({ title, children, footer, onClose, wide }: { title: string; children: ReactNode; footer: ReactNode; onClose: () => void; wide?: boolean }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-back" onClick={onClose}>
      <div className={wide ? "modal wide" : "modal"} role="dialog" aria-modal="true" aria-labelledby="modal-title" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h2 id="modal-title">{title}</h2>
          <button className="btn small" onClick={onClose} aria-label={t("Fermer")}><Icon name="x" /></button>
        </div>
        <div className="modal-body">{children}</div>
        <div className="modal-foot">{footer}</div>
      </div>
    </div>
  );
}

const STEP_ICON: Record<string, { icon: string; color: string; label: string }> = {
  ok: { icon: "check", color: "#1E7F4F", label: t("réussi") },
  warn: { icon: "warn", color: "#C77700", label: t("à vérifier") },
  fail: { icon: "x", color: "#B42318", label: t("échec") },
  skip: { icon: "minus", color: "#9AA6B2", label: t("non testé") },
};

export function StepIcon({ status }: { status: string }) {
  if (status === "running") return <span className="spinner" role="img" aria-label={t("en cours")} />;
  if (status === "pending") return <span className="dot-pending" role="img" aria-label={t("en attente")} />;
  const s = STEP_ICON[status] || STEP_ICON.skip;
  return <Icon name={s.icon} color={s.color} label={s.label} />;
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
          <h2 id="pp-title">{t("Choisir le répertoire source")}</h2>
          <button className="btn small" onClick={onClose} aria-label={t("Fermer")}><Icon name="x" /></button>
        </div>
        <div className="modal-body">
          <div className="mono" style={{ marginBottom: 8 }}>{res?.path || t("Racines autorisées")}</div>
          {err && <div className="error-text">{err}</div>}
          <ul className="dir-list">
            {res && res.parent !== null && (
              <li><button onClick={() => setPath(res.parent || "")}><Icon name="up" />{t("Dossier parent")}</button></li>
            )}
            {res?.dirs.map((d) => (
              <li key={d.path}><button onClick={() => setPath(d.path)}><Icon name="folder" color="#5B6774" />{d.name}</button></li>
            ))}
            {res && !res.dirs.length && <li className="muted" style={{ padding: 8 }}>{t("Aucun sous-répertoire")}</li>}
          </ul>
        </div>
        <div className="modal-foot">
          <button className="btn" onClick={onClose}>{t("Annuler")}</button>
          <button className="btn primary" disabled={!res?.path} onClick={() => { onPick(res!.path); onClose(); }}>{t("Choisir ce répertoire")}</button>
        </div>
      </div>
    </div>
  );
}

export function ConfirmButton({ label, confirm, onConfirm, className = "btn danger" }: { label: string; confirm: string; onConfirm: () => void; className?: string }) {
  return <button className={className} onClick={() => window.confirm(confirm) && onConfirm()}>{label}</button>;
}

/** « 32 (49,1 Mio) », en additionnant les états donnés (ceux qui sont absents comptent pour zéro). */
export function fmtCounts(...counts: ({ files: number; bytes: number } | undefined)[]): string {
  const files = counts.reduce((a, c) => a + (c?.files || 0), 0);
  return files ? `${files.toLocaleString(LOCALE)} (${size(counts.reduce((a, c) => a + (c?.bytes || 0), 0))})` : "0";
}
