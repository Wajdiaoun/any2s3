import { Link, useNavigate } from "react-router-dom";
import { ProfileSummary } from "../api";
import { can, useMe } from "../App";
import { JobState } from "../api";
import { Sparkline } from "../components/charts";
import { ActivityPanel, ServerPanel } from "../components/overview";
import { Bar, Icon, Status, usePoll } from "../components/ui";
import { ago, count, dur, files, int, limit, pct, perSec, size, sizeParts, speed, speedParts, when } from "../format";
import { t } from "../i18n";

/** Une ligne qui dit ce que fait la tâche en ce moment. */
function nowLine(j: JobState): string {
  if (j.outage) return t("{v} indisponible depuis {dur} : reprise automatique à son retour", { v: j.outage.kind === "s3" ? "S3" : "source", dur: dur(j.outage.seconds) });
  if (j.paused) return t("en pause (demandée)");
  switch (j.phase) {
    case "init":
    case "connect": return t("connexion au S3…");
    case "scan": return j.scan ? t("scan : {files} trouvés ({size})", { files: files(j.scan.files), size: size(j.scan.bytes) }) : t("scan de la source…");
    case "prepare": return t("reprise des envois interrompus…");
    case "finishing": return t("fin des envois en cours…");
    case "copy": {
      if (j.rate_limit === 0) return t("pause planifiée (planning)");
      const done = (j.files_done || 0) + (j.files_skipped || 0);
      return t("copie : {done} / {total} · {active} en cours", { done: int(done), total: files(j.total_files), active: int(j.files_active) });
    }
    default: return j.phase_label || "";
  }
}

