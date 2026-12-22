// Tableau de bord : activité de toutes les tâches sur une période, derniers lancements, ressources du serveur.
import { useState } from "react";
import { Link } from "react-router-dom";
import { Overview, SystemView } from "../api";
import { count, dur, int, num, size, speed, when } from "../format";
import { t } from "../i18n";
import { BarSeries, MetricLine, OTHER, SERIES, StackedBars } from "./charts";
import { Status, usePoll } from "./ui";

export const PERIODS: [string, string][] = [["6h", t("6 h")], ["24h", t("24 h")], ["7d", t("7 jours")], ["30d", t("30 jours")], ["90d", t("90 jours")]];

export function PeriodPills({ value, onChange }: { value: string; onChange: (p: string) => void }) {
  return (
    <div className="pills" role="group" aria-label={t("Période")}>
      {PERIODS.map(([k, l]) => <button key={k} aria-pressed={value === k} onClick={() => onChange(k)}>{l}</button>)}
    </div>
  );
}

/** Évolution par rapport à la période précédente de même durée. */
function Delta({ now, before }: { now: number; before?: number | null }) {
  if (!before) return null;
  const d = (100 * (now - before)) / before;
  return <span className="muted">{t("{sign}{n} % par rapport à la période précédente", { sign: d > 0 ? "+" : d < 0 ? "−" : "", n: num(Math.abs(d), 0) })}</span>;
}

/** Une série par tâche : les 5 plus actives gardent leur couleur (ordre des noms), le reste est regroupé. */
export function activitySeries(o: Overview, key: "bytes" | "files", names: string[]): BarSeries[] {
  const total = key === "bytes" ? "total_bytes" : "total_files";
  const active = o.jobs.filter((j) => j[total] > 0);
  const top = [...active].sort((a, b) => b[total] - a[total]).slice(0, SERIES.length).map((j) => j.name).sort();
  const order = names.length <= SERIES.length && top.every((n) => names.includes(n)) ? names : top;
  const out = top.map((n) => ({ name: n, color: SERIES[order.indexOf(n)], values: active.find((j) => j.name === n)![key] }));
  const rest = active.filter((j) => !top.includes(j.name));
  if (rest.length) out.push({ name: t("Autres ({n})", { n: rest.length }), color: OTHER, values: o.edges.slice(1).map((_, i) => rest.reduce((s, j) => s + j[key][i], 0)) });
  return out;
}

const STORE = "any2s3_period";

export function ActivityPanel({ names }: { names: string[] }) {
  const [period, setPeriod] = useState<string>(() => { try { return PERIODS.some(([k]) => k === localStorage.getItem(STORE)) ? localStorage.getItem(STORE)! : "24h"; } catch { return "24h"; } });
  const [key, setKey] = useState<"bytes" | "files">("bytes");
  const { data: o, error } = usePoll<Overview>(`/api/overview?period=${period}`, 10000);
  const pick = (p: string) => { setPeriod(p); try { localStorage.setItem(STORE, p); } catch { /* stockage indisponible */ } };
  const daily = period === "30d" || period === "90d";
  return (
    <>
      <section className="card" aria-labelledby="h-activite">
        <div className="card-head">
          <h2 id="h-activite">{t("Activité")}</h2>
          <div className="btn-row">
            <div className="pills" role="group" aria-label={t("Mesure affichée")}>
              <button aria-pressed={key === "bytes"} onClick={() => setKey("bytes")}>{t("Volume")}</button>
              <button aria-pressed={key === "files"} onClick={() => setKey("files")}>{t("Fichiers")}</button>
            </div>
            <PeriodPills value={period} onChange={pick} />
          </div>
        </div>
        {error && <div className="error-text">{error}</div>}
        {o && (
          <>
            <div className="kpis five">
              <div><div className="muted">{t("Volume envoyé")}</div><div className="v">{size(o.totals.bytes)}</div><div className="s"><Delta now={o.totals.bytes} before={o.previous?.bytes} /></div></div>
              <div><div className="muted">{t("Fichiers copiés")}</div><div className="v">{int(o.totals.files)}</div><div className="s">{o.totals.skipped ? t("{n} déjà identiques", { n: int(o.totals.skipped) }) : <Delta now={o.totals.files} before={o.previous?.files} />}</div></div>
              <div><div className="muted">{t("Débit moyen d'une copie")}</div><div className="v">{o.totals.avg_bps ? speed(o.totals.avg_bps) : "—"}</div><div className="s">{o.totals.peak_bps ? t("pic {speed}", { speed: speed(o.totals.peak_bps) }) : ""}</div></div>
              <div><div className="muted">{t("Temps de copie")}</div><div className="v">{o.totals.busy_seconds ? dur(o.totals.busy_seconds) : "—"}</div><div className="s">{t("toutes tâches additionnées")}</div></div>
              <div><div className="muted">{t("Lancements terminés")}</div><div className="v">{int(o.runs.count)}</div><div className="s">{o.runs.count ? t("{ok} réussis · {bad} avec échecs · {cut} interrompus", { ok: int(o.runs.completed), bad: int(o.runs.failed), cut: int(o.runs.interrupted) }) : ""}{o.runs.outages ? ` · ${count(o.runs.outages, t("coupure"), t("coupures"))} (${dur(o.runs.outage_seconds)})` : ""}</div></div>
            </div>
            {o.jobs.some((j) => (key === "bytes" ? j.total_bytes : j.total_files) > 0)
              ? <StackedBars key={period} edges={o.edges} series={activitySeries(o, key, names)} format={key === "bytes" ? size : int} daily={daily}
                  name={`any2s3-${key === "bytes" ? "volume" : "fichiers"}-${period}`} unit={key === "bytes" ? t("octets") : t("fichiers")}
                  title={key === "bytes" ? t("Volume envoyé par tâche") : t("Fichiers copiés par tâche")} />
              : <div className="empty">{t("Aucune copie sur cette période.")}</div>}
          </>
        )}
      </section>
      {o && <RecentRuns o={o} />}
    </>
  );
}

