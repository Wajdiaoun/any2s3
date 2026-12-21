import { ReactNode, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, ApiError, FileCheck, FileDetail, FileRow, JobState, LogResult, LogSearch, Outage, ProfileData, RunSummary, TargetInfo } from "../api";
import { can, useMe } from "../App";
import { Bar, fmtCounts, Icon, Modal, Status, Tabs, ThroughputChart, usePoll, useToast } from "../components/ui";
import { ago, clock, dateTime, dur, FILE_STATUS, int, limit, LOG_LEVELS, pct, perSec, size, sourceLabel, speed, STATUS, when } from "../format";

type Tab = "suivi" | "fichiers" | "journal" | "historique";

const enc = encodeURIComponent;

export default function JobPage() {
  const { name = "" } = useParams();
  const me = useMe();
  const toast = useToast();
  const [tab, setTab] = useState<Tab>("suivi");
  const [logRun, setLogRun] = useState<string>("");
  const { data: st, reload } = usePoll<JobState>(`/api/jobs/${enc(name)}`, 1500);
  const { data: failed, reload: reloadFailed } = usePoll<FileRow[]>(`/api/jobs/${enc(name)}/files?status=failed&limit=200`, 10000);
  const { data: profile } = usePoll<ProfileData>(`/api/profiles/${enc(name)}`, 0);
  const [busy, setBusy] = useState(false);
  const [target, setTarget] = useState<{ info: TargetInfo; body: Record<string, unknown> } | null>(null);

  const act = async (path: string, body?: Record<string, unknown>, ok?: string) => {
    setBusy(true);
    try {
      await api.post(`/api/jobs/${enc(name)}/${path}`, body);
      if (ok) toast(ok);
      setTarget(null);
      reload();
      reloadFailed();
    } catch (e) {
      const ae = e as ApiError;
      if (ae.data?.code === "target_changed") setTarget({ info: ae.data as unknown as TargetInfo, body: body || {} });
      else toast(ae.message, true);
    } finally {
      setBusy(false);
    }
  };

  if (!st) return <div className="muted">Chargement…</div>;
  const running = st.running;
  const nFailed = st.counts?.failed?.files || 0;
  const op = can(me, "operator");
  const hasJournal = Object.keys(st.counts || {}).length > 0;
  const quick = !running && !!st.resume?.quick && st.resilience?.quick_resume !== false && (profile?.resilience?.quick_resume ?? true);

  return (
    <>
      <div className="crumbs"><Link to="/">Tableau de bord</Link> / <Link to="/profiles">Tâches</Link></div>
      <header className="page-head">
        <div style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap" }}>
          <h1>{name}</h1>
          <Status status={st.status} />
          {running && !st.outage && <LiveDot last={st.last_activity} />}
        </div>
        {op && (
          <div className="btn-row">
            {running && !st.paused && <button className="btn" disabled={busy} onClick={() => act("pause", undefined, "Pause : les parts en cours se terminent, aucune nouvelle ne démarre")}>Pause</button>}
            {running && st.paused && <button className="btn primary" disabled={busy} onClick={() => act("resume", undefined, "Reprise")}>Reprendre</button>}
            {running && <button className="btn danger" disabled={busy} onClick={() => window.confirm("Arrêter la tâche ? Elle reprendra là où elle s'est arrêtée au prochain lancement.") && act("stop", undefined, "Arrêt demandé : fin des parts en cours")}>Arrêter</button>}
            {!running && <button className="btn" disabled={busy} onClick={() => act("start", { dry_run: true }, "Simulation lancée : scan seul, rien n'est envoyé")}>Simuler</button>}
            {!running && nFailed > 0 && <button className="btn" disabled={busy} onClick={() => act("start", { retry_failed: true }, "Relance des fichiers en échec")}>Relancer les échecs ({int(nFailed)})</button>}
            {!running && quick && <button className="btn" disabled={busy} title="Re-parcourir toute la source avant de reprendre (prend en compte les fichiers apparus depuis)" onClick={() => act("start", { full_scan: true }, "Lancement avec un scan complet")}>Reprendre avec un scan complet</button>}
            {!running && <button className="btn primary" disabled={busy} onClick={() => act("start", {}, quick ? "Reprise rapide lancée" : "Tâche lancée")}>{quick ? "Reprendre" : st.status === "never_run" ? "Lancer" : "Lancer / reprendre"}</button>}
          </div>
        )}
      </header>

      {running && st.outage && <OutageBanner o={st.outage} />}
      {!running && st.interrupted_by_restart && (
        <div className="banner warn" role="status">
          <Icon name="warn" color="var(--warn)" />
          <span style={{ flex: "1 1 300px" }}>
            Copie interrompue par un arrêt, un redémarrage ou un plantage du serveur any2s3 (lancement du {dateTime(st.interrupted_by_restart)}).
            Reprise manuelle (réglage du profil) : « {quick ? "Reprendre" : "Lancer / reprendre"} » la fait repartir de là où elle s'était arrêtée,
            sans renvoyer ce qui est déjà copié{quick && st.resume?.left ? ` ; ${int(st.resume.left)} fichier(s) restant(s), sans re-parcourir la source` : ""}.
          </span>
        </div>
      )}
      {(st.error || st.result?.error) && !running && !st.interrupted_by_restart && <div className="banner bad" role="alert"><Icon name="warn" color="var(--bad)" /><span style={{ flex: "1 1 300px" }}>{st.error || st.result?.error}</span></div>}
      {!running && (st.counts?.deferred?.files || 0) > 0 && (
        <div className="banner warn" role="status">
          {int(st.counts.deferred.files)} fichier(s) modifié(s) trop récemment (réglage « ignorer les fichiers modifiés depuis moins de ») : ils seront copiés à un prochain lancement.
        </div>
      )}
      {!running && (st.counts?.excluded?.files || 0) > 0 && (
        <div className="banner warn" role="status">
          {int(st.counts.excluded.files)} élément(s) non copiables ignorés (liens, fichiers spéciaux, noms invalides) : liste dans l'onglet Fichiers, filtre « Exclus ».
        </div>
      )}

      <Tabs<Tab> label="Vues de la tâche" value={tab} onChange={setTab}
        tabs={[["suivi", "Suivi"], ["fichiers", "Fichiers"], ["journal", "Journal d'activité"], ["historique", "Historique"]]} />

      {tab === "suivi" && (
        <>
          {running ? <LiveView st={st} s3src={profile?.source?.type === "s3"} /> : <LastRun st={st} />}
          <div className="row">
            <div className="col-2">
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
                            <td style={{ fontSize: 13 }}>{f.error}<div className="muted" style={{ fontSize: 12 }}>{f.finished ? `le ${dateTime(f.finished)}` : ""}</div></td>
                            <td>{f.attempts}</td>
                            <td>{op && !running && <RetryButton name={name} id={f.id} onDone={reloadFailed} />}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </div>
            <div className="col-1">
              {profile && <Settings name={name} profile={profile} st={st} op={op} />}
              {op && !running && hasJournal && (
                <section className="card" aria-labelledby="h-reset">
                  <h2 id="h-reset">Repartir de zéro</h2>
                  <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                    Oublie l'état de chaque fichier. Au prochain lancement, tout est rescanné ; les objets déjà identiques sur S3 sont reconnus
                    et ne sont pas renvoyés. L'historique et les journaux sont gardés.
                  </p>
                  <div><button className="btn small danger" disabled={busy} onClick={() => window.confirm("Réinitialiser le suivi de cette tâche ?") && act("reset", undefined, "Suivi réinitialisé")}>Réinitialiser le suivi</button></div>
                </section>
              )}
            </div>
          </div>
        </>
      )}
      {tab === "fichiers" && <FilesTab name={name} running={running} op={op} />}
      {tab === "journal" && <LogTab name={name} running={running} level={st.log_level || profile?.logs?.level || "normal"} run={logRun} setRun={setLogRun} />}
      {tab === "historique" && <RunsTab name={name} running={running} openLog={(r) => { setLogRun(r); setTab("journal"); }} />}

      {target && (
        <TargetDialog info={target.info} busy={busy} onClose={() => setTarget(null)}
          onChoose={(choice) => act("start", { ...target.body, on_target_change: choice }, choice === "reset" ? "Suivi remis à zéro : lancement vers la nouvelle destination" : "Suivi conservé : lancement")} />
      )}
    </>
  );
}

