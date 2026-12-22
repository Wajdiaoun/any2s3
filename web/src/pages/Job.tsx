import { ChangeEvent, ReactNode, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError, FileCheck, FileDetail, FileRow, FileSearch, JobState, LogResult, LogSearch, Outage, ProfileData, RunSummary, TargetInfo } from "../api";
import { can, useMe } from "../App";
import { RunsCompare, ThroughputChart } from "../components/charts";
import { BottleneckCard, InsightsTab } from "../components/insights";
import { Bar, fmtCounts, Icon, Modal, Status, Tabs, usePoll, useToast } from "../components/ui";
import { ago, clock, count, dateTime, dur, FILE_STATUS, files, int, limit, LOG_LEVELS, num, pct, perSec, size, sourceLabel, speed, STATUS, when } from "../format";
import { LOCALE, t } from "../i18n";

type Tab = "suivi" | "analyse" | "fichiers" | "journal" | "historique";

const enc = encodeURIComponent;

export default function JobPage() {
  const { name = "" } = useParams();
  const me = useMe();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const asked = params.get("vue") as Tab | null;
  const tab: Tab = asked && ["analyse", "fichiers", "journal", "historique"].includes(asked) ? asked : "suivi";
  const setTab = (v: Tab) => setParams(v === "suivi" ? {} : { vue: v });   // l'onglet est dans l'adresse : lien partageable
  const [sheet, setSheet] = useState<number | null>(null);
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

  if (!st) return <div className="muted">{t("Chargement…")}</div>;
  const running = st.running;
  const nFailed = st.counts?.failed?.files || 0;
  const op = can(me, "operator");
  const hasJournal = Object.keys(st.counts || {}).length > 0;
  const quick = !running && !!st.resume?.quick && st.resilience?.quick_resume !== false && (profile?.resilience?.quick_resume ?? true);

  return (
    <>
      <div className="crumbs"><Link to="/">{t("Tableau de bord")}</Link> / <Link to="/profiles">{t("Tâches")}</Link></div>
      <header className="page-head">
        <div style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap" }}>
          <h1>{name}</h1>
          <Status status={st.status} />
          {running && !st.outage && <LiveDot last={st.last_activity} />}
        </div>
        <div className="btn-row">
          {hasJournal && <Link className="btn" to={`/jobs/${name}/rapport`}><Icon name="file" />{t("Rapport")}</Link>}
          {op && <>
            {running && !st.paused && <button className="btn" disabled={busy} onClick={() => act("pause", undefined, t("Pause : les parts en cours se terminent, aucune nouvelle ne démarre"))}>{t("Pause")}</button>}
            {running && st.paused && <button className="btn primary" disabled={busy} onClick={() => act("resume", undefined, t("Reprise"))}>{t("Reprendre")}</button>}
            {running && <button className="btn danger" disabled={busy} onClick={() => window.confirm(t("Arrêter la tâche ? Elle reprendra là où elle s'est arrêtée au prochain lancement.")) && act("stop", undefined, t("Arrêt demandé : fin des parts en cours"))}>{t("Arrêter")}</button>}
            {!running && <button className="btn" disabled={busy} onClick={() => act("start", { dry_run: true }, t("Simulation lancée : scan seul, rien n'est envoyé"))}>{t("Simuler")}</button>}
            {!running && nFailed > 0 && <button className="btn" disabled={busy} onClick={() => act("start", { retry_failed: true }, t("Relance des fichiers en échec"))}>{t("Relancer les échecs ({n})", { n: int(nFailed) })}</button>}
            {!running && quick && <button className="btn" disabled={busy} title={t("Re-parcourir toute la source avant de reprendre (prend en compte les fichiers apparus depuis)")} onClick={() => act("start", { full_scan: true }, t("Lancement avec un scan complet"))}>{t("Reprendre avec un scan complet")}</button>}
            {!running && <button className="btn primary" disabled={busy} onClick={() => act("start", {}, quick ? t("Reprise rapide lancée") : t("Tâche lancée"))}>{quick ? t("Reprendre") : st.status === "never_run" ? t("Lancer") : t("Lancer / reprendre")}</button>}
          </>}
        </div>
      </header>

      {running && st.outage && <OutageBanner o={st.outage} />}
      {!running && st.interrupted_by_restart && (
        <div className="banner warn" role="status">
          <Icon name="warn" color="var(--warn)" />
          <span style={{ flex: "1 1 300px" }}>
            {t("Copie interrompue par un arrêt, un redémarrage ou un plantage du serveur any2s3 (lancement du {date}). Reprise manuelle (réglage du profil) : « {button} » la fait repartir de là où elle s'était arrêtée, sans renvoyer ce qui est déjà copié", { date: dateTime(st.interrupted_by_restart), button: quick ? t("Reprendre") : t("Lancer / reprendre") })}{quick && st.resume?.left ? t(" ; {files} restant(s), sans re-parcourir la source", { files: files(st.resume.left) }) : ""}.
          </span>
        </div>
      )}
      {(st.error || st.result?.error) && !running && !st.interrupted_by_restart && <div className="banner bad" role="alert"><Icon name="warn" color="var(--bad)" /><span style={{ flex: "1 1 300px" }}>{st.error || st.result?.error}</span></div>}
      {!running && (st.counts?.deferred?.files || 0) > 0 && (
        <div className="banner warn" role="status">
          {t("{files} modifié(s) trop récemment (réglage « Ignorer les fichiers modifiés depuis moins de ») : copiés à un prochain lancement.", { files: files(st.counts.deferred.files) })}
        </div>
      )}
      {!running && (st.counts?.excluded?.files || 0) > 0 && (
        <div className="banner warn" role="status">
          {t("{n} élément(s) non copiables ignorés (liens, fichiers spéciaux, noms invalides) : liste dans l'onglet Fichiers, filtre « Exclus et reportés ».", { n: int(st.counts.excluded.files) })}
        </div>
      )}

      <Tabs<Tab> label={t("Vues de la tâche")} value={tab} onChange={setTab}
        tabs={[["suivi", t("Suivi")], ["analyse", t("Analyse")], ["fichiers", t("Fichiers")], ["journal", t("Journal d'activité")], ["historique", t("Historique")]]} />

      {tab === "suivi" && (
        <>
          {running ? <LiveView st={st} s3src={profile?.source?.type === "s3"} /> : <LastRun st={st} />}
          <div className="row">
            <div className="col-2">
              <section className="card flush" aria-labelledby="h-echecs">
                <div className="card-head"><h2 id="h-echecs">{t("Fichiers en échec ({n})", { n: int(nFailed) })}</h2></div>
                {!failed?.length ? <div className="empty">{t("Aucun fichier en échec.")}</div> : (
                  <div className="table-wrap">
                    <table className="t" style={{ minWidth: 620 }}>
                      <thead><tr>
                        <th scope="col" style={{ width: "42%" }}>{t("Fichier")}</th>
                        <th scope="col" style={{ width: "40%" }}>{t("Cause")}</th>
                        <th scope="col" style={{ width: "8%" }}>{t("Essais")}</th>
                        <th scope="col" style={{ width: "10%" }}><span className="sr-only">{t("Action")}</span></th>
                      </tr></thead>
                      <tbody>
                        {failed.map((f) => (
                          <tr key={f.id}>
                            <th scope="row" className="mono" style={{ wordBreak: "break-all" }}>{f.path}</th>
                            <td style={{ fontSize: 13 }}>{f.error}<div className="muted" style={{ fontSize: 12 }}>{f.finished ? t("le {dateTime}", { dateTime: dateTime(f.finished) }) : ""}</div></td>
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
                  <h2 id="h-reset">{t("Repartir de zéro")}</h2>
                  <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                    {t("Oublie l'état de chaque fichier. Au prochain lancement, tout est rescanné ; les objets déjà identiques sur S3 sont reconnus et ne sont pas renvoyés. L'historique et les journaux sont gardés.")}
                  </p>
                  <div><button className="btn small danger" disabled={busy} onClick={() => window.confirm(t("Réinitialiser le suivi de cette tâche ?")) && act("reset", undefined, t("Suivi réinitialisé"))}>{t("Réinitialiser le suivi")}</button></div>
                </section>
              )}
            </div>
          </div>
        </>
      )}
      {tab === "analyse" && <InsightsTab name={name} running={running} bottleneck={running ? st.bottleneck : st.result?.bottleneck} openFile={setSheet} />}
      {sheet !== null && <FileSheet name={name} id={sheet} op={op} running={running} onClose={() => setSheet(null)} onChanged={reloadFailed} />}
      {tab === "fichiers" && <FilesTab name={name} running={running} op={op} />}
      {tab === "journal" && <LogTab name={name} running={running} level={st.log_level || profile?.logs?.level || "normal"} run={logRun} setRun={setLogRun} />}
      {tab === "historique" && <RunsTab name={name} running={running} initial={params.get("lancement")} openLog={(r) => { setLogRun(r); setTab("journal"); }} />}

      {target && (
        <TargetDialog info={target.info} busy={busy} onClose={() => setTarget(null)}
          onChoose={(choice) => act("start", { ...target.body, on_target_change: choice }, choice === "reset" ? t("Suivi remis à zéro : lancement vers la nouvelle destination") : t("Suivi conservé : lancement"))} />
      )}
    </>
  );
}

// ---------------------------------------------------------------- coupures
function OutageBanner({ o }: { o: NonNullable<JobState["outage"]> }) {
  const [, tick] = useState(0);
  useEffect(() => { const t = window.setInterval(() => tick((x) => x + 1), 1000); return () => window.clearInterval(t); }, []);
  const now = Date.now() / 1000;
  const label = o.kind === "s3" ? t("Le stockage S3") : t("La source");
  return (
    <div className="banner warn" role="alert">
      <span className="spinner" aria-hidden="true" />
      <span style={{ flex: "1 1 300px" }}>
        <strong>{t("{who} ne répond plus depuis {d}", { who: label, d: dur(now - o.since) })}</strong> : {o.reason}.<br />
        {t("Copie suspendue : rien n'est compté en échec, elle reprendra seule dès son retour.")}{" "}
        {o.checks ? t("Vérification n° {n} dans {d}", { n: o.checks + 1, d: dur(Math.max(0, o.next_check - now)) }) : t("Prochaine vérification dans {d}", { d: dur(Math.max(0, o.next_check - now)) })}
        {o.give_up_at ? t(" ; abandon le {dateTime} (la tâche restera reprenable)", { dateTime: dateTime(o.give_up_at) }) : t(" ; attente sans limite")}.
      </span>
    </div>
  );
}

function OutageList({ outages }: { outages: Outage[] }) {
  if (!outages.length) return null;
  return (
    <div style={{ fontSize: 13 }}>
      <div className="muted" style={{ marginBottom: 4 }}>{t("Coupures pendant ce lancement")}</div>
      <ul style={{ margin: 0, paddingLeft: 18 }}>
        {outages.map((o) => (
          <li key={o.since}>
            {o.kind === "s3" ? "S3" : t("Source")} : {clock(o.since)} → {o.end ? clock(o.end) : "…"} ({dur((o.end || Date.now() / 1000) - o.since)})
            {o.stopped ? t(" — tâche arrêtée") : t(" — reprise automatique")} · <span className="muted">{o.reason}</span>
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
    <span className={stale ? "live stale" : "live"} title={t("Dernier signe d'activité de la copie")}>
      <i />{stale ? t("aucune activité {ago}", { ago: ago(last) }) : t("active · {ago}", { ago: ago(last) })}
    </span>
  );
}

const FLOW = ["connect", "scan", "copy", "done"];
const FLOW_LABEL: Record<string, string> = { connect: t("Connexion"), scan: t("Scan de la source"), copy: t("Copie"), done: t("Terminé") };

function Stepper({ st }: { st: JobState }) {
  const phases = st.phases || [];
  const norm = (p: string) => (p === "prepare" ? "scan" : p === "finishing" ? "copy" : p === "init" || p === "upgrade" ? "connect" : p);
  const nowIdx = FLOW.indexOf(norm(st.phase || "init"));
  const spent = (key: string) => phases.filter((p) => norm(p.phase) === key).reduce((s, p) => s + ((p.end || Date.now() / 1000) - p.start), 0);
  return (
    <div className="stepper" aria-label={t("Étapes de la tâche")}>
      {FLOW.slice(0, 3).map((k, i) => (
        <div key={k} className={i < nowIdx ? "past" : i === nowIdx ? "now" : ""} aria-current={i === nowIdx ? "step" : undefined}>
          <strong>{FLOW_LABEL[k]}</strong>
          {k === "scan" && st.quick_resume ? t("reprise rapide, sans scan") : i <= nowIdx ? dur(spent(k)) : t("à venir")}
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
      return st.quick_resume ? t("Reprise rapide : la liste du dernier scan complet est reprise, sans re-parcourir la source…") : t("Connexion au S3 et vérification des identifiants…");
    case "scan":
      return sc ? (
        <>{s3src ? t("Liste du bucket source") : t("Parcours de la source")} :{" "}
          <strong>{s3src ? count(sc.files, t("objet"), t("objets")) : files(sc.files)} ({size(sc.bytes)})</strong>{" "}
          {t("trouvés dans {where}", { where: s3src ? count(sc.dirs, t("dossier"), t("dossiers")) : count(sc.dirs, t("répertoire"), t("répertoires")) })}
          {sc.seconds > 1 ? ` · ${t("{n} trouvés/s", { n: num(sc.files / sc.seconds) })}` : ""}
          {sc.excluded ? t(" · {n} exclus", { n: int(sc.excluded) }) : ""}{sc.deferred ? t(" · {n} reportés (trop récents)", { n: int(sc.deferred) }) : ""}
          {sc.current && <div className="mono muted" style={{ marginTop: 4, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{t("dans {path}", { path: sc.current })}</div>}
        </>
      ) : t("Démarrage du parcours de la source…");
    case "prepare":
      return t("Nettoyage des envois interrompus lors du lancement précédent…");
    case "finishing":
      return t("Fin des envois en cours et écriture du rapport…");
    case "copy": {
      if (st.paused) return t("En pause (demandée) : les parts en cours se terminent, aucune nouvelle ne démarre.");
      if (st.rate_limit === 0) return t("Pause planifiée : la copie reprendra à la prochaine plage autorisée (voir le planning).");
      const finished = (st.files_done || 0) + (st.files_skipped || 0) + (st.files_failed || 0);
      const queued = Math.max(0, (st.total_files || 0) - finished - (st.files_active || 0));
      if (!st.total_files) return t("Rien à copier : tous les fichiers sont déjà à jour sur S3.");
      return <>{t("{active} en cours · {queued} en file d'attente", { active: files(st.files_active), queued: int(queued) })}{st.rate_limit ? t(" · débit plafonné à {speed}", { speed: speed(st.rate_limit) }) : ""}</>;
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
      <section className="card" aria-label={t("Progression")}>
        <Stepper st={st} />
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", justifyContent: "space-between", gap: 12 }}>
          <div style={{ fontSize: 38, fontWeight: 700, letterSpacing: -0.5 }}>
            {copying ? `${p100.toLocaleString(LOCALE, { maximumFractionDigits: 1 })} %` : st.phase === "scan" ? files(st.scan?.files) : "…"}
          </div>
          <div style={{ textAlign: "right" }}>
            <div className="muted" style={{ fontSize: 13 }}>{t("Fin estimée, plages horaires comprises")}</div>
            <div style={{ fontSize: 20, fontWeight: 700 }}>{st.paused ? t("en pause") : copying && st.eta ? when(st.eta) : copying ? t("calcul…") : t("après le scan")}</div>
          </div>
        </div>
        <Bar value={copying ? p100 : 0} big />
        <div role="status" style={{ fontSize: 14 }}>{whatNow(st, s3src)}</div>
        {copying && (
          <div className="kpis">
            <div><div className="muted">{t("Volume")}</div><div className="v">{size(st.progress_bytes)} / {size(st.total_bytes)}</div><div className="s">{t("reste {size}", { size: size(Math.max(0, (st.total_bytes || 0) - (st.progress_bytes || 0))) })}</div></div>
            <div><div className="muted">{t("Fichiers")}</div><div className="v">{int(finished)} / {int(st.total_files)}</div><div className="s">{t("{n} déjà identiques", { n: int(st.files_skipped) })}{st.files_failed ? t(" · {n} en échec", { n: int(st.files_failed) }) : ""}</div></div>
            <div><div className="muted">{t("Débit actuel")}</div><div className="v">{speed(st.throughput)}</div><div className="s">{t("plafond {speed}", { speed: limit(st.rate_limit) })}</div></div>
            <div><div className="muted">{t("Débit moyen")}</div><div className="v">{speed(st.throughput_avg)}</div><div className="s">{t("pic {speed}", { speed: speed(st.throughput_peak) })}</div></div>
            <div><div className="muted">{t("Fichiers par seconde")}</div><div className="v">{num(st.files_rate || 0, (st.files_rate || 0) < 10 ? 1 : 0)}</div><div className="s">{t("moyenne {rate}", { rate: perSec(st.files_rate_avg) })}</div></div>
            <div><div className="muted">{t("Durée")}</div><div className="v">{dur(elapsed)}</div><div className="s">{t("dont copie {d}", { d: dur(st.copy_seconds) })}</div></div>
            <div><div className="muted">{t("Envoyé sur le réseau")}</div><div className="v">{size(st.bytes_sent)}</div><div className="s">{st.bytes_resumed ? t("{size} repris d'un lancement précédent", { size: size(st.bytes_resumed) }) : t("aucune reprise")}</div></div>
            <div><div className="muted">{t("Démarrée")}</div><div className="v">{clock(st.started_at, false)}</div><div className="s">{st.run_id ? t("lancement {run_id}", { run_id: st.run_id }) : ""}</div></div>
          </div>
        )}
      </section>
      <div className="row">
        <div className="col-2">
          <section className="card" aria-labelledby="h-debit">
            <div className="card-head">
              <h2 id="h-debit">{t("Débit en direct")}</h2>
              <div className="legend"><span><i style={{ background: "#9EC5EE", borderColor: "#0B5CAD" }} />{t("libre")}</span><span><i style={{ background: "#F5C26B", borderColor: "#C77700" }} />{t("bridé")}</span><span><i style={{ borderStyle: "dashed", borderColor: "#C77700" }} />{t("plafond")}</span></div>
            </div>
            <ThroughputChart name={`${st.name}-${st.run_id}`} points={st.history || []} phases={st.phases} outages={liveOutages(st)} empty={st.phase === "scan" ? t("Le scan de la source est en cours : la courbe démarre avec la copie.") : undefined} />
            <OutageList outages={liveOutages(st)} />
          </section>
          {copying && <BottleneckCard b={st.bottleneck} />}
        </div>
        <div className="col-1">
          <section className="card" aria-labelledby="h-cours">
            <div className="card-head"><h2 id="h-cours">{t("En ce moment")}</h2><span className="muted" style={{ fontSize: 12 }}>{files(st.files_active)}</span></div>
            {!st.active?.length && <div className="muted" style={{ fontSize: 13 }}>{st.phase === "copy" ? t("Aucun fichier en cours (attente du planning ou fin de file).") : t("Les fichiers apparaîtront ici pendant la copie.")}</div>}
            <ul className="activity">
              {st.active?.map((a) => {
                const p = a.total ? (100 * a.done) / a.total : null;
                return (
                  <li key={a.path + a.seconds}>
                    <div className="row1"><span className="p" title={a.path}>{a.path}</span><span className="st">{size(a.size)}</span></div>
                    {p !== null && <Bar value={p} />}
                    <div className="muted">
                      {a.step_label}{p !== null ? ` ${Math.floor(p)} %` : ""}{a.parts_total ? t(" · part {parts_done}/{parts_total}", { parts_done: a.parts_done, parts_total: a.parts_total }) : ""} · {dur(a.step_seconds)}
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
        <div><div className="muted">{t("Résultat")}</div><div className="v">{STATUS[r.status]?.label || r.status}</div><div className="s">{t("durée {d}", { d: dur(r.seconds) })}</div></div>
        <div><div className="muted">{t("Fichiers traités")}</div><div className="v">{int(total)}</div><div className="s">{t("{done} copiés · {same} identiques", { done: int(r.files_done), same: int(r.files_skipped) })}{r.files_failed ? t(" · {n} en échec", { n: int(r.files_failed) }) : ""}</div></div>
        <div><div className="muted">{t("Envoyé")}</div><div className="v">{size(r.bytes_sent)}</div><div className="s">{r.bytes_resumed ? t("{size} repris", { size: size(r.bytes_resumed) }) : "—"}</div></div>
        <div><div className="muted">{t("Débit moyen")}</div><div className="v">{r.avg_bps ? speed(r.avg_bps) : "—"}</div><div className="s">{r.peak_bps ? t("pic {speed}", { speed: speed(r.peak_bps) }) : ""}{r.avg_files_per_sec ? ` · ${perSec(r.avg_files_per_sec)}` : ""}</div></div>
        <div><div className="muted">{t("Scan")}</div><div className="v">{r.quick_resume ? t("aucun") : dur(r.scan_seconds)}</div><div className="s">{r.quick_resume ? t("reprise rapide (liste du scan précédent)") : r.scan ? `${files(r.scan.files)}, ${size(r.scan.bytes)}` : ""}</div></div>
        <div><div className="muted">{t("Copie")}</div><div className="v">{dur(r.copy_seconds)}</div><div className="s">{r.run_id ? t("lancement {run_id}", { run_id: r.run_id }) : ""}</div></div>
        <div><div className="muted">{t("Coupures")}</div><div className="v">{r.outages?.length ? int(r.outages.length) : t("aucune")}</div><div className="s">{r.outages?.length ? t("{dur} au total", { dur: dur(r.outages.reduce((t, o) => t + ((o.end || o.since) - o.since), 0)) }) : ""}</div></div>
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
        <p style={{ margin: 0 }}>{t("Cette tâche n'a jamais été lancée.")}{" "}{t("Conseil : vérifier d'abord la connexion")} (<Link to={`/profiles/${st.name}/edit`}>{t("profil › Tester")}</Link>){t(", puis « Simuler » pour connaître le volume, et enfin « Lancer ».")}</p>
      </section>
    );
  }
  return (
    <>
      <section className="card" aria-label={t("Cumul")}>
        <div className="kpis">
          <div><div className="muted">{t("Copiés (tous lancements)")}</div><div className="v">{fmtCounts(st.counts?.done)}</div></div>
          <div><div className="muted">{t("Identiques sur S3")}</div><div className="v">{fmtCounts(st.counts?.skipped)}</div></div>
          <div><div className="muted">{t("Restants")}</div><div className="v">{fmtCounts(st.counts?.pending, st.counts?.in_progress)}</div></div>
          <div><div className="muted">{t("Dernier lancement")}</div><div className="v">{st.last_run ? when(st.last_run) : "—"}</div></div>
        </div>
      </section>
      <RunSummaryCard r={r} title={t("Dernier lancement")}>
        <ThroughputChart name={`${st.name}-${r.run_id}`} points={r.history || []} phases={r.phases} outages={r.outages} empty={r.copy_seconds ? t("Lancement trop court pour une courbe : voir les moyennes ci-dessus.") : t("Aucune copie pendant ce lancement (simulation, ou rien à copier).")} />
      </RunSummaryCard>
    </>
  );
}

function Settings({ name, profile, st, op }: { name: string; profile: ProfileData; st: JobState; op: boolean }) {
  return (
    <section className="card" aria-labelledby="h-reglages">
      <div className="card-head">
        <h2 id="h-reglages">{t("Réglages")}</h2>
        {op && !st.running && <Link to={`/profiles/${name}/edit`} style={{ fontSize: 13, fontWeight: 600 }}>{t("Modifier")}</Link>}
      </div>
      <dl className="grid-2" style={{ margin: 0, fontSize: 13, gap: "12px 16px" }}>
        <div><dt className="muted">{t("Source")}</dt><dd className="mono" style={{ margin: "2px 0 0", wordBreak: "break-all" }}>{sourceLabel(profile.source)}</dd></div>
        <div><dt className="muted">{t("Destination")}</dt><dd className="mono" style={{ margin: "2px 0 0", wordBreak: "break-all" }}>{profile.destination.bucket}/{profile.destination.prefix}</dd></div>
        <div><dt className="muted">{t("Vérification")}</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>{{ none: t("aucune"), size: t("taille"), sha256: "SHA-256", download: t("relecture complète") }[profile.copy?.verify || "sha256"]}</dd></div>
        <div><dt className="muted">{t("Parallélisme")}</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>{files(profile.copy?.workers ?? 8)} × {count(profile.copy?.part_concurrency ?? 4, t("part"), t("parts"))}</dd></div>
        <div><dt className="muted">{t("Planning")}</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}><Link to={`/profiles/${name}/planning`}>{count(profile.schedule?.windows?.length || 0, t("plage"), t("plages"))}</Link></dd></div>
        <div><dt className="muted">{t("Journal")}</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>{LOG_LEVELS[profile.logs?.level || "normal"]?.label}</dd></div>
        <div><dt className="muted">{t("Coupure source / S3")}</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>
          {(profile.resilience?.source_unavailable || "wait") === "wait" ? t("attendre") : t("arrêter")} / {(profile.resilience?.s3_unavailable || "wait") === "wait" ? t("attendre") : t("arrêter")}
          {" "}<span className="muted" style={{ fontWeight: 400 }}>{t("(au plus {d})", { d: profile.resilience?.max_wait || "24h" })}</span></dd></div>
        <div><dt className="muted">{t("Après redémarrage")}</dt><dd style={{ margin: "2px 0 0", fontWeight: 600 }}>
          {(profile.resilience?.after_restart || "auto") === "auto" ? t("reprise automatique") : t("reprise manuelle")}
          {(profile.resilience?.quick_resume ?? true) ? t(", rapide") : ""}</dd></div>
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
        toast(t("Fichier remis dans la file : il sera copié au prochain lancement"));
        onDone();
      } catch (e) { toast((e as Error).message, true); }
    }}>{t("Relancer")}</button>
  );
}

// ---------------------------------------------------------------- fichiers
const FILTERS: [string, string][] = [
  ["done,skipped", t("Copiés et identiques")], ["done", t("Copiés")], ["skipped", t("Identiques")], ["failed", t("En échec")],
  ["pending,in_progress", t("À copier")], ["excluded,deferred,vanished", t("Exclus et reportés")], ["all", t("Tous")],
];

function FilesTab({ name, running, op }: { name: string; running: boolean; op: boolean }) {
  const [status, setStatus] = useState("done,skipped");
  const [text, setText] = useState({ q: "", folder: "", since: "", until: "" });
  const [f, setF] = useState(text);
  const [order, setOrder] = useState("recent");
  const [rows, setRows] = useState<FileRow[]>([]);
  const [res, setRes] = useState<Omit<FileSearch, "rows"> | null>(null);
  const [loading, setLoading] = useState(false);
  const [problem, setProblem] = useState("");
  const [sheet, setSheet] = useState<number | null>(null);
  const PAGE = 100;
  const turn = useRef(0);   // seule la dernière recherche demandée s'affiche
  const put = (k: keyof typeof text) => (e: ChangeEvent<HTMLInputElement>) => setText((cur) => ({ ...cur, [k]: e.target.value }));

  useEffect(() => {
    const next = { ...text, q: text.q.trim(), folder: text.folder.trim() };
    const timer = window.setTimeout(() => setF((cur) => (JSON.stringify(cur) === JSON.stringify(next) ? cur : next)), 300);
    return () => window.clearTimeout(timer);
  }, [text]);

  const params = `status=${status === "all" ? "" : status}&q=${enc(f.q)}&folder=${enc(f.folder)}&since=${enc(f.since)}&until=${enc(f.until)}`;
  const searching = !!(f.q || f.folder || f.since || f.until);
  const load = async (after?: number) => {
    const mine = ++turn.current;
    setLoading(true);
    try {
      const r = await api.get<FileSearch>(`/api/jobs/${enc(name)}/files/search?${params}&order=${order}&limit=${PAGE}${after ? `&after=${after}` : ""}`);
      if (mine !== turn.current) return;
      setProblem("");
      setRes(r);
      setRows((cur) => (after ? [...cur, ...r.rows] : r.rows));
    } catch (e) {
      if (mine === turn.current) setProblem((e as Error).message);
    } finally {
      if (mine === turn.current) setLoading(false);
    }
  };
  useEffect(() => { load(); }, [params, order]); // eslint-disable-line react-hooks/exhaustive-deps
  const live = running && order === "recent" && !searching;
  useEffect(() => {
    if (!live) return;
    const t = window.setInterval(() => { if (rows.length <= PAGE && !loading) load(); }, 3000);
    return () => window.clearInterval(t);
  }); // eslint-disable-line react-hooks/exhaustive-deps

  const idx = res?.index;
  return (
    <section className="card flush" aria-labelledby="h-files">
      <div className="card-head" style={{ flexDirection: "column", alignItems: "stretch" }}>
        <div style={{ display: "flex", justifyContent: "space-between", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
          <h2 id="h-files">{t("Fichiers et heure de copie")}</h2>
          <a className="btn small" href={`/api/jobs/${enc(name)}/files.csv?${params}`}><Icon name="download" />{t("Exporter en CSV")}</a>
        </div>
        <input type="search" className="file-search" autoComplete="off" placeholder={t("Rechercher un fichier : nom, morceau de chemin ou chemin complet")} aria-label={t("Rechercher dans les chemins")} value={text.q} onChange={put("q")} />
        <div className="pills" role="group" aria-label={t("Filtrer par statut")}>
          {FILTERS.map(([k, l]) => <button key={k} aria-pressed={status === k} onClick={() => setStatus(k)}>{l}</button>)}
        </div>
        <div className="toolbar">
          <input placeholder={t("Répertoire")} aria-label={t("Limiter à un répertoire")} value={text.folder} onChange={put("folder")} />
          <label className="inline-label">{t("Copié du")} <input type="datetime-local" aria-label={t("Copié à partir du")} value={text.since} onChange={put("since")} /></label>
          <label className="inline-label">{t("au")} <input type="datetime-local" aria-label={t("Copié jusqu'au")} value={text.until} onChange={put("until")} /></label>
          <select aria-label={t("Trier")} value={order} onChange={(e) => setOrder(e.target.value)}>
            <option value="recent">{t("Plus récents d'abord")}</option>
            <option value="path">{t("Par chemin")}</option>
            <option value="size">{t("Plus gros d'abord")}</option>
          </select>
          {(searching || text.q || text.folder) && <button className="link-btn" onClick={() => setText({ q: "", folder: "", since: "", until: "" })}>{t("Effacer les filtres")}</button>}
        </div>
        <div className="muted" role="status" style={{ fontSize: 13 }}>
          {loading && !rows.length ? t("Recherche…")
            : searching && res && !res.partial ? (res.found !== null ? count(res.found, t("fichier trouvé"), t("fichiers trouvés")) : res.more ? t("Plus de {n} fichiers trouvés : préciser la recherche, ou tout exporter en CSV", { n: rows.length }) : count(rows.length, t("fichier trouvé"), t("fichiers trouvés")))
            : live ? t("actualisé toutes les 3 s") : ""}
          {idx?.converting ? <div>{t("Suivi en cours de conversion pour la recherche rapide : les réponses sont plus lentes en attendant.")}</div>
            : idx && (idx.state === "building" || idx.state === "waiting") ? <div>{t("Index de recherche en construction ({pct} %) : la recherche marche déjà, plus lentement.", { pct: num(idx.percent) })}</div>
            : idx?.state === "disk" ? <div>{t("Index de recherche non construit : pas assez de place sur le disque du serveur. La recherche marche, plus lentement.")}</div>
            : idx?.state === "off" && searching ? <div>{t("Index de recherche désactivé dans le profil (section 5) : la recherche est plus lente.")}</div> : null}
        </div>
        {problem && <div className="banner bad" role="alert">{problem}</div>}
        {res?.partial && <div className="banner warn" role="note">{t("Recherche arrêtée au bout du temps accordé : il peut manquer des fichiers. Saisir un texte plus long, un répertoire ou une période, ou exporter en CSV (toujours complet).")}</div>}
      </div>
      {!rows.length ? <div className="empty">{loading ? t("Chargement…") : t("Aucun fichier pour ce filtre.")}</div> : (
        <div className="table-wrap">
          <table className="t" style={{ minWidth: 900 }}>
            <thead><tr>
              <th scope="col" style={{ width: "38%" }}>{t("Fichier")}</th>
              <th scope="col">{t("Taille")}</th>
              <th scope="col">{t("Modifié le (source)")}</th>
              <th scope="col">{t("Copié le")}</th>
              <th scope="col">{t("Durée")}</th>
              <th scope="col">{t("Débit")}</th>
              <th scope="col">{t("Statut")}</th>
            </tr></thead>
            <tbody>
              {rows.map((f) => {
                const s = FILE_STATUS[f.status] || { label: f.status, tone: "gray" };
                return (
                  <tr key={f.id}>
                    <th scope="row" className="mono" style={{ wordBreak: "break-all" }}>
                      <button className="link-btn mono file-link" title={t("Fiche du fichier : historique, diagnostic, test de lecture")} onClick={() => setSheet(f.id)}>{f.path}</button>
                      {f.error && <div style={{ fontFamily: "inherit", color: "var(--bad-ink)", marginTop: 3 }}>{f.error}</div>}
                    </th>
                    <td style={{ whiteSpace: "nowrap" }}>{size(f.size)}</td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 13 }}>{dateTime(f.mtime)}</td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 13 }}>{f.finished ? dateTime(f.finished) : "—"}</td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 13 }}>{f.duration !== null ? dur(f.duration) : "—"}</td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 13 }}>{f.rate ? speed(f.rate) : "—"}</td>
                    <td><span className={`status s-${s.tone}`}><i />{s.label}</span>{f.status === "failed" && op && !running && <div style={{ marginTop: 4 }}><RetryButton name={name} id={f.id} onDone={() => load()} /></div>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {res?.more && !!rows.length && <div style={{ padding: 14, textAlign: "center" }}><button className="btn small" disabled={loading} onClick={() => load(rows[rows.length - 1].id)}>{t("Afficher {n} de plus", { n: PAGE })}</button></div>}
      {sheet !== null && <FileSheet name={name} id={sheet} running={running} op={op} onClose={() => setSheet(null)} onChanged={() => load()} />}
    </section>
  );
}

const EVENT_LABEL: Record<string, string> = {
  failed: t("Échec"), retry: t("Nouvel essai"), requeued: t("Remis en file (coupure)"), ok: t("Copié"), check: t("Test de lecture"),
};
const STEP_LABEL: Record<string, string> = {
  start: t("préparation"), wait: t("attente"), compare: t("comparaison"), hash: t("empreinte"), read: t("lecture"), send: t("envoi"),
  assemble: t("assemblage"), verify: t("vérification"),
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
      toast(t("Fichier remis dans la file : il sera copié au prochain lancement"));
      onChanged(); load();
    } catch (e) { toast((e as Error).message, true); }
  };
  const f = d?.file;
  const st = f ? FILE_STATUS[f.status] || { label: f.status, tone: "gray" } : null;
  const diag = check && !check.ok ? check.diagnosis : d?.diagnosis;
  return (
    <Modal wide title={t("Fiche du fichier")} onClose={onClose} footer={<>
      {op && <button className="btn" disabled={busy || !d} onClick={test}>{busy ? t("Test en cours…") : f?.source_type === "s3" ? t("Tester la lecture de l'objet") : t("Tester la lecture")}</button>}
      {op && f?.status === "failed" && !running && <button className="btn" onClick={retry}>{t("Relancer ce fichier")}</button>}
      <button className="btn primary" onClick={onClose}>{t("Fermer")}</button>
    </>}>
      {!f ? <div className="muted">{t("Chargement…")}</div> : (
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
            <section aria-label={t("Test de lecture")} style={{ marginBottom: 14 }}>
              <h3 style={{ fontSize: 14, margin: "0 0 6px" }}>{check.ok ? t("Test de lecture réussi") : t("Test de lecture en échec")}{check.changed ? t(" · le fichier a changé depuis le scan") : ""}</h3>
              <ul className="probe">
                {check.steps.map((s, i) => (
                  <li key={i} className={s.ok ? "ok" : "fail"}><Icon name={s.ok ? "check" : "x"} />
                    <div><strong>{s.label}</strong>{s.code && <span className="mono muted"> {s.code}</span>}<div className="muted">{s.detail}</div></div></li>
                ))}
              </ul>
            </section>
          )}
          <dl className="grid-2 facts">
            <div><dt>{t("Taille")}</dt><dd>{size(f.size)}</dd></div>
            <div><dt>{t("Modifié le (source, au scan)")}</dt><dd>{dateTime(f.mtime)}</dd></div>
            {f.source_type === "files" && <div><dt>{t("Propriétaire · groupe (au scan)")}</dt><dd className="mono">{f.uid ?? "?"} · {f.gid ?? "?"}</dd></div>}
            {f.source_type === "files" && <div><dt>{t("Droits (au scan)")}</dt><dd className="mono">{f.mode || "?"}</dd></div>}
            <div><dt>{t("Clé S3 (destination)")}</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{f.key || "—"}</dd></div>
            <div><dt>{f.status === "done" || f.status === "skipped" ? t("Copié le") : t("Dernière tentative")}</dt><dd>{f.finished ? dateTime(f.finished) : "—"}{f.duration !== null && (f.status === "done" || f.status === "skipped") ? ` · ${dur(f.duration)}` : ""}</dd></div>
            <div><dt>{t("Échecs")}</dt><dd>{f.attempts}</dd></div>
            <div><dt>SHA-256</dt><dd className="mono" style={{ wordBreak: "break-all", fontSize: 12 }}>{f.sha256 || "—"}</dd></div>
          </dl>
          <h3 style={{ fontSize: 14, margin: "16px 0 6px" }}>{t("Historique des incidents")}</h3>
          {!d!.events.length ? <div className="muted" style={{ fontSize: 13 }}>{t("Aucun incident noté pour ce fichier.")}</div> : (
            <div className="table-wrap">
              <table className="t" style={{ fontSize: 13 }}>
                <thead><tr><th scope="col">{t("Date")}</th><th scope="col">{t("Lancement")}</th><th scope="col">{t("Événement")}</th><th scope="col">{t("Étape")}</th><th scope="col">{t("Code")}</th><th scope="col">{t("Détail")}</th></tr></thead>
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
  return m ? `${m[3]}/${m[2]}/${m[1]} ${m[4]}:${m[5]}:${m[6]}` : id === "server" ? t("ancien journal (avant 0.5)") : id;
};

function ErasedNote({ before, runs }: { before: string | null; runs: number }) {
  return <div className="hint">
    {before ? t("Les lignes d'avant le {date} ont été effacées : ce lancement a dépassé la taille de journal gardée (profil, section 5).", { date: dateTime(Date.parse(before.replace(" ", "T")) / 1000) })
      : t("Journal tronqué pour {runs} : taille gardée dépassée, les lignes les plus anciennes ont été effacées (profil, section 5).", { runs: count(runs, t("lancement"), t("lancements")) })}{" "}
    {t("L'état, l'heure de copie et les erreurs de chaque fichier restent dans l'onglet Fichiers.")}
  </div>;
}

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
        // réponse par morceaux d'environ une seconde : les lignes trouvées s'affichent au fur et à mesure
        let sum: LogSearch | null = null;
        setFound(null);
        try {
          do {
            const left: number = 1000 - (sum?.lines.length || 0);
            const r: LogSearch = await api.get<LogSearch>(`/api/jobs/${enc(name)}/log/search?step=true&cursor=${enc(sum?.next || "")}&level=${lvl}&q=${enc(query)}&since=${enc(since)}&until=${enc(until)}&limit=${left}`);
            if (!alive) return;
            sum = sum ? { ...r, lines: [...sum.lines, ...r.lines], runs_searched: sum.runs_searched + r.runs_searched } : r;
            setFound(sum);
            setRes((cur) => cur ? { ...cur, runs: r.runs } : { run: "*", runs: r.runs, lines: [], truncated: false, erased: null });
          } while (sum.next);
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
        <h2 id="h-log">{t("Journal d'activité")}</h2>
        {all ? <a className="btn small" href={`/api/jobs/${enc(name)}/log/search.txt?${searchParams}`}><Icon name="download" />{t("Exporter le résultat")}</a>
          : res?.run && <a className="btn small" href={`/api/jobs/${enc(name)}/log/download?run=${enc(res.run)}`}><Icon name="download" />{t("Télécharger")}</a>}
      </div>
      <div className="toolbar">
        <select aria-label={t("Lancement")} value={run} onChange={(e) => setRun(e.target.value)}>
          <option value="">{running ? t("Lancement en cours") : t("Dernier lancement")}</option>
          <option value="*">{t("Tous les lancements")}</option>
          {res?.runs.map((r) => <option key={r} value={r}>{runLabel(r)}</option>)}
        </select>
        {all && <label className="inline-label">{t("Du")} <input type="datetime-local" aria-label={t("Du")} value={since} onChange={(e) => setSince(e.target.value)} /></label>}
        {all && <label className="inline-label">{t("au")} <input type="datetime-local" aria-label={t("Au")} value={until} onChange={(e) => setUntil(e.target.value)} /></label>}
        <select aria-label={t("Niveau")} value={lvl} onChange={(e) => setLvl(e.target.value)}>
          <option value="">{t("Tous les messages")}</option>
          <option value="info">{t("Informations et plus")}</option>
          <option value="warning">{t("Avertissements et erreurs")}</option>
          <option value="error">{t("Erreurs seulement")}</option>
        </select>
        <input type="search" placeholder={t("Rechercher (nom de fichier, erreur…)")} aria-label={t("Rechercher dans le journal")} value={q} onChange={(e) => setQ(e.target.value)} />
        {running && !run && !all && <label className="check" style={{ fontSize: 13 }}><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />{t("Suivre en direct")}</label>}
      </div>
      <div className="hint" style={{ marginTop: -4 }}>
        {t("Niveau enregistré pour cette tâche :")} <strong>{LOG_LEVELS[level]?.label || level}</strong> ({LOG_LEVELS[level]?.hint}).
        {level !== "files" && level !== "debug" && t(" Pour une ligne horodatée par fichier, choisir « Détaillé » dans le profil (section 5) ; l'heure de copie de chaque fichier reste de toute façon visible dans l'onglet Fichiers.")}
      </div>
      {all ? (
        <>
          <div className="logview" role="log" aria-live="off">
            {!found || (found.next && !found.lines.length) ? <div className="muted" style={{ padding: "4px 14px" }}>{t("Recherche…")}</div>
              : !found.lines.length ? <div className="muted" style={{ padding: "4px 14px" }}>{t("Aucune ligne trouvée dans {runs} gardé(s).", { runs: count(found.runs_searched, t("lancement"), t("lancements")) })}</div>
              : found.lines.map((l, i) => (
                <div key={i}><span className="lt">{l.t || runLabel(l.run)}</span><span className={`ll lv-${l.level}`}>{l.level}</span><span>{l.msg}</span></div>
              ))}
          </div>
          {found?.next && !!found.lines.length && <div className="hint" role="status">{t("Recherche en cours : {n} lancement(s) parcouru(s) sur {total}…", { n: found.runs_searched, total: found.runs.length })}</div>}
          {!!found?.erased?.length && <ErasedNote before={null} runs={found.erased.length} />}
          {found?.truncated && <div className="hint">{t("Les 1 000 lignes les plus récentes sont affichées : « Exporter le résultat » donne toutes les lignes trouvées.")}</div>}
        </>
      ) : (<>
      <div className="logview" ref={view} role="log" aria-live="off">
        {!res?.lines.length && <div className="muted" style={{ padding: "4px 14px" }}>{res ? (res.runs.length ? t("Aucune ligne pour ce filtre.") : t("Aucun journal : la tâche n'a pas encore été lancée.")) : t("Chargement…")}</div>}
        {res?.lines.map((l, i) => (
          <div key={i}><span className="lt">{l.t.slice(11) || "        "}</span><span className={`ll lv-${l.level}`}>{l.level}</span><span>{l.msg}</span></div>
        ))}
      </div>
      {res?.erased && <ErasedNote before={res.erased.before} runs={1} />}
      {res?.truncated && <div className="hint">{t("Seules les 1 000 dernières lignes sont affichées : télécharger le journal pour l'avoir en entier.")}</div>}
      </>)}
    </section>
  );
}

// ---------------------------------------------------------------- historique des lancements
function RunsTab({ name, running, initial, openLog }: { name: string; running: boolean; initial: string | null; openLog: (run: string) => void }) {
  const { data } = usePoll<RunSummary[]>(`/api/jobs/${enc(name)}/runs`, running ? 10000 : 0);
  const [sel, setSel] = useState<string | null>(initial);
  const { data: detail } = usePoll<RunSummary>(sel ? `/api/jobs/${enc(name)}/runs/${sel}` : null, 0);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { if (detail) box.current?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [detail]);
  return (
    <>
      {(data?.length || 0) > 1 && (
        <section className="card" aria-labelledby="h-compare">
          <div className="card-head"><h2 id="h-compare">{t("Comparaison des lancements")}</h2><span className="muted" style={{ fontSize: 13 }}>{t("du plus ancien au plus récent · cliquer sur une barre pour le détail")}</span></div>
          <RunsCompare runs={data!} selected={sel} onSelect={setSel} />
        </section>
      )}
      <section className="card flush" aria-labelledby="h-runs">
        <div className="card-head"><h2 id="h-runs">{t("Lancements")}</h2><span className="muted" style={{ fontSize: 13 }}>{t("du plus récent au plus ancien")}</span></div>
        {!data?.length ? <div className="empty">{data ? t("Aucun lancement terminé pour l'instant.") : t("Chargement…")}</div> : (
          <div className="table-wrap">
            <table className="t" style={{ minWidth: 900 }}>
              <thead><tr>
                <th scope="col">{t("Début")}</th><th scope="col">{t("Durée")}</th><th scope="col">{t("Résultat")}</th><th scope="col">{t("Copiés")}</th>
                <th scope="col">{t("Identiques")}</th><th scope="col">{t("Échecs")}</th><th scope="col">{t("Envoyé")}</th><th scope="col">{t("Débit moyen")}</th><th scope="col"><span className="sr-only">{t("Actions")}</span></th>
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
                      <button className="link-btn" onClick={() => setSel(r.run_id || null)}>{t("Détail")}</button>
                      {r.has_log && <> · <button className="link-btn" onClick={() => openLog(r.run_id || "")}>{t("Journal")}</button></>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <div ref={box} className="stack">
        {sel && detail && (
          <>
            <RunSummaryCard r={detail} title={t("Lancement du {v}", { v: detail.started_at ? dateTime(Date.parse(detail.started_at) / 1000) : sel })}>
              <ThroughputChart key={sel} name={`${name}-${sel}`} points={detail.history || []} phases={detail.phases} outages={detail.outages} empty={t("Pas de courbe pour ce lancement (simulation, ou rien à copier).")} />
            </RunSummaryCard>
            {detail.bottleneck && <BottleneckCard b={detail.bottleneck} />}
          </>
        )}
      </div>
    </>
  );
}

// ---------------------------------------------------------------- destination modifiée
const FIELD: Record<string, string> = { source: t("Source"), endpoint: t("Adresse du S3"), bucket: t("Bucket"), prefix: t("Préfixe") };

function TargetDialog({ info, busy, onClose, onChoose }: { info: TargetInfo; busy: boolean; onClose: () => void; onChoose: (c: "reset" | "keep") => void }) {
  const onlyEndpoint = info.changed.length === 1 && info.changed[0] === "endpoint";
  const names = info.changed.map((k) => FIELD[k]?.toLowerCase() || k).join(", ");
  return (
    <Modal wide title={t("La destination de la tâche a changé")} onClose={onClose}
      footer={<button className="btn" onClick={onClose}>{t("Annuler")}</button>}>
      <p style={{ marginTop: 4 }}>
        {info.changed.length > 1 ? t("Depuis le dernier lancement, ces réglages ont changé dans le profil : {names}.", { names }) : t("Depuis le dernier lancement, ce réglage a changé dans le profil : {names}.", { names })}{" "}
        {t("Or {files} ({size}) ont déjà été copiés vers l'ancienne destination. Que faire ?", { files: files(info.copied_files), size: size(info.copied_bytes) })}
      </p>
      <table className="diff">
        <thead><tr><th></th><th>{t("Avant")}</th><th>{t("Maintenant")}</th></tr></thead>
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
          <strong>{t("Repartir de zéro vers la nouvelle destination (recommandé)")}</strong>
          <p>{t("Le suivi est remis à zéro et la source est rescannée. Les objets déjà présents et identiques à la nouvelle destination sont reconnus et ne sont pas renvoyés ; les autres sont copiés. L'historique est gardé.")}</p>
          <div><button className="btn primary" disabled={busy} onClick={() => onChoose("reset")}>{t("Repartir de zéro et lancer")}</button></div>
        </div>
        {onlyEndpoint && (
          <div className="option">
            <strong>{t("Garder le suivi : c'est le même stockage sous une autre adresse")}</strong>
            <p>{t("Par exemple l'adresse IP remplacée par le nom DNS. Les {files} déjà copiés ne seront pas recopiés. À ne pas choisir s'il s'agit d'un autre stockage : ces fichiers y manqueraient.", { files: files(info.copied_files) })}
              {info.open_uploads > 0 && t(" Les {open_uploads} envoi(s) de gros fichiers interrompus seront recommencés.", { open_uploads: info.open_uploads })}</p>
            <div><button className="btn" disabled={busy} onClick={() => onChoose("keep")}>{t("Garder le suivi et lancer")}</button></div>
          </div>
        )}
      </div>
    </Modal>
  );
}