function RecentRuns({ o }: { o: Overview }) {
  return (
    <section className="card flush" aria-labelledby="h-derniers">
      <div className="card-head"><h2 id="h-derniers">{t("Derniers lancements terminés")}</h2><span className="muted" style={{ fontSize: 13 }}>{t("sur la période choisie, toutes tâches")}</span></div>
      {!o.recent.length ? <div className="empty">{t("Aucun lancement terminé sur cette période.")}</div> : (
        <div className="table-wrap">
          <table className="t compact" style={{ minWidth: 900 }}>
            <thead><tr>
              <th scope="col">{t("Fin")}</th><th scope="col">{t("Tâche")}</th><th scope="col">{t("Résultat")}</th><th scope="col" className="r">{t("Copiés")}</th><th scope="col" className="r">{t("Échecs")}</th>
              <th scope="col" className="r">{t("Envoyé")}</th><th scope="col" className="r">{t("Durée de copie")}</th><th scope="col" className="r">{t("Débit moyen")}</th><th scope="col" className="r">{t("Coupures")}</th>
            </tr></thead>
            <tbody>
              {o.recent.map((r) => (
                <tr key={r.job + r.run_id}>
                  <td style={{ whiteSpace: "nowrap" }}>{when(new Date(r.finished * 1000).toISOString())}</td>
                  <th scope="row"><Link to={`/jobs/${r.job}?vue=historique&lancement=${r.run_id}`}>{r.job}</Link></th>
                  <td><Status status={r.status} /></td>
                  <td className="r">{int(r.files_done)}</td><td className="r" style={{ color: r.files_failed ? "var(--bad-ink)" : undefined }}>{int(r.files_failed)}</td>
                  <td className="r">{size(r.bytes_sent)}</td><td className="r">{r.copy_seconds ? dur(r.copy_seconds) : "—"}</td><td className="r">{r.avg_bps ? speed(r.avg_bps) : "—"}</td><td className="r">{int(r.outages)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function ServerPanel() {
  const { data: s } = usePoll<SystemView>("/api/system", 10000);
  if (!s) return null;
  const last = s.points[s.points.length - 1];
  const p1 = (v: number) => `${num(v, 0)} %`;
  const used = s.disk ? s.disk.total - s.disk.free : 0;
  const low = !!s.disk && s.disk.free < Math.max(1024 ** 3, s.disk.total * 0.05);
  return (
    <section className="card" aria-labelledby="h-serveur">
      <div className="card-head"><h2 id="h-serveur">{t("Serveur any2s3")}</h2>
        <span className="muted" style={{ fontSize: 13 }}>{[s.cpus ? count(s.cpus, t("processeur"), t("processeurs")) : "", s.load !== null ? t("charge {n}", { n: num(s.load, 2) }) : "", s.interfaces.join(", ")].filter(Boolean).join(" · ")}</span></div>
      <div className="grid-4">
        <MetricLine label={t("Processeur")} value={last ? p1(last.cpu) : "—"} sub={last ? t("dont any2s3 {n} · attente disque {w}", { n: p1(last.app_cpu), w: p1(last.iowait) }) : ""}
          points={s.points.map((p) => ({ t: p.t, v: p.cpu, w: p.iowait }))} max={100} format={p1} second={t("attente disque")} />
        <MetricLine label={t("Mémoire")} value={last ? size(last.mem) : "—"} sub={last && s.mem_total ? t("sur {total} · any2s3 {app}", { total: size(s.mem_total), app: size(last.app_mem) }) : ""}
          points={s.points.map((p) => ({ t: p.t, v: p.mem }))} max={s.mem_total || undefined} format={size} />
        <MetricLine label={t("Réseau envoyé")} value={last ? speed(last.tx) : "—"} points={s.points.map((p) => ({ t: p.t, v: p.tx }))} format={speed} />
        <MetricLine label={t("Réseau reçu")} value={last ? speed(last.rx) : "—"} points={s.points.map((p) => ({ t: p.t, v: p.rx }))} format={speed} />
      </div>
      {s.disk && (
        <div className={low ? "banner bad" : "muted"} style={{ fontSize: 13 }} role={low ? "alert" : undefined}>
          {t("Disque du suivi et des journaux : {free} libres sur {total} ({p} % utilisés)", { free: size(s.disk.free), total: size(s.disk.total), p: num((100 * used) / s.disk.total, 0) })}
          {low ? ` — ${t("espace presque épuisé : le suivi des copies risque de ne plus pouvoir s'écrire.")}` : ""}
        </div>
      )}
    </section>
  );
}

