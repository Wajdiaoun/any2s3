import { MouseEvent, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError, JobState, ProfileData, Window } from "../api";
import { usePoll, useToast } from "../components/ui";
import { size, when } from "../format";

export const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
export const DAY_LABELS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];
const HOUR_PX = 20;

export function expandDays(spec: string[]): number[] {
  const out = new Set<number>();
  for (const item of spec) {
    for (const tok of item.toLowerCase().split(",").map((t) => t.trim()).filter(Boolean)) {
      if (tok === "all" || tok === "*") DAYS.forEach((_, i) => out.add(i));
      else if (tok.includes("-")) {
        const [a, b] = tok.split("-").map((x) => DAYS.indexOf(x.slice(0, 3)));
        if (a < 0 || b < 0) continue;
        for (let i = a; ; i = (i + 1) % 7) { out.add(i); if (i === b) break; }
      } else if (DAYS.indexOf(tok.slice(0, 3)) >= 0) out.add(DAYS.indexOf(tok.slice(0, 3)));
    }
  }
  return [...out].sort();
}
const minutes = (hhmm: string) => { const [h, m] = hhmm.split(":").map(Number); return h * 60 + (m || 0); };
const hhmm = (min: number) => `${String(Math.floor(min / 60)).padStart(2, "0")}:${String(min % 60).padStart(2, "0")}`;
export const kind = (rate: string) => (/^(pause|0)$/i.test(rate.trim()) ? "pause" : /^(unlimited|illimit|off|$)/i.test(rate.trim()) ? "free" : "lim");
export const rateLabel = (rate: string) => ({ pause: "Pause", free: "Illimité", lim: rate }[kind(rate)]);

export interface Seg { win: number; day: number; start: number; end: number }

export function segments(windows: Window[]): Seg[] {
  const out: Seg[] = [];
  windows.forEach((w, i) => {
    const s = minutes(w.from), e = minutes(w.to);
    for (const d of expandDays(w.days)) {
      if (s < e) out.push({ win: i, day: d, start: s, end: e });
      else if (s === e) out.push({ win: i, day: d, start: 0, end: 1440 });
      else {
        out.push({ win: i, day: d, start: s, end: 1440 });
        if (e > 0) out.push({ win: i, day: (d + 1) % 7, start: 0, end: e });
      }
    }
  });
  return out;
}

