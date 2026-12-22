// Analyse d'une tâche : ce qui limite la copie, causes d'échec, répartition des fichiers.
import { ReactNode } from "react";
import { Bottleneck, Insights, InsightsView, Part, Ranking } from "../api";
import { count, dur, files, int, num, size, speed, when } from "../format";
import { t } from "../i18n";
import { PartBar } from "./charts";
import { usePoll } from "./ui";

const CAUSE: Record<Bottleneck["cause"], { title: string; advice: string }> = {
  read: { title: t("La lecture de la source limite la copie"), advice: t("Les fils passent surtout leur temps à lire la source et à calculer les empreintes. À regarder : débit du NFS (options de montage nconnect, rsize), disques de la source, charge processeur de ce serveur.") },
  send: { title: t("L'envoi vers le S3 limite la copie"), advice: t("Les fils attendent surtout le réseau ou le stockage S3. À regarder : lien réseau, proxy, charge du S3 ; augmenter « Fichiers en parallèle » ou « Parts par fichier » aide si le stockage n'est pas saturé.") },
  throttle: { title: t("La limite de débit freine la copie"), advice: t("C'est voulu : débit du profil ou plage du planning. Relever la limite accélère la copie, même pendant qu'elle tourne.") },
  memory: { title: t("Le budget mémoire freine la copie"), advice: t("Les fils attendent de la mémoire libre. Augmenter « Budget mémoire » dans le profil, ou réduire la taille des parts ou leur nombre en parallèle.") },
  control: { title: t("Les requêtes de contrôle S3 dominent"), advice: t("Typique de beaucoup de petits fichiers : chaque objet demande plusieurs allers-retours. Augmenter « Fichiers en parallèle » est le réglage le plus efficace.") },
  balanced: { title: t("Aucun frein net"), advice: t("Le temps se partage entre la lecture, l'envoi et les contrôles.") },
};
const SHARE: [keyof Bottleneck["shares"], string, string][] = [
  ["read", t("Lecture de la source"), "#257DE0"], ["send", t("Envoi vers le S3"), "#F47230"], ["control", t("Contrôles S3"), "#00B894"],
  ["throttle", t("Limite de débit"), "#5B2FB8"], ["memory", t("Attente de mémoire"), "#A8326F"],
];
export const percent = (a: number, b: number) => (b ? `${num((100 * a) / b, (100 * a) / b < 10 || (100 * a) / b > 99 ? 1 : 0)} %` : "—");

export function BottleneckCard({ b }: { b?: Bottleneck | null }) {
  return (
    <section className="card" aria-labelledby="h-frein">
      <h2 id="h-frein">{t("Ce qui limite la copie")}</h2>
      {!b ? <div className="muted" style={{ fontSize: 13 }}>{t("Pas assez de temps de copie mesuré pour conclure.")}</div> : (
        <>
          <strong>{CAUSE[b.cause].title}</strong>
          <div className="stackbar" role="img" aria-label={SHARE.map(([k, l]) => `${l} ${percent(b.shares[k], 1)}`).join(", ")}>
            {SHARE.filter(([k]) => b.shares[k] > 0.002).map(([k, , c]) => <i key={k} style={{ width: `${100 * b.shares[k]}%`, background: c }} />)}
          </div>
          <ul className="sharelist">{SHARE.map(([k, l, c]) => <li key={k}><i style={{ background: c }} /><span>{l}</span><b>{percent(b.shares[k], 1)}</b></li>)}</ul>
          <p className="muted" style={{ margin: 0, fontSize: 13 }}>{CAUSE[b.cause].advice}</p>
        </>
      )}
    </section>
  );
}

