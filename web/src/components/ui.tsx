import React, { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api, HistoryPoint, Outage, PhaseSpan } from "../api";
import { STATUS, clock, dur, niceMax, perSec, size, speed } from "../format";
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

// ---------------------------------------------------------------- graphique du débit
const PHASE_SHORT: Record<string, string> = { connect: t("connexion"), scan: t("scan"), prepare: t("préparation"), copy: t("copie"), finishing: t("fin") };

/** Largeur réelle d'un élément (le graphique se dessine à la taille affichée : texte lisible sur téléphone).
 * Référence par fonction : l'élément peut n'apparaître qu'après coup (courbe vide au départ). */
function useWidth<E extends HTMLElement>(fallback: number): [(el: E | null) => void, number] {
  const [el, setEl] = useState<E | null>(null);
  const [w, setW] = useState(fallback);
  useEffect(() => {
    if (!el) return;
    setW(Math.round(el.getBoundingClientRect().width) || fallback);
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width) || fallback));
    ro.observe(el);
    return () => ro.disconnect();
  }, [el, fallback]);
  return [setEl, w];
}

/** Débit dans le temps : aire (bleu = libre, orange = bridé), plafond en pointillés, étapes, survol. */
export function ThroughputChart({ points, phases, outages, height = 190, empty }: {
  points: HistoryPoint[]; phases?: PhaseSpan[]; outages?: Outage[]; height?: number; empty?: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [box, boxWidth] = useWidth<HTMLDivElement>(760);
  // dessiné à la largeur affichée : 1 unité = 1 pixel, le texte garde 11 px même sur un téléphone
  const W = Math.max(300, boxWidth), H = height, L = 68, R = 10, T = 18, B = 24;
  const narrow = W < 520;
  if (!points.length) {
    return <div className="empty">{empty || t("Le graphique se remplit dès le début de la copie (un point par seconde).")}</div>;
  }
  const t0 = points[0].t;
  const last = points[points.length - 1];
  let t1 = last.t + (last.dt || 1);
  if (t1 - t0 < 2) t1 = t0 + 2;
  const maxBps = Math.max(...points.map((p) => p.bps), 1);
  const limits = points.map((p) => p.limit).filter((x): x is number => typeof x === "number" && x > 0);
  const maxLim = limits.length ? Math.max(...limits) : 0;
  const yMax = niceMax(Math.max(maxBps, maxLim && maxLim < maxBps * 3 ? maxLim : 0) * 1.1);
  const x = (t: number) => L + ((t - t0) / (t1 - t0)) * (W - L - R);
  const y = (v: number) => T + (1 - Math.min(v, yMax) / yMax) * (H - T - B);
  const span = t1 - t0;
  const fmt = (t: number) => clock(t, span < 1800);

  // aires par segments de même état (libre / bridé)
  const areas: { d: string; throttled: boolean }[] = [];
  let cur: { pts: [number, number][]; throttled: boolean } | null = null;
  const flush = () => {
    if (!cur || !cur.pts.length) return;
    const first = cur.pts[0], end = cur.pts[cur.pts.length - 1];
    const d = `M${first[0]},${y(0)} ` + cur.pts.map(([a, b]) => `L${a},${b}`).join(" ") + ` L${end[0]},${y(0)} Z`;
    areas.push({ d, throttled: cur.throttled });
  };
  points.forEach((p) => {
    const a = x(p.t), b = x(p.t + (p.dt || 1)), v = y(p.bps);
    if (!cur || cur.throttled !== p.throttled) {
      const carry = cur?.pts.length ? cur.pts[cur.pts.length - 1] : null;
      flush();
      cur = { pts: carry ? [[carry[0], carry[1]]] : [], throttled: p.throttled };
    }
    cur.pts.push([a, v], [b, v]);
  });
  flush();
  let limitPath = "";
  points.forEach((p, i) => {
    if (typeof p.limit !== "number" || p.limit <= 0) return;
    const prev = points[i - 1];
    const cmd = prev && typeof prev.limit === "number" && prev.limit > 0 ? "L" : "M";
    limitPath += `${cmd}${x(p.t)},${y(p.limit)} L${x(p.t + (p.dt || 1))},${y(p.limit)} `;
  });
  const ticks = (span < 8 ? [0, 1] : narrow ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1]).map((f) => t0 + f * (t1 - t0));
  // repères d'étapes : un trait par étape, une étiquette seulement s'il y a la place
  const markers: { x: number; label: string; show: boolean }[] = [];
  let lastLabel = -1e9;
  for (const ph of phases || []) {
    if (!PHASE_SHORT[ph.phase] || ph.start > t1 || (ph.end !== null && ph.end < t0)) continue;
    const mx = x(Math.max(ph.start, t0));
    const show = mx - lastLabel > 80;
    if (show) lastLabel = mx;
    else if (markers.length && Math.abs(markers[markers.length - 1].x - mx) < 3) markers.pop();
    markers.push({ x: mx, label: PHASE_SHORT[ph.phase], show });
  }
  const hp = hover !== null ? points[hover] : null;

  const onMove = (e: React.MouseEvent<SVGRectElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const t = t0 + ((e.clientX - box.left) / box.width) * (t1 - t0);
    let best = 0;
    points.forEach((p, i) => { if (Math.abs(p.t - t) < Math.abs(points[best].t - t)) best = i; });
    setHover(best);
  };

  return (
    <div className="chart" ref={box}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img"
        aria-label={t("Débit de {fmt} à {fmt2} : maximum {speed}, {length} mesures", { fmt: fmt(t0), fmt2: fmt(t1), speed: speed(maxBps), length: points.length })}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}>
            <line x1={L} x2={W - R} y1={y(yMax * f)} y2={y(yMax * f)} stroke={f ? "#E3E8EE" : "#9AA6B2"} />
            <text x={L - 6} y={y(yMax * f) + 4} fontSize="11" fill="#5B6774" textAnchor="end">{f ? speed(yMax * f) : "0"}</text>
          </g>
        ))}
        {markers.map((m) => (
          <g key={`${m.label}-${m.x}`}>
            <line x1={m.x} x2={m.x} y1={T - 6} y2={H - B} stroke="#9AA6B2" strokeDasharray="2 3" />
            {m.show && <text x={m.x + 3} y={T - 7} fontSize="11" fill="#5B6774">{m.label}</text>}
          </g>
        ))}
        <defs>
          <pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="6" height="6" fill="#F4F1EA" /><line x1="0" y1="0" x2="0" y2="6" stroke="#D9CBA8" strokeWidth="2" />
          </pattern>
        </defs>
        {(outages || []).filter((o) => o.since <= t1 && (o.end ?? Date.now() / 1000) >= t0).map((o) => {
          const a = x(Math.max(o.since, t0)), b = x(Math.min(o.end ?? Date.now() / 1000, t1));
          return (
            <g key={o.since}>
              <rect x={a} y={T} width={Math.max(2, b - a)} height={H - T - B} fill="url(#hatch)" />
              {b - a > 90 && <text x={a + 4} y={T + 13} fontSize="11" fill="#6B4300">{o.kind === "s3" ? t("coupure S3") : t("coupure source")}</text>}
            </g>
          );
        })}
        {areas.map((a, i) => <path key={i} d={a.d} fill={a.throttled ? "#F5C26B" : "#9EC5EE"} stroke={a.throttled ? "#C77700" : "#0B5CAD"} strokeWidth="1.5" strokeLinejoin="round" />)}
        {limitPath && <path d={limitPath} fill="none" stroke="#C77700" strokeWidth="1.5" strokeDasharray="5 4" />}
        {ticks.map((t, i) => (
          <text key={i} x={x(t)} y={H - 6} fontSize="11" fill="#5B6774" textAnchor={i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle"}>{fmt(t)}</text>
        ))}
        {hp && <line x1={x(hp.t + (hp.dt || 1) / 2)} x2={x(hp.t + (hp.dt || 1) / 2)} y1={T} y2={H - B} stroke="#1B2530" strokeWidth="1" />}
        <rect x={L} y={T} width={W - L - R} height={H - T - B} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
      </svg>
      {hp && (
        <div className="chart-tip" style={{ left: `${Math.min(80, Math.max(8, ((x(hp.t) - 0) / W) * 100))}%` }}>
          <strong>{clock(hp.t)}{(hp.dt || 1) > 1.5 ? t(" (moyenne sur {dur})", { dur: dur(hp.dt) }) : ""}</strong>
          <div>{speed(hp.bps)}{typeof hp.fps === "number" ? ` · ${perSec(hp.fps)}` : ""}</div>
          <div className="muted">{hp.limit === 0 ? t("pause (planning)") : typeof hp.limit === "number" ? t("plafond {speed}", { speed: speed(hp.limit) }) : t("sans plafond")}</div>
        </div>
      )}
    </div>
  );
}

/** Petite courbe pour le tableau de bord (les 2 dernières minutes). */
export function Sparkline({ points, width = 120, height = 30 }: { points: HistoryPoint[]; width?: number; height?: number }) {
  const pts = points.slice(-120);
  if (pts.length < 2) return <svg width={width} height={height} aria-hidden="true" />;
  const max = Math.max(...pts.map((p) => p.bps), 1);
  const t0 = pts[0].t, t1 = pts[pts.length - 1].t || t0 + 1;
  const d = pts.map((p, i) => `${i ? "L" : "M"}${((p.t - t0) / Math.max(1, t1 - t0)) * width},${height - 2 - (p.bps / max) * (height - 4)}`).join(" ");
  return (
    <svg width={width} height={height} aria-hidden="true">
      <path d={`${d} L${width},${height} L0,${height} Z`} fill="#E6F0FB" />
      <path d={d} fill="none" stroke="#0B5CAD" strokeWidth="1.5" />
    </svg>
  );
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

export function fmtCounts(c: { files: number; bytes: number } | undefined): string {
  return c ? `${c.files.toLocaleString(LOCALE)} (${size(c.bytes)})` : "0";
}
