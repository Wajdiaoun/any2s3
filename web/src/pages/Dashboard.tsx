import { Link } from "react-router-dom";
import { ProfileSummary } from "../api";
import { can, useMe } from "../App";
import { JobState } from "../api";
import { Bar, Icon, Sparkline, Status, usePoll } from "../components/ui";
import { ago, dur, int, limit, pct, perSec, size, speed, when } from "../format";

/** Une ligne qui dit ce que fait la tâche en ce moment. */
function nowLine(j: JobState): string {
  if (j.outage) return `${j.outage.kind === "s3" ? "S3" : "source"} indisponible depuis ${dur(j.outage.seconds)} : reprise automatique à son retour`;
  if (j.paused) return "en pause (demandée)";
  switch (j.phase) {
    case "init":
    case "connect": return "connexion au S3…";
    case "scan": return j.scan ? `scan : ${int(j.scan.files)} fichiers trouvés (${size(j.scan.bytes)})` : "scan de la source…";
    case "prepare": return "reprise des envois interrompus…";
    case "finishing": return "fin des envois en cours…";
    case "copy": {
      if (j.rate_limit === 0) return "pause planifiée (planning)";
      const done = (j.files_done || 0) + (j.files_skipped || 0);
      return `copie : ${int(done)} / ${int(j.total_files)} fichiers · ${int(j.files_active)} en cours`;
    }
    default: return j.phase_label || "";
  }
}

export default function Dashboard() {
  const me = useMe();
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
          <h1>Tableau de bord</h1>
          <p>{list.length} tâche{list.length > 1 ? "s" : ""} · actualisé toutes les 2 secondes · débit mesuré en continu</p>
        </div>
        {can(me, "operator") && (
          <div className="btn-row">
            <Link className="btn" to="/profiles?import=1">Importer un profil</Link>
            <Link className="btn primary" to="/profiles/new"><Icon name="plus" />Nouvelle tâche</Link>
          </div>
        )}
      </header>
      {error && <div className="banner bad" role="alert">{error}</div>}

      <section className="grid-4" aria-label="Indicateurs">
        <div className="card" style={{ gap: 4 }}>
          <div className="kpi-label">Tâches actives</div>
          <div className="kpi-value">{running.length}</div>
          <div className="muted" style={{ fontSize: 13 }}>{running.filter((p) => p.job?.paused).length} en pause</div>
        </div>
        <div className="card" style={{ gap: 4 }}>
          <div className="kpi-label">Débit total</div>
          <div className="kpi-value">{speed(throughput).split(" ")[0]} <small>{speed(throughput).split(" ").slice(1).join(" ")}</small></div>
          <div className="muted" style={{ fontSize: 13 }}>{running.length ? perSec(filesRate) : "toutes tâches confondues"}</div>
        </div>
        <div className="card" style={{ gap: 4 }}>
          <div className="kpi-label">Reste à copier</div>
          <div className="kpi-value">{size(remaining).split(" ")[0]} <small>{size(remaining).split(" ").slice(1).join(" ")}</small></div>
          <div className="muted" style={{ fontSize: 13 }}>sur les tâches en cours</div>
        </div>
        <div className="card" style={{ gap: 4 }}>
          <div className="kpi-label">Fichiers en échec</div>
          <div className="kpi-value" style={{ color: failed ? "var(--bad)" : undefined }}>{int(failed)}</div>
          <div className="muted" style={{ fontSize: 13 }}>{failed ? `sur ${failedJobs} tâche${failedJobs > 1 ? "s" : ""} · relançables` : "aucun"}</div>
        </div>
      </section>

      {errors.map((p) => (
        <div key={p.name} className="banner bad" role="alert">
          <Icon name="warn" color="var(--bad)" />
          <span style={{ flex: "1 1 320px" }}><strong>{p.name} :</strong> {p.job?.error || p.job?.result?.error}</span>
          <Link to={`/jobs/${p.name}`} style={{ color: "inherit", fontWeight: 600 }}>Voir la tâche</Link>
        </div>
      ))}

      <section className="card flush" aria-labelledby="t-taches">
        <div className="card-head"><h2 id="t-taches">Tâches</h2><span className="muted" style={{ fontSize: 13 }}>Les tâches en cours d'abord</span></div>
        {!sorted.length ? (
          <div className="empty">Aucune tâche. {can(me, "operator") && <Link to="/profiles/new">Créer la première</Link>}</div>
        ) : (
          <div className="table-wrap">
            <table className="t" style={{ minWidth: 900 }}>
              <thead><tr>
                <th scope="col" style={{ width: "24%" }}>Tâche</th>
                <th scope="col" style={{ width: "26%" }}>Progression</th>
                <th scope="col" style={{ width: "12%" }}>Débit</th>
                <th scope="col" style={{ width: "15%" }}>Fin estimée</th>
                <th scope="col" style={{ width: "13%" }}>Statut</th>
                <th scope="col" style={{ width: "10%" }}><span className="sr-only">Actions</span></th>
              </tr></thead>
              <tbody>
                {sorted.map((p) => {
                  const j = p.job;
                  const done = j?.counts?.done, skipped = j?.counts?.skipped;
                  const copying = j?.running && (j.phase === "copy" || j.phase === "finishing");
                  const p100 = copying ? pct(j?.progress_bytes, j?.total_bytes) : null;
                  return (
                    <tr key={p.name}>
                      <th scope="row">
                        <div style={{ fontWeight: 600 }}><Link to={`/jobs/${p.name}`} style={{ color: "var(--ink)", textDecoration: "none" }}>{p.name}</Link></div>
                        <div className="mono muted" style={{ marginTop: 3 }}>{p.source} → {p.bucket}/{p.prefix}</div>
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
                            {done || skipped ? `${int((done?.files || 0) + (skipped?.files || 0))} fichiers copiés (${size((done?.bytes || 0) + (skipped?.bytes || 0))})` : "—"}
                            {j?.result?.avg_bps ? <div style={{ fontSize: 12 }}>dernier lancement : {dur(j.result.seconds)}, moyenne {speed(j.result.avg_bps)}</div> : null}
                          </span>
                        )}
                      </td>
                      <td>
                        {j?.running ? (
                          <>
                            <div style={{ fontWeight: 600 }}>{speed(j.throughput)}</div>
                            <Sparkline points={j.spark || []} />
                            <div className="muted" style={{ fontSize: 12 }}>moy. {speed(j.throughput_avg)} · plafond {limit(j.rate_limit)}</div>
                          </>
                        ) : "—"}
                      </td>
                      <td>{j?.running ? (copying ? when(j.eta) : "après le scan") : j?.last_run ? `fini ${when(j.last_run)}` : "—"}</td>
                      <td>{j && <Status status={j.status} />}{j?.running && <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>activité {ago(j.last_activity)}</div>}</td>
                      <td><Link to={`/jobs/${p.name}`} style={{ fontWeight: 600, fontSize: 13 }}>Ouvrir</Link></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