export default function Planning() {
  const { name = "" } = useParams();
  const toast = useToast();
  const [profile, setProfile] = useState<ProfileData | null>(null);
  const [windows, setWindows] = useState<Window[]>([]);
  const [sel, setSel] = useState<number | null>(null);
  const [drag, setDrag] = useState<{ day: number; a: number; b: number } | null>(null);
  const [dirty, setDirty] = useState(false);
  const [eta, setEta] = useState<string | null>(null);
  const [manual, setManual] = useState({ volume: "1TiB", capacity: "200MiB" });
  const { data: job } = usePoll<JobState>(`/api/jobs/${encodeURIComponent(name)}`, 5000);

  useEffect(() => {
    api.get<ProfileData>(`/api/profiles/${encodeURIComponent(name)}`)
      .then((p) => { setProfile(p); setWindows(p.schedule?.windows || []); })
      .catch((e) => toast(e.message, true));
  }, [name, toast]);

  const segs = useMemo(() => segments(windows), [windows]);
  const update = (i: number, patch: Partial<Window>) => { setWindows((ws) => ws.map((w, j) => (j === i ? { ...w, ...patch } : w))); setDirty(true); };

  // simulation de l'heure de fin
  const remaining = job?.running ? Math.max(0, (job.total_bytes || 0) - (job.progress_bytes || 0)) : null;
  const capacity = job?.running && job.throughput ? job.throughput : null;
  useEffect(() => {
    if (!profile) return;
    const parse = (s: string) => {
      const m = s.trim().match(/^(\d+(?:[.,]\d+)?)\s*([KMGTP]?)i?B?(?:\/s)?$/i);
      if (!m) return 0;
      return parseFloat(m[1].replace(",", ".")) * 1024 ** "_KMGTP".indexOf((m[2] || "_").toUpperCase() || "_");
    };
    const rb = remaining ?? parse(manual.volume);
    const cap = capacity ?? parse(manual.capacity);
    if (!rb || !cap) { setEta(null); return; }
    const t = window.setTimeout(() => {
      api.post<{ eta: string | null }>("/api/schedule/simulate", {
        profile: { ...profile, schedule: { ...(profile.schedule || {}), windows } }, remaining_bytes: Math.round(rb), capacity_bps: cap,
      }).then((r) => setEta(r.eta)).catch(() => setEta(null));
    }, 300);
    return () => window.clearTimeout(t);
  }, [profile, windows, remaining, capacity, manual]);

  const hourAt = (e: MouseEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    return Math.max(0, Math.min(24, Math.round((e.clientY - r.top) / HOUR_PX)));
  };
  const onDown = (day: number) => (e: MouseEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).closest(".block")) return;
    const h = hourAt(e);
    setDrag({ day, a: h, b: h });
  };
  const onMove = (day: number) => (e: MouseEvent<HTMLDivElement>) => { if (drag && drag.day === day) setDrag({ ...drag, b: hourAt(e) }); };
  const addWindow = () => {
    setWindows((ws) => { setSel(ws.length); return [...ws, { days: ["mon", "tue", "wed", "thu", "fri"], from: "08:00", to: "19:00", rate: "pause" }]; });
    setDirty(true);
  };
  const onUp = () => {
    if (!drag) return;
    let a = Math.min(drag.a, drag.b), b = Math.max(drag.a, drag.b);
    if (a === b) b = Math.min(24, a + 1);
    const w: Window = { days: [DAYS[drag.day]], from: hhmm(a * 60), to: b === 24 ? "24:00" : hhmm(b * 60), rate: "20MB/s" };
    setWindows((ws) => { setSel(ws.length); return [...ws, w]; });
    setDirty(true);
    setDrag(null);
  };

  const save = async () => {
    if (!profile) return;
    try {
      const r = await api.put<{ schedule: ProfileData["schedule"]; applied_to_running_job: boolean }>(
        `/api/profiles/${encodeURIComponent(name)}/schedule`, { ...(profile.schedule || {}), windows });
      setProfile({ ...profile, schedule: r.schedule });
      setDirty(false);
      toast(r.applied_to_running_job ? "Planning enregistré et appliqué tout de suite à la copie en cours" : "Planning enregistré");
    } catch (e) {
      const ae = e as ApiError;
      const rate = ae.details?.find((d) => d.loc.endsWith(".rate"));
      toast(rate ? rate.msg : ae.details?.length ? "Une plage est invalide : vérifiez les heures (HH:MM) et le débit" : ae.message, true);
    }
  };

  if (!profile) return <div className="muted">Chargement…</div>;
  const w = sel !== null ? windows[sel] : null;
  const selDays = w ? expandDays(w.days) : [];

  return (
    <>
      <div className="crumbs"><Link to="/planning">Planning</Link> / <Link to={`/jobs/${name}`}>{name}</Link></div>
      <header className="page-head">
        <div><h1>Planning de {name}</h1><p>Pauses et limites de débit par plage horaire. Glissez dans une colonne ou utilisez « Ajouter une plage », puis cliquez sur une plage pour la modifier. Modifiable pendant la copie : appliqué dès l'enregistrement. Fuseau : {profile.schedule?.timezone || "Europe/Paris"}.</p></div>
        <div className="btn-row">
          <button className="btn" onClick={addWindow}>Ajouter une plage</button>
          <button className="btn primary" onClick={save} disabled={!dirty}>Enregistrer</button>
        </div>
      </header>
      <div className="row">
        <section className="card" style={{ flex: "2 1 640px", minWidth: 0 }} aria-labelledby="h-sem">
          <div className="card-head">
            <h2 id="h-sem">Semaine type</h2>
            <div className="legend">
              <span><i className="b-lim" />Bridé</span><span><i className="b-free" />Illimité</span><span><i className="b-pause" />Pause</span>
              <span><i style={{ background: "#fff", borderStyle: "dashed", borderColor: "#9AA6B2" }} />Hors plage : {profile.copy?.rate || "illimité"}</span>
            </div>
          </div>
          <div className="table-wrap" onMouseUp={onUp} onMouseLeave={() => setDrag(null)}>
            <div className="week">
              <div className="week-hours" aria-hidden="true" style={{ height: 508 }}>
                {[0, 4, 8, 12, 16, 20, 24].map((h) => <span key={h} style={{ top: 28 + h * HOUR_PX - 6 }}>{hhmm(h * 60)}</span>)}
              </div>
              <div className="week-days">
                {DAY_LABELS.map((label, d) => (
                  <div key={label}>
                    <div className="week-day-name">{label}</div>
                    <div className="week-col" onMouseDown={onDown(d)} onMouseMove={onMove(d)} aria-label={`Plages du ${label}`}>
                      {segs.filter((s) => s.day === d).map((s, k) => {
                        const win = windows[s.win];
                        return (
                          <button key={k} type="button" className={`block b-${kind(win.rate)}${sel === s.win ? " sel" : ""}`}
                            style={{ top: (s.start / 60) * HOUR_PX, height: Math.max(12, ((s.end - s.start) / 60) * HOUR_PX) }}
                            onClick={() => setSel(s.win)} title={`${rateLabel(win.rate)} de ${win.from} à ${win.to}`}>
                            {(s.end - s.start) >= 90 ? rateLabel(win.rate) : ""}
                          </button>
                        );
                      })}
                      {drag && drag.day === d && (
                        <div className="block b-draft" style={{ top: Math.min(drag.a, drag.b) * HOUR_PX, height: Math.max(1, Math.abs(drag.b - drag.a)) * HOUR_PX }} />
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </section>

        <aside className="col-1">
          <section className="card" aria-labelledby="h-plage">
            <h2 id="h-plage">{w ? "Plage sélectionnée" : "Aucune plage sélectionnée"}</h2>
            {!w && <p className="muted" style={{ margin: 0, fontSize: 13 }}>{windows.length} plage(s). Glissez dans la grille ou cliquez sur « Ajouter une plage ».</p>}
            {w && sel !== null && (
              <>
                <fieldset style={{ border: 0, margin: 0, padding: 0 }}>
                  <legend className="label">Jours</legend>
                  <div className="daypick">
                    {DAY_LABELS.map((l, d) => (
                      <label key={l}><input type="checkbox" checked={selDays.includes(d)} onChange={(e) => {
                        const next = e.target.checked ? [...selDays, d] : selDays.filter((x) => x !== d);
                        if (next.length) update(sel, { days: next.sort().map((x) => DAYS[x]) });
                      }} /><span>{l}</span></label>
                    ))}
                  </div>
                </fieldset>
                <div className="grid-2">
                  <div className="field"><label htmlFor="pf">De</label><input id="pf" value={w.from} onChange={(e) => update(sel, { from: e.target.value })} placeholder="08:00" /></div>
                  <div className="field"><label htmlFor="pt">À</label><input id="pt" value={w.to} onChange={(e) => update(sel, { to: e.target.value })} placeholder="19:00" /></div>
                </div>
                <div className="field">
                  <label htmlFor="pr">Débit</label>
                  <select id="pr" value={kind(w.rate) === "lim" ? "lim" : kind(w.rate)} onChange={(e) => update(sel, { rate: e.target.value === "pause" ? "pause" : e.target.value === "free" ? "unlimited" : "20MB/s" })}>
                    <option value="lim">Limité</option><option value="free">Illimité</option><option value="pause">Pause</option>
                  </select>
                </div>
                {kind(w.rate) === "lim" && <div className="field"><label htmlFor="prv">Limite</label><input id="prv" value={w.rate} onChange={(e) => update(sel, { rate: e.target.value })} /><div className="hint">Ex. 20MB/s, 500MiB/s.</div></div>}
                <div className="hint">Une plage qui finit avant de commencer passe minuit (ex. 19:00 → 08:00).</div>
                <button className="btn danger" onClick={() => { setWindows((ws) => ws.filter((_, j) => j !== sel)); setSel(null); setDirty(true); }}>Supprimer la plage</button>
              </>
            )}
          </section>

          <section className="card" aria-labelledby="h-fin">
            <h2 id="h-fin">Heure de fin simulée</h2>
            {remaining !== null && capacity ? (
              <p className="muted" style={{ margin: 0, fontSize: 13 }}>D'après la tâche en cours : {size(remaining)} restants, capacité observée {size(capacity)}/s.</p>
            ) : (
              <div className="grid-2">
                <div className="field"><label htmlFor="vol">Volume à copier</label><input id="vol" value={manual.volume} onChange={(e) => setManual({ ...manual, volume: e.target.value })} /></div>
                <div className="field"><label htmlFor="capa">Débit possible</label><input id="capa" value={manual.capacity} onChange={(e) => setManual({ ...manual, capacity: e.target.value })} /></div>
              </div>
            )}
            <div className="banner ok" style={{ padding: "12px 14px" }}><strong>{eta ? `Fin : ${when(eta)}` : "Fin : au-delà de 60 jours, ou planning toujours en pause"}</strong></div>
          </section>
        </aside>
      </div>
    </>
  );
}
