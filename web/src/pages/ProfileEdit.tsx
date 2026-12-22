import { KeyboardEvent, ReactNode, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError, ProbeState, ProfileData } from "../api";
import { ConfirmButton, Icon, PathPicker, StepIcon, useToast } from "../components/ui";
import { dur, LOG_LEVELS } from "../format";
import { plural, t } from "../i18n";

const EMPTY: ProfileData = {
  name: "",
  source: { path: "", follow_symlinks: false, min_age: "15m", exclude: ["*.tmp", ".snapshot"] },
  destination: { endpoint: "", bucket: "", prefix: "", credentials: "", region: "us-east-1" },
  network: { proxy: "", proxy_credentials: "", no_proxy: [] },
  copy: { workers: 8, part_concurrency: 4, part_size: "64MiB", verify: "sha256", overwrite: "if-different", rate: "", memory_budget: "1GiB" },
  schedule: { timezone: "Europe/Paris", windows: [] },
  logs: { level: "normal" },
  resilience: { source_unavailable: "wait", s3_unavailable: "wait", check_every: "30s", max_wait: "24h", after_restart: "auto", quick_resume: true, retry_passes: 1 },
};

const sleep = (ms: number) => new Promise((r) => window.setTimeout(r, ms));

type Path = string; // ex. "copy.workers"

function setIn(obj: ProfileData, path: Path, value: unknown): ProfileData {
  const [a, b] = path.split(".") as [keyof ProfileData, string | undefined];
  if (!b) return { ...obj, [a]: value };
  return { ...obj, [a]: { ...((obj[a] as object) || {}), [b]: value } };
}

/** Retire les champs vides pour laisser les valeurs par défaut du serveur s'appliquer. */
function clean(p: ProfileData): ProfileData {
  const strip = (o: Record<string, unknown> | undefined) => {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(o || {})) {
      if (v === "" || v === undefined || v === null) continue;
      out[k] = v;
    }
    return out;
  };
  // une seule sorte de source : les champs de l'autre sorte ne sont pas envoyés
  const src = strip(p.source) as ProfileData["source"];
  if (src.type === "s3") {
    delete src.path;
    delete src.follow_symlinks;
    src.s3 = strip(p.source.s3 as Record<string, unknown> | undefined) as unknown as ProfileData["source"]["s3"];
  } else {
    delete src.s3;
    delete src.type;   // « files » : valeur par défaut
  }
  return {
    ...p,
    source: src,
    destination: strip(p.destination) as ProfileData["destination"],
    network: strip(p.network) as ProfileData["network"],
    copy: strip(p.copy) as ProfileData["copy"],
    logs: strip(p.logs) as ProfileData["logs"],
  };
}

/** Section du formulaire repliable : les réglages avancés restent fermés pour un nouveau profil
 * (les valeurs par défaut conviennent), avec un résumé d'une ligne de ce qu'ils contiennent. */
function Fold({ id, title, summary, open: initial, error, children }: {
  id: string; title: string; summary: string; open: boolean; error?: boolean; children: ReactNode;
}) {
  const [open, setOpen] = useState(initial);
  useEffect(() => { if (error) setOpen(true); }, [error]);
  return (
    <section className={open ? "card fold open" : "card fold"} aria-labelledby={id}>
      <button type="button" className="fold-head" aria-expanded={open} aria-controls={`${id}-body`} onClick={() => setOpen(!open)}>
        <span className="fold-arrow" aria-hidden="true">›</span>
        <h2 id={id}>{title}</h2>
        {!open && <span className="fold-sum">{summary}</span>}
      </button>
      <div id={`${id}-body`} className="fold-body" hidden={!open}>{children}</div>
    </section>
  );
}

function Chips({ id, values, onChange, placeholder }: { id: string; values: string[]; onChange: (v: string[]) => void; placeholder: string }) {
  const [draft, setDraft] = useState("");
  const add = () => {
    const v = draft.trim().replace(/,$/, "");
    if (v && !values.includes(v)) onChange([...values, v]);
    setDraft("");
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(); }
    if (e.key === "Backspace" && !draft && values.length) onChange(values.slice(0, -1));
  };
  return (
    <div className="chips">
      {values.map((v) => (
        <span key={v} className="chip">{v}<button type="button" aria-label={t("Retirer {v}", { v })} onClick={() => onChange(values.filter((x) => x !== v))}>×</button></span>
      ))}
      <input id={id} value={draft} placeholder={placeholder} onChange={(e) => setDraft(e.target.value)} onKeyDown={onKey} onBlur={add} />
    </div>
  );
}

