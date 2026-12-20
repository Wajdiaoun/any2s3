import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, FileRow, JobState, ProfileData } from "../api";
import { can, useMe } from "../App";
import { Bar, fmtCounts, Status, ThroughputChart, usePoll, useToast } from "../components/ui";
import { duration, int, limit, pct, size, speed, when } from "../format";

export default function JobPage() {
  const { name = "" } = useParams();
  const me = useMe();
  const toast = useToast();
  const { data: st, reload } = usePoll<JobState>(`/api/jobs/${encodeURIComponent(name)}`, 2000);
  const { data: failed, reload: reloadFailed } = usePoll<FileRow[]>(`/api/jobs/${encodeURIComponent(name)}/files?status=failed&limit=200`, 10000);
  const { data: profile } = usePoll<ProfileData>(`/api/profiles/${encodeURIComponent(name)}`, 0);
  const [busy, setBusy] = useState(false);

  const act = async (path: string, body?: unknown, ok?: string) => {
    setBusy(true);
    try {
      await api.post(`/api/jobs/${encodeURIComponent(name)}/${path}`, body);
      if (ok) toast(ok);
      reload();
      reloadFailed();
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setBusy(false);
    }
  };

  const retryOne = async (id: number) => {
    try {
      await api.post(`/api/jobs/${encodeURIComponent(name)}/files/${id}/retry`);
      toast("Fichier remis dans la file : il sera copié au prochain lancement");
      reloadFailed();
    } catch (e) {
      toast((e as Error).message, true);
    }
  };

  if (!st) return <div className="muted">Chargement…</div>;
  const running = st.running;
  const p100 = running ? pct(st.progress_bytes, st.total_bytes) : null;
  const nFailed = st.counts?.failed?.files || 0;
  const op = can(me, "operator");

  return (
    <>
      <div className="crumbs"><Link to="/">Tableau de bord</Link> / <Link to="/profiles">Tâches</Link></div>
      <header className="page-head">
        <div style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap" }}>
          <h1>{name}</h1>
          <Status status={st.status} />
        </div>
        {op && (
          <div className="btn-row">
            {running && !st.paused && <button className="btn" disabled={busy} onClick={() => act("pause", undefined, "Pause : les parts en cours se terminent")}>Pause</button>}
            {running && st.paused && <button className="btn primary" disabled={busy} onClick={() => act("resume", undefined, "Reprise")}>Reprendre</button>}
            {running && <button className="btn danger" disabled={busy} onClick={() => window.confirm("Arrêter la tâche ? Elle reprendra là où elle s'est arrêtée au prochain lancement.") && act("stop", undefined, "Arrêt demandé")}>Arrêter</button>}
            {!running && <button className="btn" disabled={busy} onClick={() => act("start", { dry_run: true }, "Simulation lancée")}>Simuler</button>}
            {!running && nFailed > 0 && <button className="btn" disabled={busy} onClick={() => act("start", { retry_failed: true }, "Relance des échecs")}>Relancer les échecs ({int(nFailed)})</button>}
            {!running && <button className="btn primary" disabled={busy} onClick={() => act("start", {}, "Tâche lancée")}>{st.status === "never_run" ? "Lancer" : "Lancer / reprendre"}</button>}
          </div>
        )}
      </header>

      {(st.error || st.result?.error) && <div className="banner bad" role="alert">{st.error || st.result?.error}</div>}
      {!running && (st.counts?.deferred?.files || 0) > 0 && (
        <div className="banner warn" role="status">
          {int(st.counts.deferred.files)} fichier(s) modifié(s) trop récemment (réglage « ignorer les fichiers modifiés depuis moins de ») : ils seront copiés à un prochain lancement.
        </div>
      )}
      {!running && (st.counts?.excluded?.files || 0) > 0 && (
        <div className="banner warn" role="status">
          {int(st.counts.excluded.files)} élément(s) non copiables ignorés (liens, fichiers spéciaux, noms invalides) : détail dans le rapport CSV de la tâche.
        </div>
      )}

      <section className="card" aria-label="Progression">
        {running ? (
          <>
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", justifyContent: "space-between", gap: 12 }}>
              <div style={{ fontSize: 40, fontWeight: 700, letterSpacing: -0.5 }}>{st.phase === "scan" || st.phase === "init" ? "Scan…" : `${(p100 || 0).toLocaleString("fr-FR", { maximumFractionDigits: 1 })} %`}</div>
              <div style={{ textAlign: "right" }}>
                <div className="muted" style={{ fontSize: 13 }}>Fin estimée, plages horaires comprises</div>
                <div style={{ fontSize: 20, fontWeight: 700 }}>{st.paused ? "en pause" : st.phase === "copy" ? when(st.eta) : "—"}</div>
              </div>
            </div>
            <Bar value={p100 || 0} big />
            <div className="grid-4" style={{ fontSize: 13 }}>
              <div><div className="muted">Volume</div><div style={{ fontSize: 16, fontWeight: 600 }}>{size(st.progress_bytes)} / {size(st.total_bytes)}</div></div>
              <div><div className="muted">Fichiers</div><div style={{ fontSize: 16, fontWeight: 600 }}>{int((st.files_done || 0) + (st.files_skipped || 0))} / {int(st.total_files)}</div></div>
              <div><div className="muted">Débit actuel</div><div style={{ fontSize: 16, fontWeight: 600 }}>{speed(st.throughput)}</div><div className="muted">plafond {limit(st.rate_limit)}</div></div>
              <div><div className="muted">Déjà identiques sur S3</div><div style={{ fontSize: 16, fontWeight: 600 }}>{int(st.files_skipped)}</div></div>
            </div>
          </>
        ) : (
          <div className="grid-4" style={{ fontSize: 13 }}>
            <div><div className="muted">Copiés</div><div style={{ fontSize: 16, fontWeight: 600 }}>{fmtCounts(st.counts?.done)}</div></div>
            <div><div className="muted">Identiques</div><div style={{ fontSize: 16, fontWeight: 600 }}>{fmtCounts(st.counts?.skipped)}</div></div>
            <div><div className="muted">Restants</div><div style={{ fontSize: 16, fontWeight: 600 }}>{fmtCounts(st.counts?.pending)}</div></div>
            <div><div className="muted">Dernier lancement</div><div style={{ fontSize: 16, fontWeight: 600 }}>{st.last_run ? when(st.last_run) : "jamais"}</div>{st.result?.seconds ? <div className="muted">durée {duration(st.result.seconds)}</div> : null}</div>
          </div>
        )}
      </section>

      <div className="row">
        <div className="col-2">
          <section className="card" aria-labelledby="h-debit">
            <div className="card-head">
              <h2 id="h-debit">Débit</h2>
              <div className="legend"><span><i style={{ background: "#C77700", borderColor: "#C77700" }} />bridé (planning ou limite)</span><span><i style={{ background: "#0B5CAD", borderColor: "#0B5CAD" }} />libre</span></div>
            </div>
            <ThroughputChart points={st.history || []} />
          </section>

          <section className="card flush" aria-labelledby="h-echecs">
            <div className="card-head"><h2 id="h-echecs">Fichiers en échec ({int(nFailed)})</h2></div>
            {!failed?.length ? <div className="empty">Aucun fichier en échec.</div> : (
              <div className="table-wrap">
                <table className="t" style={{ minWidth: 620 }}>
                  <thead><tr>
                    <th scope="col" style={{ width: "42%" }}>Fichier</th>
                    <th scope="col" style={{ width: "40%" }}>Cause</th>
                    <th scope="col" style={{ width: "8%" }}>Essais</th>
                    <th scope="col" style={{ width: "10%" }}><span className="sr-only">Action</span></th>
                  </tr></thead>
                  <tbody>
                    {failed.map((f) => (
                      <tr key={f.id}>
                        <th scope="row" className="mono" style={{ wordBreak: "break-all" }}>{f.path}</th>
                        <td style={{ fontSize: 13 }}>{f.error}</td>
                        <td>{f.attempts}</td>
                        <td>{op && !running && <button className="link-btn" onClick={() => retryOne(f.id)}>Relancer</button>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </div>

        <div className="col-1">
          {running && (
            <section className="card" aria-labelledby="h-cours">
              <h2 id="h-cours">En cours d'envoi</h2>
              {!st.active?.length && <div className="muted">—</div>}
              {st.active?.map((a) => <div key={a.path} className="mono" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={a.path}>{a.path}</div>)}
            </section>
          )}
          {profile && (
            <section className="card" aria-labelledby="h-reglages">
              <div className="card-head">
                <h2 id="h-reglages">Réglages</h2>
                {op && !running && <Link to={`/profiles/${name}/edit`} style={{ fontSize: 13, fontWeight: 600 }}>Modifier</Link>}
              </div>
              <dl className="grid-2" style={{ margin: 0, fontSize: 13, gap: "12px 16px" }}>
                <div><dt className="muted">Source</dt><dd className="mono" style={{ margin: "2px 0 0", wordBreak: "break-all" }}>{profile.source.path}</dd></div>
                <div><dt className="muted">Destination</dt><dd className="mono" style={{ margin: "2px 0 0", wordBreak: "break-all" }}>{profile.destination.bucket}/{profile.destination.prefix}</dd></div>
                <div><dt className="muted">Vérification</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>{{ none: "aucune", size: "taille", sha256: "SHA-256", download: "relecture complète" }[profile.copy?.verify || "sha256"]}</dd></div>
                <div><dt className="muted">Parallélisme</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>{profile.copy?.workers ?? 8} fichiers × {profile.copy?.part_concurrency ?? 4} parts</dd></div>
                <div><dt className="muted">Planning</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}><Link to={`/profiles/${name}/planning`}>{profile.schedule?.windows?.length || 0} plage(s)</Link></dd></div>
                <div><dt className="muted">Reprises</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>{st.bytes_resumed ? `${size(st.bytes_resumed)} repris` : "—"}</dd></div>
              </dl>
            </section>
          )}
        </div>
      </div>
    </>
  );
}