// ---------------------------------------------------------------- coupures
function OutageBanner({ o }: { o: NonNullable<JobState["outage"]> }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = window.setInterval(() => tick((x) => x + 1), 1000); return () => window.clearInterval(t); }, []);
  const now = Date.now() / 1000;
  const label = o.kind === "s3" ? "Le stockage S3" : "La source";
  return (
    <div className="banner warn" role="alert">
      <span className="spinner" aria-hidden="true" />
      <span style={{ flex: "1 1 300px" }}>
        <strong>{label} ne répond plus depuis {dur(now - o.since)}</strong> : {o.reason}.<br />
        Copie suspendue : rien n'est compté en échec, elle reprendra seule dès son retour.
        Vérification {o.checks ? `n° ${o.checks + 1} ` : ""}dans {dur(Math.max(0, o.next_check - now))}
        {o.give_up_at ? ` ; abandon le ${dateTime(o.give_up_at)} (la tâche restera reprenable)` : " ; attente sans limite"}.
      </span>
    </div>
  );
}

function OutageList({ outages }: { outages: Outage[] }) {
  if (!outages.length) return null;
  return (
    <div style={{ fontSize: 13 }}>
      <div className="muted" style={{ marginBottom: 4 }}>Coupures pendant ce lancement</div>
      <ul style={{ margin: 0, paddingLeft: 18 }}>
        {outages.map((o) => (
          <li key={o.since}>
            {o.kind === "s3" ? "S3" : "Source"} : {clock(o.since)} → {o.end ? clock(o.end) : "…"} ({dur((o.end || Date.now() / 1000) - o.since)})
            {o.stopped ? " — tâche arrêtée" : " — reprise automatique"} · <span className="muted">{o.reason}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

const liveOutages = (st: JobState): Outage[] => [
  ...(st.outages || []),
  ...(st.outage ? [{ kind: st.outage.kind, since: st.outage.since, reason: st.outage.reason, checks: st.outage.checks }] : []),
];

// ---------------------------------------------------------------- suivi en direct
function LiveDot({ last }: { last?: number }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = window.setInterval(() => tick((x) => x + 1), 1000); return () => window.clearInterval(t); }, []);
  const age = last ? Date.now() / 1000 - last : 0;
  const stale = age > 30;
  return (
    <span className={stale ? "live stale" : "live"} title="Dernier signe d'activité de la copie">
      <i />{stale ? `aucune activité ${ago(last)}` : `active · ${ago(last)}`}
    </span>
  );
}

const FLOW = ["connect", "scan", "copy", "done"];
const FLOW_LABEL: Record<string, string> = { connect: "Connexion", scan: "Scan de la source", copy: "Copie", done: "Terminé" };

function Stepper({ st }: { st: JobState }) {
  const phases = st.phases || [];
  const norm = (p: string) => (p === "prepare" ? "scan" : p === "finishing" ? "copy" : p === "init" ? "connect" : p);
  const nowIdx = FLOW.indexOf(norm(st.phase || "init"));
  const spent = (key: string) => phases.filter((p) => norm(p.phase) === key).reduce((s, p) => s + ((p.end || Date.now() / 1000) - p.start), 0);
  return (
    <div className="stepper" aria-label="Étapes de la tâche">
      {FLOW.slice(0, 3).map((k, i) => (
        <div key={k} className={i < nowIdx ? "past" : i === nowIdx ? "now" : ""} aria-current={i === nowIdx ? "step" : undefined}>
          <strong>{FLOW_LABEL[k]}</strong>
          {k === "scan" && st.quick_resume ? "reprise rapide, sans scan" : i <= nowIdx ? dur(spent(k)) : "à venir"}
        </div>
      ))}
    </div>
  );
}

function whatNow(st: JobState, s3src = false): ReactNode {
  const sc = st.scan;
  switch (st.phase) {
    case "init":
    case "connect":
      return st.quick_resume ? "Reprise rapide : la liste du dernier scan complet est reprise, sans re-parcourir la source…" : "Connexion au S3 et vérification des identifiants…";
    case "scan":
      return sc ? (
        <>{s3src ? "Liste du bucket source" : "Parcours de la source"} : <strong>{int(sc.files)} {s3src ? "objets" : "fichiers"} ({size(sc.bytes)})</strong> trouvés dans {int(sc.dirs)} {s3src ? "dossiers" : "répertoires"}
          {sc.seconds > 1 ? ` · ${perSec(sc.files / sc.seconds).replace("fichiers/s", "fichiers trouvés/s")}` : ""}
          {sc.excluded ? ` · ${int(sc.excluded)} exclus` : ""}{sc.deferred ? ` · ${int(sc.deferred)} reportés (trop récents)` : ""}
          {sc.current && <div className="mono muted" style={{ marginTop: 4, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>dans {sc.current}</div>}
        </>
      ) : "Démarrage du parcours de la source…";
    case "prepare":
      return "Nettoyage des envois interrompus lors du lancement précédent…";
    case "finishing":
      return "Fin des envois en cours et écriture du rapport…";
    case "copy": {
      if (st.paused) return "En pause (demandée) : les parts en cours se terminent, aucune nouvelle ne démarre.";
      if (st.rate_limit === 0) return "Pause planifiée : la copie reprendra à la prochaine plage autorisée (voir le planning).";
      const finished = (st.files_done || 0) + (st.files_skipped || 0) + (st.files_failed || 0);
      const queued = Math.max(0, (st.total_files || 0) - finished - (st.files_active || 0));
      if (!st.total_files) return "Rien à copier : tous les fichiers sont déjà à jour sur S3.";
      return <>{int(st.files_active)} fichier(s) en cours · {int(queued)} en file d'attente{st.rate_limit ? ` · débit plafonné à ${speed(st.rate_limit)}` : ""}</>;
    }
    default:
      return st.phase_label;
  }
}

function LiveView({ st, s3src = false }: { st: JobState; s3src?: boolean }) {
  const copying = st.phase === "copy" || st.phase === "finishing";
  const p100 = pct(st.progress_bytes, st.total_bytes);
  const finished = (st.files_done || 0) + (st.files_skipped || 0);
  const elapsed = st.started_at ? Date.now() / 1000 - st.started_at : 0;
  return (
    <>
      <section className="card" aria-label="Progression">
        <Stepper st={st} />
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", justifyContent: "space-between", gap: 12 }}>
          <div style={{ fontSize: 38, fontWeight: 700, letterSpacing: -0.5 }}>
            {copying ? `${p100.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} %` : st.phase === "scan" ? `${int(st.scan?.files)} fichiers` : "…"}
          </div>
          <div style={{ textAlign: "right" }}>
            <div className="muted" style={{ fontSize: 13 }}>Fin estimée, plages horaires comprises</div>
            <div style={{ fontSize: 20, fontWeight: 700 }}>{st.paused ? "en pause" : copying && st.eta ? when(st.eta) : copying ? "calcul…" : "après le scan"}</div>
          </div>
        </div>
        <Bar value={copying ? p100 : 0} big />
        <div role="status" style={{ fontSize: 14 }}>{whatNow(st, s3src)}</div>
        {copying && (
          <div className="kpis">
            <div><div className="muted">Volume</div><div className="v">{size(st.progress_bytes)} / {size(st.total_bytes)}</div><div className="s">reste {size(Math.max(0, (st.total_bytes || 0) - (st.progress_bytes || 0)))}</div></div>
            <div><div className="muted">Fichiers</div><div className="v">{int(finished)} / {int(st.total_files)}</div><div className="s">{int(st.files_skipped)} déjà identiques{st.files_failed ? ` · ${int(st.files_failed)} en échec` : ""}</div></div>
            <div><div className="muted">Débit actuel</div><div className="v">{speed(st.throughput)}</div><div className="s">plafond {limit(st.rate_limit)}</div></div>
            <div><div className="muted">Débit moyen</div><div className="v">{speed(st.throughput_avg)}</div><div className="s">pic {speed(st.throughput_peak)}</div></div>
            <div><div className="muted">Fichiers par seconde</div><div className="v">{perSec(st.files_rate).replace(" fichiers/s", "")}</div><div className="s">moyenne {perSec(st.files_rate_avg)}</div></div>
            <div><div className="muted">Durée</div><div className="v">{dur(elapsed)}</div><div className="s">dont copie {dur(st.copy_seconds)}</div></div>
            <div><div className="muted">Envoyé sur le réseau</div><div className="v">{size(st.bytes_sent)}</div><div className="s">{st.bytes_resumed ? `${size(st.bytes_resumed)} repris d'un lancement précédent` : "aucune reprise"}</div></div>
            <div><div className="muted">Démarrée</div><div className="v">{clock(st.started_at, false)}</div><div className="s">{st.run_id ? `lancement ${st.run_id}` : ""}</div></div>
          </div>
        )}
      </section>
      <div className="row">
        <div className="col-2">
          <section className="card" aria-labelledby="h-debit">
            <div className="card-head">
              <h2 id="h-debit">Débit en direct</h2>
              <div className="legend"><span><i style={{ background: "#9EC5EE", borderColor: "#0B5CAD" }} />libre</span><span><i style={{ background: "#F5C26B", borderColor: "#C77700" }} />bridé</span><span><i style={{ borderStyle: "dashed", borderColor: "#C77700" }} />plafond</span></div>
            </div>
            <ThroughputChart points={st.history || []} phases={st.phases} outages={liveOutages(st)} empty={st.phase === "scan" ? "Le scan de la source est en cours : la courbe démarre avec la copie." : undefined} />
            <OutageList outages={liveOutages(st)} />
          </section>
        </div>
        <div className="col-1">
          <section className="card" aria-labelledby="h-cours">
            <div className="card-head"><h2 id="h-cours">En ce moment</h2><span className="muted" style={{ fontSize: 12 }}>{int(st.files_active)} fichier(s)</span></div>
            {!st.active?.length && <div className="muted" style={{ fontSize: 13 }}>{st.phase === "copy" ? "Aucun fichier en cours (attente du planning ou fin de file)." : "Les fichiers apparaîtront ici pendant la copie."}</div>}
            <ul className="activity">
              {st.active?.map((a) => {
                const p = a.total ? (100 * a.done) / a.total : null;
                return (
                  <li key={a.path + a.seconds}>
                    <div className="row1"><span className="p" title={a.path}>{a.path}</span><span className="st">{size(a.size)}</span></div>
                    {p !== null && <Bar value={p} />}
                    <div className="muted">
                      {a.step_label}{p !== null ? ` ${Math.floor(p)} %` : ""}{a.parts_total ? ` · part ${a.parts_done}/${a.parts_total}` : ""} · {dur(a.step_seconds)}
                    </div>
                  </li>
                );
              })}
            </ul>
          </section>
        </div>
      </div>
    </>
  );
}

function RunSummaryCard({ r, title, children }: { r: RunSummary; title: string; children?: ReactNode }) {
  const total = (r.files_done || 0) + (r.files_skipped || 0) + (r.files_failed || 0);
  return (
    <section className="card" aria-label={title}>
      <div className="card-head">
        <h2>{title}</h2>
        <span className="muted" style={{ fontSize: 13 }}>{r.started_at ? `${dateTime(Date.parse(r.started_at) / 1000)} → ${r.finished_at ? clock(Date.parse(r.finished_at) / 1000) : "…"}` : ""}</span>
      </div>
      <div className="kpis">
        <div><div className="muted">Résultat</div><div className="v">{STATUS[r.status]?.label || r.status}</div><div className="s">durée {dur(r.seconds)}</div></div>
        <div><div className="muted">Fichiers traités</div><div className="v">{int(total)}</div><div className="s">{int(r.files_done)} copiés · {int(r.files_skipped)} identiques{r.files_failed ? ` · ${int(r.files_failed)} échecs` : ""}</div></div>
        <div><div className="muted">Envoyé</div><div className="v">{size(r.bytes_sent)}</div><div className="s">{r.bytes_resumed ? `${size(r.bytes_resumed)} repris` : "—"}</div></div>
        <div><div className="muted">Débit moyen</div><div className="v">{r.avg_bps ? speed(r.avg_bps) : "—"}</div><div className="s">{r.peak_bps ? `pic ${speed(r.peak_bps)}` : ""}{r.avg_files_per_sec ? ` · ${perSec(r.avg_files_per_sec)}` : ""}</div></div>
        <div><div className="muted">Scan</div><div className="v">{r.quick_resume ? "aucun" : dur(r.scan_seconds)}</div><div className="s">{r.quick_resume ? "reprise rapide (liste du scan précédent)" : r.scan ? `${int(r.scan.files)} fichiers, ${size(r.scan.bytes)}` : ""}</div></div>
        <div><div className="muted">Copie</div><div className="v">{dur(r.copy_seconds)}</div><div className="s">{r.run_id ? `lancement ${r.run_id}` : ""}</div></div>
        <div><div className="muted">Coupures</div><div className="v">{r.outages?.length ? int(r.outages.length) : "aucune"}</div><div className="s">{r.outages?.length ? `${dur(r.outages.reduce((t, o) => t + ((o.end || o.since) - o.since), 0))} au total` : ""}</div></div>
      </div>
      {children}
      {r.outages?.length ? <OutageList outages={r.outages} /> : null}
    </section>
  );
}

function LastRun({ st }: { st: JobState }) {
  const r = st.result;
  if (!r) {
    return (
      <section className="card">
        <p style={{ margin: 0 }}>Cette tâche n'a jamais été lancée. Conseil : vérifier d'abord la connexion (<Link to={`/profiles/${st.name}/edit`}>profil › Tester</Link>), puis « Simuler » pour connaître le volume, et enfin « Lancer ».</p>
      </section>
    );
  }
  return (
    <>
      <section className="card" aria-label="Cumul">
        <div className="kpis">
          <div><div className="muted">Copiés (tous lancements)</div><div className="v">{fmtCounts(st.counts?.done)}</div></div>
          <div><div className="muted">Identiques sur S3</div><div className="v">{fmtCounts(st.counts?.skipped)}</div></div>
          <div><div className="muted">Restants</div><div className="v">{fmtCounts(st.counts?.pending)}</div></div>
          <div><div className="muted">Dernier lancement</div><div className="v">{st.last_run ? when(st.last_run) : "—"}</div></div>
        </div>
      </section>
      <RunSummaryCard r={r} title="Dernier lancement">
        <ThroughputChart points={r.history || []} phases={r.phases} outages={r.outages} empty={r.copy_seconds ? "Lancement trop court pour une courbe : voir les moyennes ci-dessus." : "Aucune copie pendant ce lancement (simulation, ou rien à copier)."} />
      </RunSummaryCard>
    </>
  );
}

function Settings({ name, profile, st, op }: { name: string; profile: ProfileData; st: JobState; op: boolean }) {
  return (
    <section className="card" aria-labelledby="h-reglages">
      <div className="card-head">
        <h2 id="h-reglages">Réglages</h2>
        {op && !st.running && <Link to={`/profiles/${name}/edit`} style={{ fontSize: 13, fontWeight: 600 }}>Modifier</Link>}
      </div>
      <dl className="grid-2" style={{ margin: 0, fontSize: 13, gap: "12px 16px" }}>
        <div><dt className="muted">Source</dt><dd className="mono" style={{ margin: "2px 0 0", wordBreak: "break-all" }}>{sourceLabel(profile.source)}</dd></div>
        <div><dt className="muted">Destination</dt><dd className="mono" style={{ margin: "2px 0 0", wordBreak: "break-all" }}>{profile.destination.bucket}/{profile.destination.prefix}</dd></div>
        <div><dt className="muted">Vérification</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>{{ none: "aucune", size: "taille", sha256: "SHA-256", download: "relecture complète" }[profile.copy?.verify || "sha256"]}</dd></div>
        <div><dt className="muted">Parallélisme</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>{profile.copy?.workers ?? 8} fichiers × {profile.copy?.part_concurrency ?? 4} parts</dd></div>
        <div><dt className="muted">Planning</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}><Link to={`/profiles/${name}/planning`}>{profile.schedule?.windows?.length || 0} plage(s)</Link></dd></div>
        <div><dt className="muted">Journal</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>{LOG_LEVELS[profile.logs?.level || "normal"]?.label}</dd></div>
        <div><dt className="muted">Coupure source / S3</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>
          {(profile.resilience?.source_unavailable || "wait") === "wait" ? "attendre" : "arrêter"} / {(profile.resilience?.s3_unavailable || "wait") === "wait" ? "attendre" : "arrêter"}
          {" "}<span className="muted" style={{ fontWeight: 400 }}>(au plus {profile.resilience?.max_wait || "24h"})</span></dd></div>
        <div><dt className="muted">Après redémarrage</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>
          {(profile.resilience?.after_restart || "auto") === "auto" ? "reprise automatique" : "reprise manuelle"}
          {(profile.resilience?.quick_resume ?? true) ? ", rapide" : ""}</dd></div>
      </dl>
    </section>
  );
}

function RetryButton({ name, id, onDone }: { name: string; id: number; onDone: () => void }) {
  const toast = useToast();
  return (
    <button className="link-btn" onClick={async () => {
      try {
        await api.post(`/api/jobs/${enc(name)}/files/${id}/retry`);
        toast("Fichier remis dans la file : il sera copié au prochain lancement");
        onDone();
      } catch (e) { toast((e as Error).message, true); }
    }}>Relancer</button>
  );
}

// ---------------------------------------------------------------- fichiers
const FILTERS: [string, string][] = [
  ["done,skipped", "Copiés et identiques"], ["done", "Copiés"], ["skipped", "Identiques"], ["failed", "En échec"],
  ["pending,in_progress", "À copier"], ["excluded,deferred,vanished", "Exclus et reportés"], ["all", "Tous"],
];

function FilesTab({ name, running, op }: { name: string; running: boolean; op: boolean }) {
  const [status, setStatus] = useState("done,skipped");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [order, setOrder] = useState("recent");
  const [rows, setRows] = useState<FileRow[]>([]);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [sheet, setSheet] = useState<number | null>(null);
  const PAGE = 100;

  useEffect(() => { const t = window.setTimeout(() => setQuery(q.trim()), 300); return () => window.clearTimeout(t); }, [q]);

  const load = async (offset: number) => {
    setLoading(true);
    try {
      const r = await api.get<FileRow[]>(`/api/jobs/${enc(name)}/files?status=${status}&order=${order}&q=${enc(query)}&limit=${PAGE + 1}&offset=${offset}`);
      setMore(r.length > PAGE);
      setRows((cur) => (offset ? [...cur, ...r.slice(0, PAGE)] : r.slice(0, PAGE)));
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { load(0); }, [status, order, query]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!running || order !== "recent") return;
    const t = window.setInterval(() => { if (rows.length <= PAGE) load(0); }, 3000);
    return () => window.clearInterval(t);
  }); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <section className="card flush" aria-labelledby="h-files">
      <div className="card-head" style={{ flexDirection: "column", alignItems: "stretch" }}>
        <div style={{ display: "flex", justifyContent: "space-between", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
          <h2 id="h-files">Fichiers et heure de copie</h2>
          <a className="btn small" href={`/api/jobs/${enc(name)}/files.csv?status=${status === "all" ? "" : status}&q=${enc(query)}`}><Icon name="download" />Exporter en CSV</a>
        </div>
        <div className="pills" role="group" aria-label="Filtrer par statut">
          {FILTERS.map(([k, l]) => <button key={k} aria-pressed={status === k} onClick={() => setStatus(k)}>{l}</button>)}
        </div>
        <div className="toolbar">
          <input type="search" placeholder="Rechercher dans les chemins…" aria-label="Rechercher dans les chemins" value={q} onChange={(e) => setQ(e.target.value)} />
          <select aria-label="Trier" value={order} onChange={(e) => setOrder(e.target.value)}>
            <option value="recent">Plus récents d'abord</option>
            <option value="path">Par chemin</option>
            <option value="size">Plus gros d'abord</option>
          </select>
          {running && order === "recent" && <span className="muted" style={{ fontSize: 12 }}>actualisé toutes les 3 s</span>}
        </div>
      </div>
      {!rows.length ? <div className="empty">{loading ? "Chargement…" : "Aucun fichier pour ce filtre."}</div> : (
        <div className="table-wrap">
          <table className="t" style={{ minWidth: 900 }}>
            <thead><tr>
              <th scope="col" style={{ width: "38%" }}>Fichier</th>
              <th scope="col">Taille</th>
              <th scope="col">Modifié le (source)</th>
              <th scope="col">Copié le</th>
              <th scope="col">Durée</th>
              <th scope="col">Débit</th>
              <th scope="col">Statut</th>
            </tr></thead>
            <tbody>
              {rows.map((f) => {
                const s = FILE_STATUS[f.status] || { label: f.status, tone: "gray" };
                return (
                  <tr key={f.id}>
                    <th scope="row" className="mono" style={{ wordBreak: "break-all" }}>
                      <button className="link-btn mono file-link" title="Fiche du fichier : historique, diagnostic, test de lecture" onClick={() => setSheet(f.id)}>{f.path}</button>
                      {f.error && <div style={{ fontFamily: "inherit", color: "var(--bad-ink)", marginTop: 3 }}>{f.error}</div>}
                    </th>
                    <td style={{ whiteSpace: "nowrap" }}>{size(f.size)}</td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 13 }}>{dateTime(f.mtime)}</td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 13 }}>{f.finished ? dateTime(f.finished) : "—"}</td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 13 }}>{f.duration !== null ? dur(f.duration) : "—"}</td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 13 }}>{f.rate ? speed(f.rate) : "—"}</td>
                    <td><span className={`status s-${s.tone}`}><i />{s.label}</span>{f.status === "failed" && op && !running && <div style={{ marginTop: 4 }}><RetryButton name={name} id={f.id} onDone={() => load(0)} /></div>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {more && <div style={{ padding: 14, textAlign: "center" }}><button className="btn small" disabled={loading} onClick={() => load(rows.length)}>Afficher {PAGE} de plus</button></div>}
      {sheet !== null && <FileSheet name={name} id={sheet} running={running} op={op} onClose={() => setSheet(null)} onChanged={() => load(0)} />}
    </section>
  );
}

const EVENT_LABEL: Record<string, string> = {
  failed: "Échec", retry: "Nouvel essai", requeued: "Remis en file (coupure)", ok: "Copié", check: "Test de lecture",
};
const STEP_LABEL: Record<string, string> = {
  start: "préparation", wait: "attente", compare: "comparaison", hash: "empreinte", read: "lecture", send: "envoi",
  assemble: "assemblage", verify: "vérification",
};

function FileSheet({ name, id, running, op, onClose, onChanged }: { name: string; id: number; running: boolean; op: boolean; onClose: () => void; onChanged: () => void }) {
  const toast = useToast();
  const [d, setD] = useState<FileDetail | null>(null);
  const [check, setCheck] = useState<FileCheck | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => api.get<FileDetail>(`/api/jobs/${enc(name)}/files/${id}`).then(setD).catch((e) => toast((e as Error).message, true));
  useEffect(() => { load(); }, [name, id]); // eslint-disable-line react-hooks/exhaustive-deps
  const test = async () => {
    setBusy(true);
    try {
      setCheck(await api.post<FileCheck>(`/api/jobs/${enc(name)}/files/${id}/check`));
      load();
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  const retry = async () => {
    try {
      await api.post(`/api/jobs/${enc(name)}/files/${id}/retry`);
      toast("Fichier remis dans la file : il sera copié au prochain lancement");
      onChanged(); load();
    } catch (e) { toast((e as Error).message, true); }
  };
  const f = d?.file;
  const st = f ? FILE_STATUS[f.status] || { label: f.status, tone: "gray" } : null;
  const diag = check && !check.ok ? check.diagnosis : d?.diagnosis;
  return (
    <Modal wide title="Fiche du fichier" onClose={onClose} footer={<>
      {op && <button className="btn" disabled={busy || !d} onClick={test}>{busy ? "Test en cours…" : f?.source_type === "s3" ? "Tester la lecture de l'objet" : "Tester la lecture"}</button>}
      {op && f?.status === "failed" && !running && <button className="btn" onClick={retry}>Relancer ce fichier</button>}
      <button className="btn primary" onClick={onClose}>Fermer</button>
    </>}>
      {!f ? <div className="muted">Chargement…</div> : (
        <>
          <div className="mono" style={{ wordBreak: "break-all", fontWeight: 600 }}>{f.source_path}</div>
          <div style={{ margin: "6px 0 14px" }}>{st && <span className={`status s-${st.tone}`}><i />{st.label}</span>}{f.error && <span style={{ color: "var(--bad-ink)", marginLeft: 8, fontSize: 13 }}>{f.error}</span>}</div>
          {diag && (
            <div className="banner warn" role="note" style={{ marginBottom: 14, display: "block" }}>
              <strong>{diag.title}</strong>
              <div style={{ marginTop: 4, fontSize: 13 }}>{diag.advice}</div>
            </div>
          )}
          {check && (
            <section aria-label="Test de lecture" style={{ marginBottom: 14 }}>
              <h3 style={{ fontSize: 14, margin: "0 0 6px" }}>Test de lecture {check.ok ? "réussi" : "en échec"}{check.changed ? " · le fichier a changé depuis le scan" : ""}</h3>
              <ul className="probe">
                {check.steps.map((s, i) => (
                  <li key={i} className={s.ok ? "ok" : "fail"}><Icon name={s.ok ? "check" : "x"} />
                    <div><strong>{s.label}</strong>{s.code && <span className="mono muted"> {s.code}</span>}<div className="muted">{s.detail}</div></div></li>
                ))}
              </ul>
            </section>
          )}
          <dl className="grid-2 facts">
            <div><dt>Taille</dt><dd>{size(f.size)}</dd></div>
            <div><dt>Modifié le (source, au scan)</dt><dd>{dateTime(f.mtime)}</dd></div>
            {f.source_type === "files" && <div><dt>Propriétaire · groupe (au scan)</dt><dd className="mono">{f.uid ?? "?"} · {f.gid ?? "?"}</dd></div>}
            {f.source_type === "files" && <div><dt>Droits (au scan)</dt><dd className="mono">{f.mode || "?"}</dd></div>}
            <div><dt>Clé S3 (destination)</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{f.key || "—"}</dd></div>
            <div><dt>{f.status === "done" || f.status === "skipped" ? "Copié le" : "Dernière tentative"}</dt><dd>{f.finished ? dateTime(f.finished) : "—"}{f.duration !== null && (f.status === "done" || f.status === "skipped") ? ` · ${dur(f.duration)}` : ""}</dd></div>
            <div><dt>Échecs</dt><dd>{f.attempts}</dd></div>
            <div><dt>SHA-256</dt><dd className="mono" style={{ wordBreak: "break-all", fontSize: 12 }}>{f.sha256 || "—"}</dd></div>
          </dl>
          <h3 style={{ fontSize: 14, margin: "16px 0 6px" }}>Historique des incidents</h3>
          {!d!.events.length ? <div className="muted" style={{ fontSize: 13 }}>Aucun incident noté pour ce fichier.</div> : (
            <div className="table-wrap">
              <table className="t" style={{ fontSize: 13 }}>
                <thead><tr><th scope="col">Date</th><th scope="col">Lancement</th><th scope="col">Événement</th><th scope="col">Étape</th><th scope="col">Code</th><th scope="col">Détail</th></tr></thead>
                <tbody>
                  {d!.events.slice().reverse().map((e, i) => (
                    <tr key={i}>
                      <td style={{ whiteSpace: "nowrap" }}>{dateTime(e.at)}</td>
                      <td style={{ whiteSpace: "nowrap" }}>{e.run ? runLabel(e.run) : "—"}</td>
                      <td style={{ whiteSpace: "nowrap", fontWeight: 600 }}>{EVENT_LABEL[e.kind] || e.kind}</td>
                      <td>{e.step ? STEP_LABEL[e.step] || e.step : "—"}</td>
                      <td className="mono">{e.code || "—"}</td>
                      <td style={{ wordBreak: "break-word" }}>{e.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </Modal>
  );
}

// ---------------------------------------------------------------- journal d'activité
const runLabel = (id: string) => {
  const m = /^(?:run-)?(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)$/.exec(id);
  return m ? `${m[3]}/${m[2]}/${m[1]} ${m[4]}:${m[5]}:${m[6]}` : id === "server" ? "ancien journal (avant 0.5)" : id;
};

function LogTab({ name, running, level, run, setRun }: { name: string; running: boolean; level: string; run: string; setRun: (r: string) => void }) {
  const [lvl, setLvl] = useState("");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [follow, setFollow] = useState(true);
  const [res, setRes] = useState<LogResult | null>(null);
  const [found, setFound] = useState<LogSearch | null>(null);
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const all = run === "*";
  const view = useRef<HTMLDivElement>(null);
  useEffect(() => { const t = window.setTimeout(() => setQuery(q.trim()), 300); return () => window.clearTimeout(t); }, [q]);

  useEffect(() => {
    let alive = true;
    let timer: number;
    const load = async () => {
      if (all) {
        try {
          const r = await api.get<LogSearch>(`/api/jobs/${enc(name)}/log/search?level=${lvl}&q=${enc(query)}&since=${enc(since)}&until=${enc(until)}&limit=1000`);
          if (alive) { setFound(r); setRes((cur) => cur ? { ...cur, runs: r.runs } : { run: "*", runs: r.runs, lines: [], truncated: false }); }
        } catch { /* affiché au prochain essai */ }
        return;
      }
      try {
        const r = await api.get<LogResult>(`/api/jobs/${enc(name)}/log?run=${enc(run)}&level=${lvl}&q=${enc(query)}&limit=1000`);
        if (!alive) return;
        const el = view.current;
        const atBottom = !el || el.scrollHeight - el.scrollTop - el.clientHeight < 40;
        setRes(r);
        if (atBottom) window.setTimeout(() => { if (view.current) view.current.scrollTop = view.current.scrollHeight; }, 0);
      } catch { /* affiché au prochain essai */ }
      if (alive && running && follow && !run) timer = window.setTimeout(load, 2000);
    };
    load();
    return () => { alive = false; window.clearTimeout(timer); };
  }, [name, run, lvl, query, running, follow, all, since, until]);
  const searchParams = `level=${lvl}&q=${enc(query)}&since=${enc(since)}&until=${enc(until)}`;

  return (
    <section className="card" aria-labelledby="h-log">
      <div className="card-head">
        <h2 id="h-log">Journal d'activité</h2>
        {all ? <a className="btn small" href={`/api/jobs/${enc(name)}/log/search.txt?${searchParams}`}><Icon name="download" />Exporter le résultat</a>
          : res?.run && <a className="btn small" href={`/api/jobs/${enc(name)}/log/download?run=${enc(res.run)}`}><Icon name="download" />Télécharger</a>}
      </div>
      <div className="toolbar">
        <select aria-label="Lancement" value={run} onChange={(e) => setRun(e.target.value)}>
          <option value="">{running ? "Lancement en cours" : "Dernier lancement"}</option>
          <option value="*">Tous les lancements</option>
          {res?.runs.map((r) => <option key={r} value={r}>{runLabel(r)}</option>)}
        </select>
        {all && <label className="inline-label">Du <input type="datetime-local" aria-label="Du" value={since} onChange={(e) => setSince(e.target.value)} /></label>}
        {all && <label className="inline-label">au <input type="datetime-local" aria-label="Au" value={until} onChange={(e) => setUntil(e.target.value)} /></label>}
        <select aria-label="Niveau" value={lvl} onChange={(e) => setLvl(e.target.value)}>
          <option value="">Tous les messages</option>
          <option value="info">Informations et plus</option>
          <option value="warning">Avertissements et erreurs</option>
          <option value="error">Erreurs seulement</option>
        </select>
        <input type="search" placeholder="Rechercher (nom de fichier, erreur…)" aria-label="Rechercher dans le journal" value={q} onChange={(e) => setQ(e.target.value)} />
        {running && !run && !all && <label className="check" style={{ fontSize: 13 }}><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />Suivre en direct</label>}
      </div>
      <div className="hint" style={{ marginTop: -4 }}>
        Niveau enregistré pour cette tâche : <strong>{LOG_LEVELS[level]?.label || level}</strong> ({LOG_LEVELS[level]?.hint}).
        {level !== "files" && level !== "debug" && " Pour une ligne horodatée par fichier, choisir « Détaillé » dans le profil (section 5) ; l'heure de copie de chaque fichier reste de toute façon visible dans l'onglet Fichiers."}
      </div>
      {all ? (
        <>
          <div className="logview" role="log" aria-live="off">
            {!found ? <div className="muted" style={{ padding: "4px 14px" }}>Recherche…</div>
              : !found.lines.length ? <div className="muted" style={{ padding: "4px 14px" }}>Aucune ligne trouvée dans les {found.runs_searched} lancement(s) gardé(s).</div>
              : found.lines.map((l, i) => (
                <div key={i}><span className="lt">{l.t || runLabel(l.run)}</span><span className={`ll lv-${l.level}`}>{l.level}</span><span>{l.msg}</span></div>
              ))}
          </div>
          {found?.truncated && <div className="hint">Les 1 000 lignes les plus récentes sont affichées : « Exporter le résultat » donne toutes les lignes trouvées.</div>}
        </>
      ) : (<>
      <div className="logview" ref={view} role="log" aria-live="off">
        {!res?.lines.length && <div className="muted" style={{ padding: "4px 14px" }}>{res ? (res.runs.length ? "Aucune ligne pour ce filtre." : "Aucun journal : la tâche n'a pas encore été lancée.") : "Chargement…"}</div>}
        {res?.lines.map((l, i) => (
          <div key={i}><span className="lt">{l.t.slice(11) || "        "}</span><span className={`ll lv-${l.level}`}>{l.level}</span><span>{l.msg}</span></div>
        ))}
      </div>
      {res?.truncated && <div className="hint">Seules les 1 000 dernières lignes sont affichées : télécharger le journal pour l'avoir en entier.</div>}
      </>)}
    </section>
  );
}

// ---------------------------------------------------------------- historique des lancements
function RunsTab({ name, running, openLog }: { name: string; running: boolean; openLog: (run: string) => void }) {
  const { data } = usePoll<RunSummary[]>(`/api/jobs/${enc(name)}/runs`, running ? 10000 : 0);
  const [sel, setSel] = useState<string | null>(null);
  const { data: detail } = usePoll<RunSummary>(sel ? `/api/jobs/${enc(name)}/runs/${sel}` : null, 0);
  return (
    <>
      <section className="card flush" aria-labelledby="h-runs">
        <div className="card-head"><h2 id="h-runs">Lancements</h2><span className="muted" style={{ fontSize: 13 }}>du plus récent au plus ancien</span></div>
        {!data?.length ? <div className="empty">{data ? "Aucun lancement terminé pour l'instant." : "Chargement…"}</div> : (
          <div className="table-wrap">
            <table className="t" style={{ minWidth: 900 }}>
              <thead><tr>
                <th scope="col">Début</th><th scope="col">Durée</th><th scope="col">Résultat</th><th scope="col">Copiés</th>
                <th scope="col">Identiques</th><th scope="col">Échecs</th><th scope="col">Envoyé</th><th scope="col">Débit moyen</th><th scope="col"><span className="sr-only">Actions</span></th>
              </tr></thead>
              <tbody>
                {data.map((r) => (
                  <tr key={r.run_id} style={sel === r.run_id ? { background: "#f2f7fd" } : undefined}>
                    <th scope="row" style={{ whiteSpace: "nowrap" }}>{r.started_at ? dateTime(Date.parse(r.started_at) / 1000) : runLabel(r.run_id || "")}</th>
                    <td>{dur(r.seconds)}</td>
                    <td><Status status={r.status} /></td>
                    <td>{int(r.files_done)}</td>
                    <td>{int(r.files_skipped)}</td>
                    <td style={{ color: r.files_failed ? "var(--bad-ink)" : undefined }}>{int(r.files_failed)}</td>
                    <td>{size(r.bytes_sent)}</td>
                    <td>{r.avg_bps ? speed(r.avg_bps) : "—"}</td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      <button className="link-btn" onClick={() => setSel(r.run_id || null)}>Détail</button>
                      {r.has_log && <> · <button className="link-btn" onClick={() => openLog(r.run_id || "")}>Journal</button></>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {sel && detail && (
        <RunSummaryCard r={detail} title={`Lancement du ${detail.started_at ? dateTime(Date.parse(detail.started_at) / 1000) : sel}`}>
          <ThroughputChart points={detail.history || []} phases={detail.phases} outages={detail.outages} empty="Pas de courbe pour ce lancement (simulation, ou rien à copier)." />
        </RunSummaryCard>
      )}
    </>
  );
}

// ---------------------------------------------------------------- destination modifiée
const FIELD: Record<string, string> = { source: "Source", endpoint: "Adresse du S3", bucket: "Bucket", prefix: "Préfixe" };

function TargetDialog({ info, busy, onClose, onChoose }: { info: TargetInfo; busy: boolean; onClose: () => void; onChoose: (c: "reset" | "keep") => void }) {
  const onlyEndpoint = info.changed.length === 1 && info.changed[0] === "endpoint";
  const names = info.changed.map((k) => FIELD[k]?.toLowerCase() || k).join(", ");
  return (
    <Modal wide title="La destination de la tâche a changé" onClose={onClose}
      footer={<button className="btn" onClick={onClose}>Annuler</button>}>
      <p style={{ marginTop: 4 }}>
        Depuis le dernier lancement, {names} {info.changed.length > 1 ? "ont" : "a"} changé dans le profil, alors que <strong>{int(info.copied_files)} fichier(s) ({size(info.copied_bytes)})</strong> ont
        déjà été copiés vers l'ancienne destination. Que faire ?
      </p>
      <table className="diff">
        <thead><tr><th></th><th>Avant</th><th>Maintenant</th></tr></thead>
        <tbody>
          {Object.keys(FIELD).map((k) => (
            <tr key={k} className={info.changed.includes(k) ? "changed" : ""}>
              <th scope="row">{FIELD[k]}</th>
              <td className="mono">{String(info.old[k] ?? "(AWS)")}</td>
              <td className="mono">{String(info.new[k] ?? "(AWS)")}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div style={{ display: "flex", flexDirection: "column", gap: 12, marginTop: 16 }}>
        <div className="option">
          <strong>Repartir de zéro vers la nouvelle destination (recommandé)</strong>
          <p>Le suivi est remis à zéro et la source est rescannée. Les objets déjà présents et identiques à la nouvelle destination sont reconnus et ne sont pas renvoyés ; les autres sont copiés. L'historique est gardé.</p>
          <div><button className="btn primary" disabled={busy} onClick={() => onChoose("reset")}>Repartir de zéro et lancer</button></div>
        </div>
        {onlyEndpoint && (
          <div className="option">
            <strong>Garder le suivi : c'est le même stockage sous une autre adresse</strong>
            <p>Par exemple l'adresse IP remplacée par le nom DNS. Les {int(info.copied_files)} fichiers déjà copiés ne seront pas recopiés. À ne pas choisir s'il s'agit d'un autre stockage : ces fichiers y manqueraient.
              {info.open_uploads > 0 && ` Les ${info.open_uploads} envoi(s) de gros fichiers interrompus seront recommencés.`}</p>
            <div><button className="btn" disabled={busy} onClick={() => onChoose("keep")}>Garder le suivi et lancer</button></div>
          </div>
        )}
      </div>
    </Modal>
  );
}
