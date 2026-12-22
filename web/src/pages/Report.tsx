// Rapport de migration d'une tâche : une page à imprimer ou à enregistrer en PDF (procès-verbal, suivi de projet).
import { Link, useParams } from "react-router-dom";
import { InsightsView, JobState, ProfileData, RunSummary } from "../api";
import { useMe } from "../App";
import { PartBar, ThroughputChart } from "../components/charts";
import { BottleneckCard, DirTable, FailureTable, percent, SizeTable, TypeTable } from "../components/insights";
import { Status, usePoll } from "../components/ui";
import { count, dateTime, dur, files, int, size, sourceLabel, speed } from "../format";
import { t } from "../i18n";

export default function Report() {
  const { name = "" } = useParams();
  const me = useMe();
  const base = `/api/jobs/${encodeURIComponent(name)}`;
  const { data: st } = usePoll<JobState>(base, 0);
  const { data: profile } = usePoll<ProfileData>(`/api/profiles/${encodeURIComponent(name)}`, 0);
  const { data: runs } = usePoll<RunSummary[]>(`${base}/runs`, 0);
  const { data: v } = usePoll<InsightsView>(`${base}/insights`, 3000);
  if (!st || !profile || !runs || !v || (v.computing && !v.data)) return <div className="muted">{t("Préparation du rapport…")}</div>;
  const d = v.data, r = st.result, T = d?.total;
  const left = T ? T.files - T.copied_files - T.failed_files : 0;
  const excluded = st.counts?.excluded?.files || 0;
  const verify = { none: t("aucune"), size: t("taille"), sha256: "SHA-256", download: t("relecture complète") }[profile.copy?.verify || "sha256"];
  const verdict = !T ? t("Tâche jamais lancée") : st.running ? t("Copie en cours") : T.failed_files || left ? t("Migration incomplète") : t("Migration complète");
  return (
    <article className="report">
      <div className="btn-row no-print">
        <Link className="btn" to={`/jobs/${name}`}>{t("Retour à la tâche")}</Link>
        <button className="btn primary" onClick={() => window.print()}>{t("Imprimer ou enregistrer en PDF")}</button>
      </div>
      <header>
        <h1>{t("Rapport de migration : {name}", { name })}</h1>
        <p className="muted">{t("Établi le {date} par {user} · any2s3 {version}", { date: dateTime(Date.now() / 1000), user: me.username, version: me.version })}</p>
      </header>
      <section className="card">
        <div className="card-head"><h2>{verdict}</h2><Status status={st.status} /></div>
        {T && <>
          <div className="kpis">
            <div><div className="muted">{t("Périmètre")}</div><div className="v">{size(T.bytes)}</div><div className="s">{files(T.files)}</div></div>
            <div><div className="muted">{t("Copié")}</div><div className="v">{percent(T.copied_bytes, T.bytes)}</div><div className="s">{size(T.copied_bytes)} · {files(T.copied_files)}</div></div>
            <div><div className="muted">{t("En échec")}</div><div className="v">{int(T.failed_files)}</div><div className="s">{size(T.failed_bytes)}</div></div>
            <div><div className="muted">{t("Restant")}</div><div className="v">{int(left)}</div><div className="s">{size(T.bytes - T.copied_bytes - T.failed_bytes)}</div></div>
          </div>
          <PartBar copied={T.copied_bytes} failed={T.failed_bytes} total={T.bytes} />
        </>}
        <dl className="grid-2 facts">
          <div><dt>{t("Source")}</dt><dd className="mono">{sourceLabel(profile.source)}</dd></div>
          <div><dt>{t("Destination")}</dt><dd className="mono">s3://{profile.destination.bucket}/{profile.destination.prefix} ({profile.destination.endpoint || "AWS"})</dd></div>
          <div><dt>{t("Contrôle d'intégrité")}</dt><dd>{verify}</dd></div>
          <div><dt>{t("Éléments non copiables (liens, fichiers spéciaux, noms invalides)")}</dt><dd>{int(excluded)}</dd></div>
        </dl>
      </section>
      {d && d.failures.length > 0 && <section className="card flush"><div className="card-head"><h2>{t("Causes d'échec")}</h2></div><FailureTable d={d} /></section>}
      {r && (
        <section className="card">
          <h2>{t("Dernier lancement ({run})", { run: r.run_id || "" })}</h2>
          <p style={{ margin: 0 }}>{t("Du {a} au {b} : {files} copiés, {volume} envoyés en {d}, débit moyen {rate}, {outages}.", {
            a: r.started_at ? dateTime(Date.parse(r.started_at) / 1000) : "—", b: r.finished_at ? dateTime(Date.parse(r.finished_at) / 1000) : "—", files: files(r.files_done),
            volume: size(r.bytes_sent), d: dur(r.copy_seconds), rate: r.avg_bps ? speed(r.avg_bps) : "—", outages: count(r.outages?.length, t("coupure"), t("coupures")) })}</p>
          {r.history?.length ? <ThroughputChart points={r.history} phases={r.phases} outages={r.outages} name={`${name}-debit`} /> : null}
        </section>
      )}
      {r?.bottleneck && <BottleneckCard b={r.bottleneck} />}
      {d && <section className="card flush"><div className="card-head"><h2>{t("Avancement par répertoire")}</h2></div><DirTable d={d} /></section>}
      {d && <section className="card flush"><div className="card-head"><h2>{t("Répartition par taille de fichier")}</h2></div><SizeTable d={d} /></section>}
      {d && <section className="card flush"><div className="card-head"><h2>{t("Répartition par type de fichier")}</h2></div><TypeTable d={d} /></section>}
      {runs.length > 0 && (
        <section className="card flush"><div className="card-head"><h2>{t("Lancements gardés ({n})", { n: runs.length })}</h2></div>
          <div className="table-wrap"><table className="t compact"><thead><tr><th>{t("Début")}</th><th>{t("Résultat")}</th><th className="r">{t("Durée")}</th><th className="r">{t("Copiés")}</th><th className="r">{t("Échecs")}</th><th className="r">{t("Envoyé")}</th><th className="r">{t("Débit moyen")}</th></tr></thead>
            <tbody>{runs.map((x) => <tr key={x.run_id}><td>{x.started_at ? dateTime(Date.parse(x.started_at) / 1000) : x.run_id}</td><td><Status status={x.status} /></td><td className="r">{dur(x.seconds)}</td><td className="r">{int(x.files_done)}</td><td className="r">{int(x.files_failed)}</td><td className="r">{size(x.bytes_sent)}</td><td className="r">{x.avg_bps ? speed(x.avg_bps) : "—"}</td></tr>)}</tbody></table></div>
        </section>
      )}
    </article>
  );
}
