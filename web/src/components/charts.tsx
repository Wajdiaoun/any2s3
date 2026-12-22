// Graphiques de l'interface, dessinés en SVG à la largeur affichée (1 unité = 1 pixel).
// Une seule échelle par graphique ; survol précis ; zoom à la souris ; valeurs en tableau et en CSV, image PNG.
import React, { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { HistoryPoint, Outage, PhaseSpan, RunSummary } from "../api";
import { clock, dateTime, dur, int, niceMax, num, perSec, size, speed, STATUS } from "../format";
import { LOCALE, t } from "../i18n";

const INK = "#1B2530", MUTED = "#5B6774", GRID = "#E9EDF1", AXIS = "#9AA6B2";
export const BLUE = "#0B5CAD", BAD = "#B42318";
/** Couleurs des tâches : deux à deux distinctes, y compris pour les daltonismes (vérifié) ; au-delà, « Autres » en gris. */
export const SERIES = ["#257DE0", "#F47230", "#00B894", "#5B2FB8", "#A8326F"];
export const OTHER = "#8A96A3";

/** Largeur réelle d'un élément. Référence par fonction : l'élément peut n'apparaître qu'après coup. */
export function useWidth<E extends HTMLElement>(fallback: number): [(el: E | null) => void, number] {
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

// ---------------------------------------------------------------- axe du temps
const STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 604800, 1209600];

/** Graduations à des heures rondes (14:05, 14:10…), au plus `max`. */
export function timeTicks(t0: number, t1: number, max: number): { t: number; label: string }[] {
  const step = STEPS.find((s) => (t1 - t0) / s <= max) || Math.ceil((t1 - t0) / max / 86400) * 86400;
  const out: { t: number; label: string }[] = [];
  const off = (x: number) => new Date(x * 1000).getTimezoneOffset() * 60;
  let day = "";
  for (let k = Math.ceil((t0 - off(t0)) / step); ; k++) {
    let x = k * step + off(t0);
    x += off(x) - off(t0);   // changement d'heure dans l'intervalle
    if (x > t1) break;
    const d = new Date(x * 1000);
    const dayText = d.toLocaleDateString(LOCALE, { day: "2-digit", month: "2-digit" });
    const multi = new Date(t0 * 1000).toDateString() !== new Date(t1 * 1000).toDateString();
    let label = step >= 86400 ? dayText : clock(x, step < 60);
    if (multi && step < 86400 && dayText !== day) label = `${dayText} ${label}`;
    day = dayText;
    out.push({ t: x, label });
  }
  return out;
}

// ---------------------------------------------------------------- export
function save(name: string, href: string) {
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function saveCsv(name: string, head: string[], rows: (string | number)[][]) {
  const cell = (v: string | number) => {
    const s = typeof v === "number" ? String(v) : v;
    return /[";\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const url = URL.createObjectURL(new Blob(["\ufeff" + [head, ...rows].map((r) => r.map(cell).join(";")).join("\r\n") + "\r\n"], { type: "text/csv" }));
  save(`${name}.csv`, url);
  window.setTimeout(() => URL.revokeObjectURL(url), 5000);
}

function savePng(name: string, title: string, svg: SVGSVGElement) {
  const { width, height } = svg.getBoundingClientRect();
  const copy = svg.cloneNode(true) as SVGSVGElement;
  copy.querySelectorAll("[data-hover]").forEach((e) => e.remove());
  copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  copy.setAttribute("width", String(width));
  copy.setAttribute("height", String(height));
  copy.setAttribute("font-family", "Arial, Helvetica, sans-serif");
  const img = new Image();
  img.onload = () => {
    const c = document.createElement("canvas");
    const k = 2, top = 34;
    c.width = width * k;
    c.height = (height + top) * k;
    const g = c.getContext("2d")!;
    g.scale(k, k);
    g.fillStyle = "#fff";
    g.fillRect(0, 0, width, height + top);
    g.fillStyle = INK;
    g.font = "600 15px Arial, Helvetica, sans-serif";
    g.fillText(title, 10, 22);
    g.drawImage(img, 0, top, width, height);
    save(`${name}.png`, c.toDataURL("image/png"));
  };
  img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(copy))}`;
}

/** Boutons d'un graphique : valeurs en tableau, CSV, image. */
function ChartTools({ name, title, svg, head, rows, children }: {
  name: string; title: string; svg: React.RefObject<SVGSVGElement>; head: string[]; rows: () => (string | number)[][]; children?: ReactNode;
}) {
  const [table, setTable] = useState(false);
  const shown = table ? rows() : [];
  return (
    <>
      <div className="chart-tools">
        {children}
        <button className="link-btn" aria-expanded={table} onClick={() => setTable(!table)}>{table ? t("Masquer les valeurs") : t("Valeurs")}</button>
        <button className="link-btn" onClick={() => saveCsv(name, head, rows())}>CSV</button>
        <button className="link-btn" onClick={() => svg.current && savePng(name, title, svg.current)}>{t("Image PNG")}</button>
      </div>
      {table && (
        <div className="table-wrap chart-table" tabIndex={0}>
          <table className="t compact"><thead><tr>{head.map((h) => <th scope="col" key={h}>{h}</th>)}</tr></thead>
            <tbody>{shown.slice(-600).map((r, i) => <tr key={i}>{r.map((c, k) => <td key={k}>{typeof c === "number" ? num(c) : c}</td>)}</tr>)}</tbody></table>
        </div>
      )}
    </>
  );
}

// ---------------------------------------------------------------- débit d'un lancement
const PHASE_SHORT: Record<string, string> = { upgrade: t("conversion"), connect: t("connexion"), scan: t("scan"), prepare: t("préparation"), copy: t("copie"), finishing: t("fin") };

/** Statistiques d'une courbe, pondérées par la durée de chaque point (les points n'ont pas tous la même). */
export function rateStats(points: HistoryPoint[]): { avg: number; median: number; low: number; max: number; bytes: number; seconds: number } {
  const active = points.filter((p) => p.bps > 0);
  const total = active.reduce((s, p) => s + (p.dt || 1), 0);
  const sorted = [...active].sort((a, b) => a.bps - b.bps);
  const at = (q: number) => {
    let acc = 0;
    for (const p of sorted) { acc += p.dt || 1; if (acc >= q * total) return p.bps; }
    return sorted.length ? sorted[sorted.length - 1].bps : 0;
  };
  const bytes = active.reduce((s, p) => s + p.bps * (p.dt || 1), 0);
  return { avg: total ? bytes / total : 0, median: at(0.5), low: at(0.05), max: sorted.length ? sorted[sorted.length - 1].bps : 0, bytes, seconds: total };
}

/** Débit dans le temps (bleu : libre, orange : bridé), plafond, étapes et coupures ; dessous, fichiers par seconde
 *  sur le même axe du temps. Glisser sur le graphique agrandit une période. */
export function ThroughputChart({ points: all, phases, outages, height = 250, empty, name = "debit", title }: {
  points: HistoryPoint[]; phases?: PhaseSpan[]; outages?: Outage[]; height?: number; empty?: string; name?: string; title?: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [zoom, setZoom] = useState<[number, number] | null>(null);
  const [drag, setDrag] = useState<[number, number] | null>(null);
  const [box, boxWidth] = useWidth<HTMLDivElement>(760);
  const svg = useRef<SVGSVGElement>(null);
  const points = useMemo(() => {
    if (!zoom) return all;
    const z = all.filter((p) => p.t + (p.dt || 1) > zoom[0] && p.t < zoom[1]);
    return z.length ? z : all;
  }, [all, zoom]);
  if (!all.length) {
    return <div className="empty">{empty || t("Le graphique se remplit dès le début de la copie (un point par seconde).")}</div>;
  }
  const W = Math.max(300, boxWidth), L = 72, R = 12, T = 22, B = 22, FH = 62, GAP = 26;
  const H = height + GAP + FH;
  const PB = height - 4;                       // bas du graphique du débit
  const F0 = height + GAP, F1 = H - B;         // bande des fichiers par seconde
  const t0 = points[0].t;
  const last = points[points.length - 1];
  const t1 = Math.max(t0 + 2, last.t + (last.dt || 1));
  const maxBps = Math.max(...points.map((p) => p.bps), 1);
  const limits = points.map((p) => p.limit).filter((x): x is number => typeof x === "number" && x > 0);
  const maxLim = limits.length ? Math.max(...limits) : 0;
  const yMax = niceMax(Math.max(maxBps, maxLim && maxLim < maxBps * 3 ? maxLim : 0) * 1.05);
  const fMax = Math.max(1, niceCount(Math.max(...points.map((p) => p.fps || 0))));
  const x = (v: number) => L + ((v - t0) / (t1 - t0)) * (W - L - R);
  const y = (v: number) => T + (1 - Math.min(v, yMax) / yMax) * (PB - T);
  const yf = (v: number) => F0 + (1 - Math.min(v, fMax) / fMax) * (F1 - F0);
  const wide = Math.max(...points.map((p) => p.dt || 1));

  // aires par segments de même état (libre / bridé)
  const areas: { d: string; throttled: boolean }[] = [];
  let cur: { pts: [number, number][]; throttled: boolean } | null = null;
  const flush = () => {
    if (!cur || !cur.pts.length) return;
    const first = cur.pts[0], end = cur.pts[cur.pts.length - 1];
    areas.push({ d: `M${first[0]},${y(0)} ` + cur.pts.map(([a, b]) => `L${a},${b}`).join(" ") + ` L${end[0]},${y(0)} Z`, throttled: cur.throttled });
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
    limitPath += `${prev && typeof prev.limit === "number" && prev.limit > 0 ? "L" : "M"}${x(p.t)},${y(p.limit)} L${x(p.t + (p.dt || 1))},${y(p.limit)} `;
  });
  const filesPath = `M${x(t0)},${F1} ` + points.map((p) => `L${x(p.t)},${yf(p.fps || 0)} L${x(p.t + (p.dt || 1))},${yf(p.fps || 0)}`).join(" ") + ` L${x(t1)},${F1} Z`;
  const ticks = timeTicks(t0, t1, Math.max(2, Math.floor((W - L - R) / 95)));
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
  const s = rateStats(points);
  const hp = hover !== null ? points[Math.min(hover, points.length - 1)] : null;
  const timeAt = (e: React.PointerEvent<SVGRectElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    return t0 + (Math.min(1, Math.max(0, (e.clientX - r.left) / r.width))) * (t1 - t0);
  };
  const onMove = (e: React.PointerEvent<SVGRectElement>) => {
    const v = timeAt(e);
    let best = 0;
    points.forEach((p, i) => { if (Math.abs(p.t + (p.dt || 1) / 2 - v) < Math.abs(points[best].t + (points[best].dt || 1) / 2 - v)) best = i; });
    setHover(best);
    if (drag) setDrag([drag[0], v]);
  };
  const endDrag = () => {
    if (drag && Math.abs(x(drag[1]) - x(drag[0])) > 8) { setZoom([Math.min(...drag), Math.max(...drag)]); setHover(null); }
    setDrag(null);
  };
  const label = title || t("Débit");
  return (
    <div className="chart" ref={box}>
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img"
        aria-label={t("Débit de {fmt} à {fmt2} : maximum {speed}, {length} mesures", { fmt: clock(t0), fmt2: clock(t1), speed: speed(maxBps), length: points.length })}>
        {[0, 0.25, 0.5, 0.75, 1].map((f) => (
          <g key={f}>
            <line x1={L} x2={W - R} y1={y(yMax * f)} y2={y(yMax * f)} stroke={f ? GRID : AXIS} />
            <text x={L - 8} y={y(yMax * f) + 4} fontSize="11" fill={MUTED} textAnchor="end">{f ? speed(yMax * f) : "0"}</text>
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
              <rect x={a} y={T} width={Math.max(2, b - a)} height={PB - T} fill="url(#hatch)" />
              {b - a > 90 && <text x={a + 4} y={T + 13} fontSize="11" fill="#6B4300">{o.kind === "s3" ? t("coupure S3") : t("coupure source")}</text>}
            </g>
          );
        })}
        {areas.map((a, i) => <path key={i} d={a.d} fill={a.throttled ? "#F5C26B" : "#9EC5EE"} stroke={a.throttled ? "#C77700" : BLUE} strokeWidth="1.5" strokeLinejoin="round" />)}
        {limitPath && <path d={limitPath} fill="none" stroke="#C77700" strokeWidth="1.5" strokeDasharray="5 4" />}
        {markers.map((m) => (
          <g key={`${m.label}-${m.x}`}>
            <line x1={m.x} x2={m.x} y1={T - 8} y2={PB} stroke={AXIS} strokeDasharray="2 3" />
            {m.show && <text x={m.x + 3} y={T - 9} fontSize="11" fill={MUTED}>{m.label}</text>}
          </g>
        ))}
        <text x={L} y={F0 - 8} fontSize="11" fill={MUTED}>{t("Fichiers par seconde")}</text>
        <line x1={L} x2={W - R} y1={F0} y2={F0} stroke={GRID} />
        <text x={L - 8} y={F0 + 4} fontSize="11" fill={MUTED} textAnchor="end">{num(fMax)}</text>
        <path d={filesPath} fill="#CFD8E2" stroke="#5B6774" strokeWidth="1" strokeLinejoin="round" />
        <line x1={L} x2={W - R} y1={F1} y2={F1} stroke={AXIS} />
        {ticks.map((k) => (
          <g key={k.t}>
            <line x1={x(k.t)} x2={x(k.t)} y1={F1} y2={F1 + 4} stroke={AXIS} />
            <text x={Math.min(W - R - 14, Math.max(L + 10, x(k.t)))} y={H - 5} fontSize="11" fill={MUTED} textAnchor="middle">{k.label}</text>
          </g>
        ))}
        {drag && <rect data-hover x={Math.min(x(drag[0]), x(drag[1]))} y={T} width={Math.abs(x(drag[1]) - x(drag[0]))} height={F1 - T} fill={BLUE} fillOpacity="0.12" stroke={BLUE} />}
        {hp && !drag && (
          <g data-hover>
            <line x1={x(hp.t + (hp.dt || 1) / 2)} x2={x(hp.t + (hp.dt || 1) / 2)} y1={T} y2={F1} stroke={INK} />
            <circle cx={x(hp.t + (hp.dt || 1) / 2)} cy={y(hp.bps)} r="4" fill={hp.throttled ? "#C77700" : BLUE} stroke="#fff" strokeWidth="2" />
          </g>
        )}
        <rect className="plot" x={L} y={T} width={W - L - R} height={F1 - T} fill="transparent" style={{ cursor: "crosshair", touchAction: "pan-y" }}
          onPointerDown={(e) => { if (e.pointerType === "mouse" && e.button === 0) { e.currentTarget.setPointerCapture(e.pointerId); const v = timeAt(e); setDrag([v, v]); } }}
          onPointerMove={onMove} onPointerUp={endDrag} onPointerCancel={() => setDrag(null)} onPointerLeave={() => !drag && setHover(null)} />
      </svg>
      {hp && !drag && (
        <div className="chart-tip" style={tipStyle(x(hp.t), W)}>
          <strong>{speed(hp.bps)}</strong>
          <div>{typeof hp.fps === "number" ? perSec(hp.fps) : ""}</div>
          <div className="muted">{clock(hp.t)}{(hp.dt || 1) > 1.5 ? t(" (moyenne sur {dur})", { dur: dur(hp.dt) }) : ""}</div>
          <div className="muted">{hp.limit === 0 ? t("pause (planning)") : typeof hp.limit === "number" ? t("plafond {speed}", { speed: speed(hp.limit) }) : t("sans plafond")}</div>
        </div>
      )}
      <dl className="chart-stats">
        <div><dt>{t("Moyenne")}</dt><dd>{speed(s.avg)}</dd></div>
        <div><dt>{t("Médiane")}</dt><dd>{speed(s.median)}</dd></div>
        <div title={t("Débit dépassé pendant 95 % du temps de copie")}><dt>{t("Plancher (95 % du temps)")}</dt><dd>{speed(s.low)}</dd></div>
        <div><dt>{t("Maximum")}</dt><dd>{speed(s.max)}</dd></div>
        <div><dt>{zoom ? t("Volume (période agrandie)") : t("Volume")}</dt><dd>{size(s.bytes)}</dd></div>
        <div><dt>{t("Précision")}</dt><dd>{t("1 point = {d}", { d: dur(wide < 1 ? wide : Math.round(wide)) })}</dd></div>
      </dl>
      <ChartTools name={name} title={label} svg={svg}
        head={[t("Heure"), t("Durée (s)"), t("Débit (o/s)"), t("Fichiers par seconde"), t("Plafond (o/s)"), t("Bridé")]}
        rows={() => points.map((p) => [dateTime(p.t), p.dt || 1, Math.round(p.bps), Math.round((p.fps || 0) * 100) / 100, p.limit ?? "", p.throttled ? 1 : 0])}>
        {zoom ? <button className="btn small" onClick={() => setZoom(null)}>{t("Voir toute la durée")}</button>
          : <span className="muted">{t("Glisser sur le graphique pour agrandir une période")}</span>}
      </ChartTools>
    </div>
  );
}

function niceCount(v: number): number {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}

const tipStyle = (px: number, W: number): React.CSSProperties =>
  px > W * 0.6 ? { right: W - px + 14, left: "auto", transform: "none" } : { left: px + 14, transform: "none" };

/** Petite courbe pour le tableau de bord (les 2 dernières minutes), avec son maximum. */
export function Sparkline({ points, width = 150, height = 34 }: { points: HistoryPoint[]; width?: number; height?: number }) {
  const pts = points.slice(-120);
  if (pts.length < 2) return <svg width={width} height={height} aria-hidden="true" />;
  const max = Math.max(...pts.map((p) => p.bps), 1);
  const t0 = pts[0].t, t1 = pts[pts.length - 1].t || t0 + 1;
  const px = (p: HistoryPoint) => ((p.t - t0) / Math.max(1, t1 - t0)) * (width - 6) + 1;
  const py = (p: HistoryPoint) => height - 2 - (p.bps / max) * (height - 6);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${px(p)},${py(p)}`).join(" ");
  const end = pts[pts.length - 1];
  return (
    <svg width={width} height={height} role="img" aria-label={t("Débit des 2 dernières minutes, maximum {speed}", { speed: speed(max) })}>
      <title>{t("Débit des 2 dernières minutes, maximum {speed}", { speed: speed(max) })}</title>
      <path d={`${d} L${px(end)},${height} L1,${height} Z`} fill="#E6F0FB" />
      <path d={d} fill="none" stroke={BLUE} strokeWidth="1.5" strokeLinejoin="round" />
      <circle cx={px(end)} cy={py(end)} r="2.5" fill={BLUE} />
    </svg>
  );
}

// ---------------------------------------------------------------- barres empilées par tâche
export interface BarSeries { name: string; color: string; values: number[] }

export function StackedBars({ edges, series, format, height = 250, name, title, unit, daily }: {
  edges: number[]; series: BarSeries[]; format: (v: number) => string; height?: number; name: string; title: string; unit: string; daily?: boolean;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [box, boxWidth] = useWidth<HTMLDivElement>(900);
  const svg = useRef<SVGSVGElement>(null);
  const n = edges.length - 1;
  const W = Math.max(300, boxWidth), L = 72, R = 10, T = 10, B = 24, H = height;
  const totals = Array.from({ length: n }, (_, i) => series.reduce((s, x) => s + x.values[i], 0));
  const yMax = format === int ? Math.max(4, niceCount(Math.max(...totals))) : niceMax(Math.max(...totals));
  const y = (v: number) => T + (1 - v / yMax) * (H - T - B);
  const slot = (W - L - R) / n, bw = Math.max(1, Math.min(28, slot - 2));
  const cx = (i: number) => L + (i + 0.5) * slot;
  const label = (i: number) => {
    const a = new Date(edges[i] * 1000);
    if (daily) return a.toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long" });
    return `${a.toLocaleDateString(LOCALE, { weekday: "short", day: "2-digit", month: "2-digit" })} ${clock(edges[i], false)} – ${clock(edges[i + 1], false)}`;
  };
  const ticks = timeTicks(edges[0], edges[n], Math.max(2, Math.floor((W - L - R) / 95)));
  const time = (v: number) => L + ((v - edges[0]) / (edges[n] - edges[0])) * (W - L - R);
  return (
    <div className="chart" ref={box}>
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img" aria-label={title} onPointerLeave={() => setHover(null)}>
        {[0, 0.25, 0.5, 0.75, 1].map((f) => (
          <g key={f}>
            <line x1={L} x2={W - R} y1={y(yMax * f)} y2={y(yMax * f)} stroke={f ? GRID : AXIS} />
            <text x={L - 8} y={y(yMax * f) + 4} fontSize="11" fill={MUTED} textAnchor="end">{f ? format(yMax * f) : "0"}</text>
          </g>
        ))}
        {hover !== null && <rect data-hover x={cx(hover) - slot / 2} y={T} width={slot} height={H - T - B} fill="#0B5CAD" fillOpacity="0.07" />}
        {totals.map((total, i) => {
          if (!total) return null;
          let base = 0;
          const shown = series.filter((s) => s.values[i] > 0);
          return shown.map((s, k) => {
            const y1 = y(base), y0 = y((base += s.values[i]));
            const gap = k < shown.length - 1 && y1 - y0 > 3 ? 1.5 : 0;
            const h = Math.max(k === shown.length - 1 && total > 0 ? 1.5 : 0, y1 - y0 - gap);
            const r = k === shown.length - 1 ? Math.min(3, h, bw / 2) : 0;
            const x0 = cx(i) - bw / 2, top = y1 - h;
            return <path key={s.name} fill={s.color} d={`M${x0},${y1} V${top + r} Q${x0},${top} ${x0 + r},${top} H${x0 + bw - r} Q${x0 + bw},${top} ${x0 + bw},${top + r} V${y1} Z`} />;
          });
        })}
        {ticks.map((k) => <text key={k.t} x={Math.min(W - R - 14, Math.max(L + 12, daily ? time(k.t) + slot / 2 : time(k.t)))} y={H - 7} fontSize="11" fill={MUTED} textAnchor="middle">{k.label}</text>)}
        {Array.from({ length: n }, (_, i) => <rect key={i} className="hit" x={cx(i) - slot / 2} y={T} width={slot} height={H - T - B} fill="transparent" onPointerEnter={() => setHover(i)} />)}
      </svg>
      {hover !== null && (
        <div className="chart-tip" style={tipStyle(cx(hover), W)}>
          <div className="muted">{label(hover)}</div>
          <strong>{totals[hover] ? format(totals[hover]) : t("aucune activité")}</strong>
          {series.length > 1 && series.filter((s) => s.values[hover]).sort((a, b) => b.values[hover] - a.values[hover]).map((s) => (
            <div key={s.name} className="tip-row"><i style={{ background: s.color }} /><b>{format(s.values[hover])}</b> {s.name}</div>
          ))}
        </div>
      )}
      {series.length > 0 && <div className="legend chart-legend">{series.map((s) => <span key={s.name}><i style={{ background: s.color, borderColor: s.color }} />{s.name}</span>)}</div>}
      <ChartTools name={name} title={title} svg={svg} head={[t("Début"), t("Fin"), ...series.map((s) => `${s.name} (${unit})`), `${t("Total")} (${unit})`]}
        rows={() => totals.map((v, i) => [dateTime(edges[i]), dateTime(edges[i + 1]), ...series.map((s) => s.values[i]), v])} />
    </div>
  );
}

// ---------------------------------------------------------------- petite courbe de ressource
export function MetricLine({ label, value, sub, points, max, format, second }: {
  label: string; value: string; sub?: string; points: { t: number; v: number; w?: number }[]; max?: number; format: (v: number) => string; second?: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [box, W] = useWidth<HTMLDivElement>(280);
  const H = 64;
  const top = max || Math.max(...points.map((p) => Math.max(p.v, p.w || 0)), 1) * 1.1;
  const t0 = points[0]?.t || 0, t1 = points[points.length - 1]?.t || 1;
  const x = (v: number) => 1 + ((v - t0) / Math.max(1, t1 - t0)) * (W - 6);
  const y = (v: number) => 4 + (1 - Math.min(v, top) / top) * (H - 6);
  const path = (k: "v" | "w") => points.map((p, i) => `${i ? "L" : "M"}${x(p.t)},${y(p[k] || 0)}`).join(" ");
  const hp = hover !== null ? points[Math.min(hover, points.length - 1)] : null;
  return (
    <div className="metric">
      <div className="kpi-label">{label}</div>
      <div className="metric-v">{value} <small>{sub}</small></div>
      <div className="chart" ref={box}>
        {points.length > 1 ? (
          <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img" aria-label={`${label} : ${value}`}
            onPointerLeave={() => setHover(null)}
            onPointerMove={(e) => { const r = e.currentTarget.getBoundingClientRect(); const v = t0 + ((e.clientX - r.left) / r.width) * (t1 - t0); let b = 0; points.forEach((p, i) => { if (Math.abs(p.t - v) < Math.abs(points[b].t - v)) b = i; }); setHover(b); }}>
            <line x1="0" x2={W} y1={H - 2} y2={H - 2} stroke={AXIS} />
            <path d={`${path("v")} L${x(t1)},${H - 2} L${x(t0)},${H - 2} Z`} fill="#E6F0FB" />
            <path d={path("v")} fill="none" stroke={BLUE} strokeWidth="1.5" strokeLinejoin="round" />
            {second && <path d={path("w")} fill="none" stroke="#C77700" strokeWidth="1.5" strokeDasharray="4 3" />}
            {hp && <line data-hover x1={x(hp.t)} x2={x(hp.t)} y1="2" y2={H - 2} stroke={INK} />}
          </svg>
        ) : <div className="muted" style={{ height: H, fontSize: 12 }}>{t("Mesure en cours…")}</div>}
        {hp && <div className="chart-tip" style={tipStyle(x(hp.t), W)}><strong>{format(hp.v)}</strong>{second && <div>{second} : {format(hp.w || 0)}</div>}<div className="muted">{clock(hp.t)}</div></div>}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- comparaison des lancements
/** Trois petits graphiques sur les mêmes lancements (volume, durée de copie, débit moyen) : une échelle chacun. */
export function RunsCompare({ runs, selected, onSelect }: { runs: RunSummary[]; selected: string | null; onSelect: (id: string) => void }) {
  const list = [...runs].slice(0, 40).reverse();
  const [hover, setHover] = useState<number | null>(null);
  const panels: { label: string; v: (r: RunSummary) => number; f: (v: number) => string; color?: string }[] = [
    { label: t("Volume envoyé"), v: (r) => r.bytes_sent || 0, f: size },
    { label: t("Débit moyen"), v: (r) => r.avg_bps || 0, f: speed },
    { label: t("Durée"), v: (r) => r.seconds || 0, f: dur },
    { label: t("Fichiers en échec"), v: (r) => r.files_failed || 0, f: int, color: BAD },
  ];
  return (
    <div className="grid-2 runs-compare">
      {panels.map((p) => <RunPanel key={p.label} {...p} list={list} selected={selected} hover={hover} setHover={setHover} onSelect={onSelect} />)}
    </div>
  );
}

function RunPanel({ label, v, f, color = BLUE, list, selected, hover, setHover, onSelect }: {
  label: string; v: (r: RunSummary) => number; f: (v: number) => string; color?: string; list: RunSummary[]; selected: string | null;
  hover: number | null; setHover: (i: number | null) => void; onSelect: (id: string) => void;
}) {
  const [box, W] = useWidth<HTMLDivElement>(420);
  const H = 120, L = 2, T = 18, B = 4;
  const max = Math.max(...list.map(v), 0);
  const slot = (W - L) / Math.max(8, list.length), bw = Math.min(26, slot - 3);
  const hp = hover !== null ? list[hover] : null;
  return (
    <div>
      <div className="kpi-label">{label} <span style={{ fontWeight: 400 }}>· {t("maximum {v}", { v: f(max) })}</span></div>
      <div className="chart" ref={box}>
        <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img" aria-label={t("{label} des {n} derniers lancements, maximum {v}", { label, n: list.length, v: f(max) })} onPointerLeave={() => setHover(null)}>
          <line x1={L} x2={W} y1={H - B} y2={H - B} stroke={AXIS} />
          {list.map((r, i) => {
            const h = max ? Math.max(v(r) ? 2 : 0, (v(r) / max) * (H - T - B)) : 0, x0 = L + i * slot + (slot - bw) / 2, k = Math.min(3, h);
            const on = selected === r.run_id || hover === i;
            return (
              <g key={r.run_id} onPointerEnter={() => setHover(i)} onClick={() => onSelect(r.run_id || "")} style={{ cursor: "pointer" }}>
                <rect x={L + i * slot} y={0} width={slot} height={H} fill={on ? "#0B5CAD" : "transparent"} fillOpacity={on ? 0.07 : 0} />
                {h > 0 && <path d={`M${x0},${H - B} V${H - B - h + k} Q${x0},${H - B - h} ${x0 + k},${H - B - h} H${x0 + bw - k} Q${x0 + bw},${H - B - h} ${x0 + bw},${H - B - h + k} V${H - B} Z`} fill={color} />}
              </g>
            );
          })}
        </svg>
        {hp && <div className="chart-tip" style={tipStyle(L + (hover! + 0.5) * slot, W)}><strong>{f(v(hp))}</strong><div>{STATUS[hp.status]?.label || hp.status}</div><div className="muted">{hp.started_at ? dateTime(Date.parse(hp.started_at) / 1000) : hp.run_id}</div></div>}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- part d'un total
/** Barre découpée copié / en échec / restant, les valeurs étant écrites à côté. */
export function PartBar({ copied, failed, total, scale = 1 }: { copied: number; failed: number; total: number; scale?: number }) {
  if (!total) return <div className="partbar" />;
  const w = (v: number) => `${(100 * v) / total}%`;
  return (
    <div className="partbar"><div style={{ width: `${Math.max(0.6, 100 * scale)}%` }}>
      {copied > 0 && <i style={{ width: w(copied), background: BLUE }} />}
      {failed > 0 && <i style={{ width: w(failed), background: BAD, minWidth: 3 }} />}
      {total - copied - failed > 0 && <i style={{ flex: 1, minWidth: 3, background: "#C5CFDA" }} />}
    </div></div>
  );
}