export default function ProfileEdit() {
  const { name } = useParams();
  const isNew = !name;
  const nav = useNavigate();
  const toast = useToast();
  const [p, setP] = useState<ProfileData>(EMPTY);
  const [loaded, setLoaded] = useState(isNew);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [secrets, setSecrets] = useState<string[]>([]);
  const [picker, setPicker] = useState(false);
  const [probe, setProbe] = useState<ProbeState | null>(null);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const saved = useRef<string>("");
  const alive = useRef(true);
  const testCard = useRef<HTMLElement>(null);
  useEffect(() => () => { alive.current = false; }, []);

  useEffect(() => {
    api.get<{ name: string }[]>("/api/secrets").then((l) => setSecrets(l.map((s) => s.name))).catch(() => undefined);
    if (!isNew) {
      api.get<ProfileData>(`/api/profiles/${encodeURIComponent(name!)}`)
        .then((d) => {
          // profil existant : aucune valeur par défaut injectée (un champ absent reste absent)
          const loadedP = { ...d, source: { follow_symlinks: false, ...d.source, exclude: d.source.exclude || [] }, destination: { ...d.destination },
                 network: { ...d.network, no_proxy: d.network?.no_proxy || [] }, copy: { ...d.copy }, schedule: d.schedule, logs: { ...d.logs },
                 resilience: { ...d.resilience } };
          setP(loadedP);
          saved.current = JSON.stringify(clean(loadedP));
          setLoaded(true);
        })
        .catch((e) => toast(e.message, true));
    }
  }, [name, isNew, toast]);

  const v = (path: Path): string => {
    const [a, b] = path.split(".");
    const o = (p as unknown as Record<string, Record<string, unknown>>)[a];
    const x = b ? o?.[b] : (o as unknown);
    return x === undefined || x === null ? "" : String(x);
  };
  const set = (path: Path) => (e: { target: { value: string } }) => setP((cur) => setIn(cur, path, e.target.value));
  // source S3 : champs sur trois niveaux (source.s3.bucket…)
  const s3v = (k: string): string => String((p.source.s3 as Record<string, unknown> | undefined)?.[k] ?? "");
  const setS3 = (k: string) => (e: { target: { value: string } }) =>
    setP((cur) => ({ ...cur, source: { ...cur.source, s3: { bucket: "", ...cur.source.s3, [k]: e.target.value } } }));
  const s3src = p.source.type === "s3";
  const setNum = (path: Path) => (e: { target: { value: string } }) => setP((cur) => setIn(cur, path, e.target.value === "" ? undefined : Number(e.target.value)));
  const err = (loc: string): ReactNode => errors[loc] ? <div className="error-text">{errors[loc]}</div> : null;

  const save = async (): Promise<boolean> => {
    const target = isNew ? p.name.trim() : name!;
    if (!target) { setErrors({ name: t("Nom requis") }); return false; }
    setSaving(true);
    try {
      const r = await api.put<{ applied_to_running_job?: boolean }>(`/api/profiles/${encodeURIComponent(target)}`, clean({ ...p, name: target }));
      setErrors({});
      saved.current = JSON.stringify(clean(p));
      toast(r?.applied_to_running_job ? t("Profil enregistré : nouveau débit appliqué tout de suite à la copie en cours") : t("Profil enregistré"));
      if (isNew) nav(`/profiles/${target}/edit`, { replace: true });
      return true;
    } catch (e) {
      const ae = e as ApiError;
      const map: Record<string, string> = {};
      for (const d of ae.details || []) map[d.loc] = d.msg;
      setErrors(map);
      toast(ae.details?.length ? t("Le profil contient des erreurs : voir les champs en rouge") : ae.message, true);
      return false;
    } finally {
      setSaving(false);
    }
  };

  const dirty = loaded && JSON.stringify(clean(p)) !== saved.current;

  const test = async () => {
    // un profil inchangé se teste tel quel (même pendant une copie) ; sinon il est d'abord enregistré
    if ((isNew || dirty) && !(await save())) return;
    const target = isNew ? p.name.trim() : name!;
    setTesting(true);
    setProbe(null);
    testCard.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    try {
      let st = await api.post<ProbeState>(`/api/profiles/${encodeURIComponent(target)}/test`);
      if (alive.current) setProbe(st);
      while (!st.done && alive.current) {
        await sleep(400);
        st = await api.get<ProbeState>(`/api/tests/${st.id}`);
        if (alive.current) setProbe(st);
      }
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      if (alive.current) setTesting(false);
    }
  };

  const remove = async () => {
    try {
      await api.del(`/api/profiles/${encodeURIComponent(name!)}`);
      toast(t("Profil supprimé (le journal de la tâche est conservé)"));
      nav("/profiles");
    } catch (e) {
      toast((e as Error).message, true);
    }
  };

  if (!loaded) return <div className="muted">{t("Chargement…")}</div>;
  const verify = v("copy.verify") || "sha256";
  const credOptions = [["", t("Chaîne AWS par défaut (~/.aws, rôle)")], ["env", t("Variables d'environnement du service")], ...secrets.map((s) => [`ref:${s}`, t("{s} (coffre chiffré)", { s })])];

  return (
    <>
      <div className="crumbs"><Link to="/profiles">{t("Profils")}</Link> / {isNew ? t("Nouveau") : name}</div>
      <header className="page-head">
        <div>
          <h1>{isNew ? t("Nouveau profil") : t("Profil {name}", { name })}</h1>
          <p>{t("Aucun secret n'est stocké dans le profil : les clés restent dans le coffre chiffré du serveur.")}</p>
        </div>
        <div className="btn-row">
          {!isNew && <a className="btn" href={`/api/profiles/${name}/export`}>{t("Exporter YAML")}</a>}
          {!isNew && <Link className="btn" to={`/profiles/${name}/planning`}><Icon name="cal" />{t("Planning")}</Link>}
        </div>
      </header>

      <div className="row">
        <div className="col-2">
          {isNew && (
            <div className="banner ok" role="note" style={{ marginBottom: 16 }}>{t("Le planning (pauses et limites de débit par plage horaire) se règle juste après l'enregistrement : bouton « Planning » en haut de cette page, ou menu « Planning ».")}</div>
          )}
          {isNew && (
            <section className="card">
              <div className="field"><label htmlFor="name">{t("Nom du profil")}</label><input id="name" value={p.name} onChange={set("name")} placeholder={t("projets-marseille")} /><div className="hint">{t("Lettres, chiffres, . _ - ; ce nom identifie aussi la tâche.")}</div>{err("name")}</div>
            </section>
          )}
          <section className="card" aria-labelledby="h-src">
            <h2 id="h-src">{t("1. Source")}</h2>
            <fieldset style={{ border: 0, margin: "0 0 14px", padding: 0 }}>
              <legend className="label">{t("Type de source")}</legend>
              <div className="choices" style={{ gridTemplateColumns: "repeat(2, minmax(0, 1fr))" }}>
                {([["files", t("Répertoire de ce serveur"), t("disque, partage NFS ou SMB monté")], ["s3", t("Stockage S3"), t("Scality, MinIO, Ceph, AWS… vers un autre S3")]] as const).map(([k, label, sub]) => (
                  <label key={k} className={(p.source.type || "files") === k ? "choice on" : "choice"}>
                    <span><input type="radio" name="srctype" value={k} checked={(p.source.type || "files") === k}
                      onChange={() => setP((cur) => ({ ...cur, source: { ...cur.source, type: k, ...(k === "s3" && !cur.source.s3 ? { s3: { bucket: "", region: "us-east-1" } } : {}) } }))}
                      style={{ marginRight: 6 }} />{label}</span><small>{sub}</small>
                  </label>
                ))}
              </div>
            </fieldset>
            {!s3src && (
              <div className="field">
                <label htmlFor="src">{t("Répertoire source (sur ce serveur)")}</label>
                <div className="inline"><input id="src" className="mono" value={v("source.path")} onChange={set("source.path")} placeholder={t("/mnt/nfs/projets")} /><button type="button" className="btn" style={{ flex: "none" }} onClick={() => setPicker(true)}>{t("Parcourir")}</button></div>
                <div className="hint">{t("Montage NFS en lecture seule recommandé : ro,hard,nconnect=8. Un partage SMB/CIFS se monte de la même façon (mount -t cifs).")}</div>{err("source.path")}{err("source")}
              </div>
            )}
            {s3src && (
              <>
                <div className="field"><label htmlFor="sep">{t("Endpoint du S3 source")}</label><input id="sep" value={s3v("endpoint")} onChange={setS3("endpoint")} placeholder={t("https://ancien-s3.exemple.local (vide : AWS)")} />{err("source.s3.endpoint")}{err("source")}</div>
                <div className="grid-2">
                  <div className="field"><label htmlFor="sbk">{t("Bucket source")}</label><input id="sbk" value={s3v("bucket")} onChange={setS3("bucket")} />{err("source.s3.bucket")}</div>
                  <div className="field"><label htmlFor="spf">{t("Préfixe source")}</label><input id="spf" value={s3v("prefix")} onChange={setS3("prefix")} placeholder={t("(tout le bucket)")} /><div className="hint">{t("Ce qui est sous ce préfixe est copié sous le préfixe de la destination.")}</div></div>
                  <div className="field"><label htmlFor="scred">{t("Identifiants de la source")}</label>
                    <select id="scred" value={s3v("credentials")} onChange={setS3("credentials")}>{credOptions.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
                    <div className="hint">{t("Lecture seule suffit : s3:ListBucket et s3:GetObject.")}</div>{err("source.s3.credentials")}
                  </div>
                  <div className="field"><label htmlFor="srg">{t("Région")}</label><input id="srg" value={s3v("region")} onChange={setS3("region")} /></div>
                  <div className="field"><label htmlFor="sca">{t("Certificat de CA interne")}</label><input id="sca" className="mono" value={s3v("ca_bundle")} onChange={setS3("ca_bundle")} placeholder="/etc/pki/tls/certs/ca-interne.pem" /></div>
                </div>
              </>
            )}
            <div className="grid-2">
              <div className="field"><label htmlFor="age">{s3src ? t("Ignorer les objets modifiés depuis moins de") : t("Ignorer les fichiers modifiés depuis moins de")}</label><input id="age" value={v("source.min_age")} onChange={set("source.min_age")} placeholder="15m" /><div className="hint">{t("Exemples : 30s, 15m, 1h. Vide : aucun délai.")}</div>{err("source.min_age")}</div>
              {!s3src && (
                <div className="field"><label htmlFor="links">{t("Liens symboliques")}</label>
                  <select id="links" value={p.source.follow_symlinks ? "1" : "0"} onChange={(e) => setP(setIn(p, "source.follow_symlinks", e.target.value === "1"))}><option value="0">{t("Ignorer et signaler")}</option><option value="1">{t("Suivre")}</option></select>
                </div>
              )}
            </div>
            <div className="field"><label htmlFor="excl">{t("Exclusions")}</label><Chips id="excl" values={p.source.exclude || []} onChange={(x) => setP(setIn(p, "source.exclude", x))} placeholder={t("Ajouter un motif (Entrée)")} /><div className="hint">{t("*.tmp exclut tous les .tmp ; .snapshot exclut le dossier et son contenu.")}</div></div>
          </section>

          <section className="card" aria-labelledby="h-dst">
            <h2 id="h-dst">{t("2. Destination S3")}</h2>
            <div className="field"><label htmlFor="ep">Endpoint</label><input id="ep" value={v("destination.endpoint")} onChange={set("destination.endpoint")} placeholder={t("https://s3.exemple.local (vide : AWS)")} />{err("destination.endpoint")}</div>
            <div className="grid-2">
              <div className="field"><label htmlFor="bk">Bucket</label><input id="bk" value={v("destination.bucket")} onChange={set("destination.bucket")} />{err("destination.bucket")}</div>
              <div className="field"><label htmlFor="pf">{t("Préfixe")}</label><input id="pf" value={v("destination.prefix")} onChange={set("destination.prefix")} placeholder={t("projets/")} /></div>
              <div className="field"><label htmlFor="cred">{t("Identifiants")}</label>
                <select id="cred" value={v("destination.credentials")} onChange={set("destination.credentials")}>{credOptions.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
                <div className="hint">{t("Les clés s'ajoutent dans Administration › Secrets.")}</div>{err("destination.credentials")}
              </div>
              <div className="field"><label htmlFor="ca">{t("Certificat de CA interne")}</label><input id="ca" className="mono" value={v("destination.ca_bundle")} onChange={set("destination.ca_bundle")} placeholder="/etc/pki/tls/certs/ca-interne.pem" /></div>
              <div className="field"><label htmlFor="rg">{t("Région")}</label><input id="rg" value={v("destination.region")} onChange={set("destination.region")} /></div>
              <div className="field"><label htmlFor="sc">{t("Classe de stockage")}</label><input id="sc" value={v("destination.storage_class")} onChange={set("destination.storage_class")} placeholder={t("(défaut du bucket)")} /></div>
            </div>
          </section>

          <Fold id="h-net" title={t("3. Réseau")} open={!isNew} error={Object.keys(errors).some((k) => k.startsWith("network"))}
            summary={v("network.proxy") ? t("proxy {proxy}", { proxy: v("network.proxy") }) : t("connexion directe, sans proxy")}>
            <div className="grid-2">
              <div className="field"><label htmlFor="px">{t("Proxy HTTP(S)")}</label><input id="px" value={v("network.proxy")} onChange={set("network.proxy")} placeholder={t("http://proxy.exemple.local:8080")} /></div>
              <div className="field"><label htmlFor="pxc">{t("Identifiant proxy")}</label>
                <select id="pxc" value={v("network.proxy_credentials")} onChange={set("network.proxy_credentials")}><option value="">{t("Aucun")}</option>{secrets.map((s) => <option key={s} value={`ref:${s}`}>{s} {t("(coffre chiffré)")}</option>)}</select>{err("network.proxy_credentials")}
              </div>
            </div>
            <div className="field"><label htmlFor="np">{t("Sans proxy pour")}</label><Chips id="np" values={p.network?.no_proxy || []} onChange={(x) => setP(setIn(p, "network.no_proxy", x))} placeholder={t("10.0.0.0/8, *.domaine…")} /><div className="hint">{t("Adresses, réseaux CIDR ou domaines (*.domaine, .domaine).")}</div></div>
          </Fold>

          <section className="card" aria-labelledby="h-cp">
            <h2 id="h-cp">{t("4. Copie")}</h2>
            <fieldset style={{ border: 0, margin: 0, padding: 0 }}>
              <legend className="label">{t("Vérification d'intégrité")}</legend>
              <div className="choices">
                {[["none", t("Aucune"), t("MD5 des parts seul")], ["size", t("Taille"), t("+ contrôle de taille")], ["sha256", "SHA-256", t("recommandé")], ["download", t("Relecture"), t("double le trafic")]].map(([k, label, s]) => (
                  <label key={k} className={verify === k ? "choice on" : "choice"}>
                    <span><input type="radio" name="verify" checked={verify === k} onChange={() => setP(setIn(p, "copy.verify", k))} style={{ marginRight: 6 }} />{label}</span><small>{s}</small>
                  </label>
                ))}
              </div>
            </fieldset>
            <div className="grid-3">
              <div className="field"><label htmlFor="wk">{t("Fichiers en parallèle")}</label><input id="wk" type="number" min={1} max={256} value={v("copy.workers")} onChange={setNum("copy.workers")} />{err("copy.workers")}</div>
              <div className="field"><label htmlFor="pc">{t("Parts par fichier")}</label><input id="pc" type="number" min={1} max={64} value={v("copy.part_concurrency")} onChange={setNum("copy.part_concurrency")} />{err("copy.part_concurrency")}</div>
              <div className="field"><label htmlFor="ps">{t("Taille de part")}</label><input id="ps" value={v("copy.part_size")} onChange={set("copy.part_size")} /><div className="hint">{t("Agrandie seule pour les très gros fichiers.")}</div>{err("copy.part_size")}</div>
              <div className="field"><label htmlFor="ow">{t("Objet déjà présent")}</label>
                <select id="ow" value={v("copy.overwrite") || "if-different"} onChange={set("copy.overwrite")}><option value="if-different">{t("Remplacer s'il diffère")}</option><option value="never">{t("Ne jamais remplacer")}</option><option value="always">{t("Toujours remplacer")}</option></select>
              </div>
              <div className="field"><label htmlFor="rt">{t("Débit hors plages")}</label><input id="rt" value={v("copy.rate")} onChange={set("copy.rate")} placeholder={t("illimité")} /><div className="hint">{t("Ex. 200MB/s ou 200Mo/s (toujours avec l'unité) ; vide : illimité. Modifiable pendant la copie.")}</div>{err("copy.rate")}</div>
              <div className="field"><label htmlFor="mb">{t("Budget mémoire")}</label><input id="mb" value={v("copy.memory_budget")} onChange={set("copy.memory_budget")} />{err("copy.memory_budget")}</div>
            </div>
            {err("copy")}
          </section>

          <Fold id="h-log" title={t("5. Dates, suivi et journal")} open={!isNew} error={Object.keys(errors).some((k) => k.startsWith("logs"))}
            summary={t("journal « {level} », {lang}", { level: LOG_LEVELS[v("logs.level") || "normal"]?.label || "", lang: v("logs.lang") === "en" ? "English" : t("en français") })}>
            <label className="check" style={{ alignItems: "flex-start" }}>
              <input type="checkbox" checked={v("copy.preserve_metadata") !== "false"} onChange={(e) => setP(setIn(p, "copy.preserve_metadata", e.target.checked))} style={{ marginTop: 3 }} />
              <span>{t("Conserver les dates d'origine, le propriétaire et les droits")}
                <span className="hint" style={{ display: "block", fontWeight: 400 }}>
                  {t("S3 date chaque objet du jour de son envoi (Last-Modified, non modifiable). La date de modification d'origine est toujours gardée dans les métadonnées de l'objet (x-amz-meta-mtime, format compatible rclone). Cochée, cette option garde aussi la date de création (si le système de fichiers la fournit), le dernier accès, le propriétaire et les droits.")}
                </span>
              </span>
            </label>
            <label className="check" style={{ alignItems: "flex-start" }}>
              <input type="checkbox" checked={v("tracking.search_index") !== "false"} onChange={(e) => setP(setIn(p, "tracking.search_index", e.target.checked))} style={{ marginTop: 3 }} />
              <span>{t("Index de recherche des fichiers")}
                <span className="hint" style={{ display: "block", fontWeight: 400 }}>
                  {t("Retrouve un fichier en un instant parmi des millions. Construit en arrière-plan après le scan, à partir de 100 000 fichiers ; compter 60 à 150 Mio de disque sur le serveur par million de fichiers. Décoché, l'index est effacé et la recherche est plus lente.")}
                </span>
              </span>
            </label>
            <div className="grid-2">
              <div className="field"><label htmlFor="lv">{t("Niveau du journal d'activité")}</label>
                <select id="lv" value={v("logs.level") || "normal"} onChange={set("logs.level")}>
                  {Object.entries(LOG_LEVELS).map(([k, l]) => <option key={k} value={k}>{l.label}</option>)}
                </select>
                <div className="hint">{LOG_LEVELS[v("logs.level") || "normal"]?.hint}{t(". Consultable ensuite dans la tâche, onglet Journal.")}</div>
              </div>
              <div className="field"><label htmlFor="kr">{t("Lancements gardés dans l'historique")}</label>
                <input id="kr" type="number" min={1} max={1000} value={v("logs.keep_runs") || "30"} onChange={setNum("logs.keep_runs")} />
                <div className="hint">{t("Journaux et rapports des lancements plus anciens supprimés. L'heure de copie de chaque fichier reste toujours consultable.")}</div>
                {err("logs.keep_runs")}
              </div>
              <div className="field"><label htmlFor="lms">{t("Taille d'un fichier de journal")}</label>
                <input id="lms" value={v("logs.max_size")} onChange={set("logs.max_size")} placeholder="50MiB" />
                <div className="hint">{t("Au-delà, il est compressé (environ 10 fois plus petit) et un nouveau commence.")}</div>
                {err("logs.max_size")}
              </div>
              <div className="field"><label htmlFor="lmf">{t("Fichiers de journal gardés par lancement")}</label>
                <input id="lmf" type="number" min={1} max={1000} value={v("logs.max_files") || "10"} onChange={setNum("logs.max_files")} />
                <div className="hint">{t("Grosses copies au niveau « Détaillé » : environ 150 octets par fichier copié. L'historique des incidents de chaque fichier (onglet Fichiers, fiche du fichier) est gardé à part, sans limite.")}</div>
                {err("logs.max_files")}
              </div>
              <div className="field"><label htmlFor="llang">{t("Langue du journal")}</label>
                <select id="llang" value={v("logs.lang")} onChange={set("logs.lang")}>
                  <option value="">{t("Français (par défaut)")}</option>
                  <option value="en">English</option>
                </select>
                <div className="hint">{t("Langue des lignes écrites dans le journal et de l'historique des fichiers. L'interface, elle, suit la langue de chaque utilisateur.")}</div>
                {err("logs.lang")}
              </div>
            </div>
          </Fold>
          <Fold id="h-res" title={t("6. Coupures et reprise")} open={!isNew} error={Object.keys(errors).some((k) => k.startsWith("resilience"))}
            summary={(v("resilience.source_unavailable") || "wait") === "wait" && (v("resilience.s3_unavailable") || "wait") === "wait"
              ? t("attendre le retour de la source ou du S3 (au plus {d}), reprise automatique", { d: v("resilience.max_wait") || "24h" })
              : t("arrêt de la tâche en cas de coupure")}>
            <p className="muted" style={{ margin: 0, fontSize: 13 }}>
              {t("Pendant une coupure, rien n'est compté en échec : les fichiers en cours sont remis dans la file et la copie reprend à la part près, sans renvoyer ce qui est déjà sur S3.")}
            </p>
            <div className="grid-2">
              <div className="field"><label htmlFor="su">{t("Si la source ne répond plus")}</label>
                <select id="su" value={v("resilience.source_unavailable") || "wait"} onChange={set("resilience.source_unavailable")}>
                  <option value="wait">{t("Attendre son retour, puis reprendre seul")}</option>
                  <option value="stop">{t("Arrêter la tâche (reprise manuelle)")}</option>
                </select>
                <div className="hint">{t("Serveur NFS arrêté, partage démonté, réseau coupé, montage figé.")}</div>
              </div>
              <div className="field"><label htmlFor="s3u">{t("Si le stockage S3 ne répond plus")}</label>
                <select id="s3u" value={v("resilience.s3_unavailable") || "wait"} onChange={set("resilience.s3_unavailable")}>
                  <option value="wait">{t("Attendre son retour, puis reprendre seul")}</option>
                  <option value="stop">{t("Arrêter la tâche (reprise manuelle)")}</option>
                </select>
                <div className="hint">{t("Maintenance, panne, coupure réseau ou proxy.")}</div>
              </div>
              <div className="field"><label htmlFor="ce">{t("Vérifier toutes les")}</label>
                <input id="ce" value={v("resilience.check_every") || "30s"} onChange={set("resilience.check_every")} />
                <div className="hint">{t("Pendant une coupure, et pour surveiller la source pendant la copie. De 1s à 1h.")}</div>{err("resilience.check_every")}
              </div>
              <div className="field"><label htmlFor="mw">{t("Attendre au plus")}</label>
                <input id="mw" value={v("resilience.max_wait") || "24h"} onChange={set("resilience.max_wait")} />
                <div className="hint">{t("Ensuite la tâche s'arrête (reprenable). 0 : attendre sans limite.")}</div>{err("resilience.max_wait")}
              </div>
              <div className="field"><label htmlFor="ar">{t("Après un redémarrage ou un plantage du serveur any2s3")}</label>
                <select id="ar" value={v("resilience.after_restart") || "auto"} onChange={set("resilience.after_restart")}>
                  <option value="auto">{t("Reprendre automatiquement")}</option>
                  <option value="manual">{t("Attendre une reprise manuelle")}</option>
                </select>
                <div className="hint">{t("Dans les deux cas, la copie repart de là où elle s'était arrêtée.")}</div>
              </div>
              <div className="field"><label htmlFor="rp">{t("Nouvelles tentatives des fichiers en échec")}</label>
                <input id="rp" type="number" min={0} max={10} value={v("resilience.retry_passes") || "1"} onChange={setNum("resilience.retry_passes")} />
                <div className="hint">{t("Passes en fin de copie sur les fichiers en échec (fichier verrouillé, erreur ponctuelle…).")}</div>{err("resilience.retry_passes")}
              </div>
            </div>
            <label className="check" style={{ alignItems: "flex-start" }}>
              <input type="checkbox" checked={v("resilience.quick_resume") !== "false"} onChange={(e) => setP(setIn(p, "resilience.quick_resume", e.target.checked))} style={{ marginTop: 3 }} />
              <span>{t("Reprise rapide")}
                <span className="hint" style={{ display: "block", fontWeight: 400 }}>
                  {t("Après une interruption, reprendre avec la liste du dernier scan complet, sans re-parcourir toute la source (des heures sur des millions de fichiers). Les fichiers apparus entre-temps sont pris en compte au lancement complet suivant ; un fichier modifié entre-temps est détecté et recopié.")}
                </span>
              </span>
            </label>
          </Fold>
          {/* barre d'actions toujours visible en bas du formulaire */}
          <div className="form-actions" role="group" aria-label={t("Actions du profil")}>
            <button className={dirty || isNew ? "btn primary" : "btn"} onClick={save} disabled={saving}>{dirty || isNew ? t("Enregistrer") : t("Enregistré")}</button>
            <button className="btn" onClick={test} disabled={testing}>
              {testing ? <><span className="spinner" aria-hidden="true" />{t("Test en cours…")}</> : probe ? t("Relancer le test") : t("Tester")}
            </button>
            <span className="muted form-state">{dirty ? t("Modifications non enregistrées") : isNew ? t("Pas encore enregistré") : t("Tout est enregistré")}</span>
          </div>
          {!isNew && <div><ConfirmButton label={t("Supprimer ce profil")} confirm={t("Supprimer le profil {name} ? Les objets déjà copiés sur S3 ne sont pas touchés.", { name })} onConfirm={remove} /></div>}
        </div>

        <aside className="col-1">
          <section className="card" aria-labelledby="h-test" ref={testCard}>
            <div className="card-head">
              <h2 id="h-test">{t("Test de connexion")}</h2>
            </div>
            {!probe && !testing && (
              <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                {t("Bouton « Tester » en bas du formulaire : vérifie pas à pas la source, l'adresse du S3 (DNS, port, TLS), le proxy, les identifiants, les droits sur le bucket et le contrôle d'intégrité. Chaque étape échoue en quelques secondes au plus, avec un conseil pour corriger.")}
                {dirty && t(" Le profil sera d'abord enregistré.")}
              </p>
            )}
            {probe && (
              <>
                {!probe.done && (
                  <div className="summary-line run" role="status">
                    <span className="spinner" aria-hidden="true" />
                    {probe.steps.find((x) => x.id === probe.current)?.label || t("Test en cours")}… ({dur(probe.elapsed)})
                  </div>
                )}
                {probe.done && (
                  <div className={probe.ok ? "summary-line ok" : "summary-line bad"} role="status">
                    <Icon name={probe.ok ? "check" : "x"} />
                    {probe.ok
                      ? (probe.warnings ? t("Tout est prêt : la copie peut être lancée ({n} {points} à vérifier)", { n: probe.warnings, points: plural(probe.warnings, t("point"), t("points")) }) : t("Tout est prêt : la copie peut être lancée"))
                      : t("{n} {problems} à corriger", { n: probe.failures, problems: plural(probe.failures, t("problème"), t("problèmes")) })}
                    <span style={{ marginLeft: "auto", fontWeight: 400 }}>{dur(probe.elapsed)}</span>
                  </div>
                )}
                <ul className="probe">
                  {probe.steps.map((x) => (
                    <li key={x.id} className={x.status}>
                      <StepIcon status={x.status} />
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <div className="what">{x.label}{x.ms !== null && x.ms >= 0 && x.status !== "skip" && <span className="ms">{x.ms < 1000 ? `${x.ms} ms` : dur(x.ms / 1000)}</span>}</div>
                        {x.detail && <div className="detail">{x.detail}</div>}
                        {x.hint && <div className="advice"><strong>{t("Conseil :")}</strong> {x.hint}</div>}
                      </div>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
        </aside>
      </div>
      {picker && <PathPicker initial={p.source.path || ""} onPick={(x) => setP(setIn(p, "source.path", x))} onClose={() => setPicker(false)} />}
    </>
  );
}