function PartTable({ head, rows, extra }: { head: string; rows: { key: string; label: ReactNode; p: Part; extra?: ReactNode[] }[]; extra?: string[] }) {
  const max = Math.max(...rows.map((r) => r.p.bytes), 1);
  return (
    <div className="table-wrap">
      <table className="t compact" style={{ minWidth: 640 }}>
        <thead><tr><th scope="col" style={{ width: "24%" }}>{head}</th><th scope="col" style={{ width: "26%" }}><span className="sr-only">{t("Répartition")}</span></th>
          <th scope="col" className="r">{t("Volume")}</th><th scope="col" className="r">{t("Fichiers")}</th><th scope="col" className="r">{t("Copié")}</th><th scope="col" className="r">{t("Échecs")}</th>{extra?.map((e) => <th key={e} scope="col" className="r">{e}</th>)}</tr></thead>
        <tbody>{rows.map((r) => (
          <tr key={r.key}>
            <th scope="row" style={extra ? { whiteSpace: "nowrap" } : { wordBreak: "break-word" }}>{r.label}</th>
            <td><PartBar copied={r.p.copied_bytes} failed={r.p.failed_bytes} total={r.p.bytes} scale={r.p.bytes / max} /></td>
            <td className="r">{size(r.p.bytes)}</td><td className="r">{int(r.p.files)}</td>
            <td className="r">{r.p.bytes ? percent(r.p.copied_bytes, r.p.bytes) : percent(r.p.copied_files, r.p.files)}</td>
            <td className="r" style={{ color: r.p.failed_files ? "var(--bad-ink)" : undefined }}>{int(r.p.failed_files)}</td>
            {r.extra?.map((x, i) => <td key={i} className="r">{x}</td>)}
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

const edge = (v: number) => size(v);
export const sizeLabel = (s: Insights["sizes"][number]) =>
  !s.low ? t("moins de {size}", { size: edge(s.high!) }) : s.high === null ? t("{size} et plus", { size: edge(s.low) }) : t("{a} à {b}", { a: edge(s.low), b: edge(s.high) });

const ranked = (r: Ranking, none: string) => [
  ...r.items.map((i) => ({ key: i.name ?? "\u0000", label: i.name ? i.name : <span className="muted">{none}</span>, p: i as Part })),
  ...(r.other ? [{ key: "\u0001", label: <span className="muted">{t("Autres ({n})", { n: int(r.count - r.items.length) })}</span>, p: r.other }] : []),
];

const Legend = () => (
  <div className="legend"><span><i style={{ background: "#0B5CAD", borderColor: "#0B5CAD" }} />{t("copié")}</span><span><i style={{ background: "#B42318", borderColor: "#B42318" }} />{t("en échec")}</span><span><i style={{ background: "#C5CFDA", borderColor: "#C5CFDA" }} />{t("restant")}</span></div>
);

export function SizeTable({ d }: { d: Insights }) {
  return <PartTable head={t("Taille")} extra={[t("Temps moyen"), t("Débit par fichier")]} rows={d.sizes.filter((s) => s.files).map((s) => ({
    key: String(s.low), label: sizeLabel(s), p: s, extra: [s.avg_seconds !== null ? dur(s.avg_seconds) : "—", s.rate ? speed(s.rate) : "—"] }))} />;
}
export const DirTable = ({ d }: { d: Insights }) => <PartTable head={t("Répertoire")} rows={ranked(d.dirs, t("(racine de la source)"))} />;
export const TypeTable = ({ d }: { d: Insights }) => <PartTable head={t("Type")} rows={ranked(d.types, t("(sans extension)"))} />;

export function FailureTable({ d, openFile }: { d: Insights; openFile?: (id: number) => void }) {
  return (
    <div className="table-wrap"><table className="t compact" style={{ minWidth: 640 }}>
      <thead><tr><th scope="col" style={{ width: "16%" }}>{t("Code")}</th><th scope="col">{t("Cause")}</th><th scope="col" className="r">{t("Fichiers")}</th><th scope="col" className="r">{t("Part des échecs")}</th><th scope="col" className="r">{t("Volume")}</th>{openFile && <th scope="col"><span className="sr-only">{t("Action")}</span></th>}</tr></thead>
      <tbody>{d.failures.map((f) => (
        <tr key={f.code || f.message}>
          <th scope="row" className="mono">{f.code || "—"}</th>
          <td><strong>{f.diagnosis?.title || f.message || t("Cause non enregistrée")}</strong>{f.diagnosis && <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>{f.message}</div>}</td>
          <td className="r">{int(f.files)}</td><td className="r">{percent(f.files, d.total.failed_files)}</td><td className="r">{size(f.bytes)}</td>
          {openFile && <td><button className="link-btn" onClick={() => openFile(f.example_id)}>{t("Voir un exemple")}</button></td>}
        </tr>
      ))}</tbody>
    </table></div>
  );
}

export function InsightsTab({ name, running, bottleneck, openFile }: { name: string; running: boolean; bottleneck?: Bottleneck | null; openFile: (id: number) => void }) {
  const { data: v, error } = usePoll<InsightsView>(`/api/jobs/${encodeURIComponent(name)}/insights`, running ? 10000 : 5000);
  const d = v?.data;
  if (!d) {
    return <><BottleneckCard b={bottleneck} /><section className="card"><div className="empty">{error || v?.error || (!v || v.computing ? t("Analyse du suivi en cours…") : t("Rien à analyser : la source n'a pas encore été parcourue."))}</div></section></>;
  }
  const T = d.total;
  const left = { files: T.files - T.copied_files - T.failed_files, bytes: T.bytes - T.copied_bytes - T.failed_bytes };
  return (
    <>
      <section className="card" aria-labelledby="h-perimetre">
        <div className="card-head"><h2 id="h-perimetre">{t("Périmètre de la migration")}</h2>
          <span className="muted" style={{ fontSize: 13 }}>{t("analysé {when}", { when: when(new Date(d.computed_at * 1000).toISOString()) })}{v?.computing ? ` · ${t("mise à jour en cours…")}` : ""}</span></div>
        <div className="kpis">
          <div><div className="muted">{t("Total")}</div><div className="v">{size(T.bytes)}</div><div className="s">{files(T.files)}</div></div>
          <div><div className="muted">{t("Copié")}</div><div className="v">{percent(T.copied_bytes, T.bytes)}</div><div className="s">{size(T.copied_bytes)} · {files(T.copied_files)}</div></div>
          <div><div className="muted">{t("Restant")}</div><div className="v">{size(left.bytes)}</div><div className="s">{files(left.files)}</div></div>
          <div><div className="muted">{t("En échec")}</div><div className="v" style={{ color: T.failed_files ? "var(--bad-ink)" : undefined }}>{int(T.failed_files)}</div><div className="s">{size(T.failed_bytes)}</div></div>
        </div>
        <PartBar copied={T.copied_bytes} failed={T.failed_bytes} total={T.bytes} />
        <Legend />
      </section>
      {d.failures.length > 0 && (
        <section className="card flush" aria-labelledby="h-causes"><div className="card-head"><h2 id="h-causes">{t("Causes d'échec")}</h2><span className="muted" style={{ fontSize: 13 }}>{files(T.failed_files)}</span></div><FailureTable d={d} openFile={openFile} /></section>
      )}
      <div className="row">
        <div className="col-2">
          <section className="card flush" aria-labelledby="h-reps"><div className="card-head"><h2 id="h-reps">{t("Avancement par répertoire")}</h2><span className="muted" style={{ fontSize: 13 }}>{t("{n} au premier niveau, les plus gros d'abord", { n: count(d.dirs.count, t("entrée"), t("entrées")) })}</span></div><DirTable d={d} /></section>
          <section className="card flush" aria-labelledby="h-tailles"><div className="card-head"><h2 id="h-tailles">{t("Répartition par taille de fichier")}</h2></div><SizeTable d={d} /></section>
        </div>
        <div className="col-1"><BottleneckCard b={bottleneck} />
          <section className="card flush" aria-labelledby="h-lents"><div className="card-head"><h2 id="h-lents">{t("Copies les plus longues")}</h2></div>
            {!d.slowest.length ? <div className="empty">{t("Aucun fichier copié pour l'instant.")}</div> : (
              <table className="t compact"><tbody>{d.slowest.map((s) => (
                <tr key={s.id}><th scope="row"><button className="link-btn file-link mono" style={{ wordBreak: "break-all" }} onClick={() => openFile(s.id)}>{s.path}</button><div className="muted" style={{ fontSize: 12 }}>{size(s.size)} · {speed(s.size / s.seconds)}</div></th><td className="r">{dur(s.seconds)}</td></tr>
              ))}</tbody></table>)}
          </section>
        </div>
      </div>
      <div className="row">
        <div className="col-2"><section className="card flush" aria-labelledby="h-types"><div className="card-head"><h2 id="h-types">{t("Répartition par type de fichier")}</h2><span className="muted" style={{ fontSize: 13 }}>{count(d.types.count, t("type"), t("types"))}</span></div><TypeTable d={d} /></section></div>
        <div className="col-1"><section className="card flush" aria-labelledby="h-age"><div className="card-head"><h2 id="h-age">{t("Année de dernière modification")}</h2></div>
          <table className="t compact"><thead><tr><th scope="col">{t("Année")}</th><th scope="col" style={{ width: "40%" }}><span className="sr-only">{t("Répartition")}</span></th><th scope="col" className="r">{t("Volume")}</th><th scope="col" className="r">{t("Fichiers")}</th></tr></thead>
            <tbody>{[...d.years].reverse().slice(0, 15).map((y) => <tr key={y.year}><th scope="row">{y.year}</th><td><PartBar copied={y.copied_bytes} failed={y.failed_bytes} total={y.bytes} scale={y.bytes / Math.max(...d.years.map((k) => k.bytes), 1)} /></td><td className="r">{size(y.bytes)}</td><td className="r">{int(y.files)}</td></tr>)}</tbody></table>
        </section></div>
      </div>
    </>
  );
}