export default function Dashboard() {
  const me = useMe();
  const nav = useNavigate();
  const { data, error } = usePoll<ProfileSummary[]>("/api/profiles", 2500);
  const list = (data || []).filter((p) => !p.invalid);
  const running = list.filter((p) => p.job?.running);
  const throughput = running.reduce((s, p) => s + (p.job?.throughput || 0), 0);
  const filesRate = running.reduce((s, p) => s + (p.job?.files_rate || 0), 0);
  const remaining = running.reduce((s, p) => s + Math.max(0, (p.job?.total_bytes || 0) - (p.job?.progress_bytes || 0)), 0);
  const failed = list.reduce((s, p) => s + (p.job?.counts?.failed?.files || 0), 0);
  const failedJobs = list.filter((p) => (p.job?.counts?.failed?.files || 0) > 0).length;
  const errors = list.filter((p) => p.job?.status === "error" || p.job?.result?.error);
  const sorted = [...list].sort((a, b) => Number(!!b.job?.running) - Number(!!a.job?.running) || a.name.localeCompare(b.name));

  return (
    <>
      <header className="page-head">
        <div>
          <h1>{t("Tableau de bord")}</h1>
          <p>{count(list.length, t("tâche"), t("tâches"))} · {t("actualisé toutes les 2 secondes · débit mesuré en continu")}</p>
        </div>
        {can(me, "operator") && (
          <div className="btn-row">
            <Link className="btn" to="/profiles?import=1">{t("Importer un profil")}</Link>
            <Link className="btn primary" to="/profiles/new"><Icon name="plus" />{t("Nouvelle tâche")}</Link>
          </div>
        )}
      </header>
      {error && <div className="banner bad" role="alert">{error}</div>}

      <section className="grid-4" aria-label={t("Indicateurs")}>
        <div className="card" style={{ gap: 4 }}>
          <div className="kpi-label">{t("Tâches actives")}</div>
          <div className="kpi-value">{running.length}</div>
          <div className="muted" style={{ fontSize: 13 }}>{running.filter((p) => p.job?.paused).length} {t("en pause")}</div>
        </div>
        <div className="card" style={{ gap: 4 }}>
          <div className="kpi-label">{t("Débit total")}</div>
          <div className="kpi-value">{speedParts(throughput)[0]} <small>{speedParts(throughput)[1]}</small></div>
          <div className="muted" style={{ fontSize: 13 }}>{running.length ? perSec(filesRate) : t("toutes tâches confondues")}</div>
        </div>
        <div className="card" style={{ gap: 4 }}>
          <div className="kpi-label">{t("Reste à copier")}</div>
          <div className="kpi-value">{sizeParts(remaining)[0]} <small>{sizeParts(remaining)[1]}</small></div>
          <div className="muted" style={{ fontSize: 13 }}>{t("sur les tâches en cours")}</div>
        </div>
        <div className="card" style={{ gap: 4 }}>
          <div className="kpi-label">{t("Fichiers en échec")}</div>
          <div className="kpi-value" style={{ color: failed ? "var(--bad)" : undefined }}>{int(failed)}</div>
          <div className="muted" style={{ fontSize: 13 }}>{failed ? t("sur {jobs} · relançables", { jobs: count(failedJobs, t("tâche"), t("tâches")) }) : t("aucun")}</div>
        </div>
      </section>

      {errors.map((p) => (
        <div key={p.name} className="banner bad" role="alert">
          <Icon name="warn" color="var(--bad)" />
          <span style={{ flex: "1 1 320px" }}><strong>{p.name} :</strong> {p.job?.error || p.job?.result?.error}</span>
          <Link to={`/jobs/${p.name}`} style={{ color: "inherit", fontWeight: 600 }}>{t("Voir la tâche")}</Link>
        </div>
      ))}

      <section className="card flush" aria-labelledby="t-taches">
        <div className="card-head"><h2 id="t-taches">{t("Tâches")}</h2><span className="muted" style={{ fontSize: 13 }}>{t("Les tâches en cours d'abord")}</span></div>
        {!sorted.length ? (
          <div className="empty">{t("Aucune tâche.")}{" "}{can(me, "operator") && <Link to="/profiles/new">{t("Créer la première")}</Link>}</div>
        ) : (
          <div className="table-wrap">
            <table className="t" style={{ minWidth: 900 }}>
              <thead><tr>
                <th scope="col" style={{ width: "24%" }}>{t("Tâche")}</th>
                <th scope="col" style={{ width: "26%" }}>{t("Progression")}</th>
                <th scope="col" style={{ width: "12%" }}>{t("Débit")}</th>
                <th scope="col" style={{ width: "15%" }}>{t("Fin estimée")}</th>
                <th scope="col" style={{ width: "13%" }}>{t("Statut")}</th>
                <th scope="col" style={{ width: "10%" }}><span className="sr-only">{t("Actions")}</span></th>
              </tr></thead>
              <tbody>
                {sorted.map((p) => {
                  const j = p.job;
                  const done = j?.counts?.done, skipped = j?.counts?.skipped;
                  const copying = j?.running && (j.phase === "copy" || j.phase === "finishing");
                  const p100 = copying ? pct(j?.progress_bytes, j?.total_bytes) : null;
                  return (
                    <tr key={p.name} className="click" onClick={(e) => !(e.target as HTMLElement).closest("a") && !window.getSelection()?.toString() && nav(`/jobs/${p.name}`)}>
                      <th scope="row">
                        <div style={{ fontWeight: 600 }}><Link to={`/jobs/${p.name}`} style={{ color: "var(--ink)", textDecoration: "none" }}>{p.name}</Link></div>
                        <div className="mono muted path" title={`${p.source} → ${p.bucket}/${p.prefix}`}><span>{p.source}</span><span>→ {p.bucket}/{p.prefix}</span></div>
                      </th>
                      <td>
                        {j?.running ? (
                          <>
                            {p100 !== null && (
                              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                                <div style={{ flex: 1 }}><Bar value={p100} /></div>
                                <span style={{ fontSize: 13, fontWeight: 600, minWidth: 46 }}>{Math.floor(p100)} %</span>
                              </div>
                            )}
                            <div style={{ fontSize: 12, marginTop: 4 }}>{nowLine(j)}</div>
                            {p100 !== null && <div className="muted" style={{ fontSize: 12 }}>{size(j.progress_bytes)} / {size(j.total_bytes)}</div>}
                          </>
                        ) : (
                          <span className="muted" style={{ fontSize: 13 }}>
                            {done || skipped ? t("{files} copiés ({size})", { files: files((done?.files || 0) + (skipped?.files || 0)), size: size((done?.bytes || 0) + (skipped?.bytes || 0)) }) : "—"}
                            {j?.result?.avg_bps ? <div style={{ fontSize: 12 }}>{t("dernier lancement : {d}, moyenne {rate}", { d: dur(j.result.seconds), rate: speed(j.result.avg_bps) })}</div> : null}
                          </span>
                        )}
                      </td>
                      <td>
                        {j?.running ? (
                          <>
                            <div style={{ fontWeight: 600 }}>{speed(j.throughput)}</div>
                            <Sparkline points={j.spark || []} />
                            <div className="muted" style={{ fontSize: 12 }}>{t("moy. {avg} · plafond {cap}", { avg: speed(j.throughput_avg), cap: limit(j.rate_limit) })}</div>
                          </>
                        ) : "—"}
                      </td>
                      <td>{j?.running ? (copying ? when(j.eta) : t("après le scan")) : j?.last_run ? t("fini {when}", { when: when(j.last_run) }) : "—"}</td>
                      <td>{j && <Status status={j.status} />}{j?.running && <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>{t("activité {ago}", { ago: ago(j.last_activity) })}</div>}</td>
                      <td><Link to={`/jobs/${p.name}`} style={{ fontWeight: 600, fontSize: 13 }}>{t("Ouvrir")}</Link></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <ActivityPanel names={list.map((p) => p.name).sort()} />
      <ServerPanel />
    </>
  );
}
