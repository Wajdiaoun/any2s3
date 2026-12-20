import { KeyboardEvent, ReactNode, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError, Check, ProfileData } from "../api";
import { ConfirmButton, Icon, PathPicker, useToast } from "../components/ui";

const EMPTY: ProfileData = {
  name: "",
  source: { path: "", follow_symlinks: false, min_age: "15m", exclude: ["*.tmp", ".snapshot"] },
  destination: { endpoint: "", bucket: "", prefix: "", credentials: "", region: "us-east-1" },
  network: { proxy: "", proxy_credentials: "", no_proxy: [] },
  copy: { workers: 8, part_concurrency: 4, part_size: "64MiB", verify: "sha256", overwrite: "if-different", rate: "", memory_budget: "1GiB" },
  schedule: { timezone: "Europe/Paris", windows: [] },
};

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
  return {
    ...p,
    source: strip(p.source) as ProfileData["source"],
    destination: strip(p.destination) as ProfileData["destination"],
    network: strip(p.network) as ProfileData["network"],
    copy: strip(p.copy) as ProfileData["copy"],
  };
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
        <span key={v} className="chip">{v}<button type="button" aria-label={`Retirer ${v}`} onClick={() => onChange(values.filter((x) => x !== v))}>×</button></span>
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
  const [checks, setChecks] = useState<Check[] | null>(null);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api.get<{ name: string }[]>("/api/secrets").then((l) => setSecrets(l.map((s) => s.name))).catch(() => undefined);
    if (!isNew) {
      api.get<ProfileData>(`/api/profiles/${encodeURIComponent(name!)}`)
        .then((d) => {
          // profil existant : aucune valeur par défaut injectée (un champ absent reste absent)
          setP({ ...d, source: { follow_symlinks: false, ...d.source, exclude: d.source.exclude || [] }, destination: { ...d.destination },
                 network: { ...d.network, no_proxy: d.network?.no_proxy || [] }, copy: { ...d.copy }, schedule: d.schedule });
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
  const setNum = (path: Path) => (e: { target: { value: string } }) => setP((cur) => setIn(cur, path, e.target.value === "" ? undefined : Number(e.target.value)));
  const err = (loc: string): ReactNode => errors[loc] ? <div className="error-text">{errors[loc]}</div> : null;

  const save = async (): Promise<boolean> => {
    const target = isNew ? p.name.trim() : name!;
    if (!target) { setErrors({ name: "Nom requis" }); return false; }
    setSaving(true);
    try {
      await api.put(`/api/profiles/${encodeURIComponent(target)}`, clean({ ...p, name: target }));
      setErrors({});
      toast("Profil enregistré");
      if (isNew) nav(`/profiles/${target}/edit`, { replace: true });
      return true;
    } catch (e) {
      const ae = e as ApiError;
      const map: Record<string, string> = {};
      for (const d of ae.details || []) map[d.loc] = d.msg;
      setErrors(map);
      toast(ae.details?.length ? "Le profil contient des erreurs : voir les champs en rouge" : ae.message, true);
      return false;
    } finally {
      setSaving(false);
    }
  };

  const test = async () => {
    if (!(await save())) return;
    setTesting(true);
    setChecks(null);
    try {
      const r = await api.post<{ checks: Check[] }>(`/api/profiles/${encodeURIComponent(isNew ? p.name : name!)}/test`);
      setChecks(r.checks);
    } catch (e) {
      toast((e as Error).message, true);
    } finally {
      setTesting(false);
    }
  };

  const remove = async () => {
    try {
      await api.del(`/api/profiles/${encodeURIComponent(name!)}`);
      toast("Profil supprimé (le journal de la tâche est conservé)");
      nav("/profiles");
    } catch (e) {
      toast((e as Error).message, true);
    }
  };

  if (!loaded) return <div className="muted">Chargement…</div>;
  const verify = v("copy.verify") || "sha256";
  const credOptions = [["", "Chaîne AWS par défaut (~/.aws, rôle)"], ["env", "Variables d'environnement du service"], ...secrets.map((s) => [`ref:${s}`, `${s} (coffre chiffré)`])];

  return (
    <>
      <div className="crumbs"><Link to="/profiles">Profils</Link> / {isNew ? "Nouveau" : name}</div>
      <header className="page-head">
        <div>
          <h1>{isNew ? "Nouveau profil" : `Profil ${name}`}</h1>
          <p>Aucun secret n'est stocké dans le profil : les clés restent dans le coffre chiffré du serveur.</p>
        </div>
        <div className="btn-row">
          {!isNew && <a className="btn" href={`/api/profiles/${name}/export`}>Exporter YAML</a>}
          {!isNew && <Link className="btn" to={`/profiles/${name}/planning`}><Icon name="cal" />Planning</Link>}
          <button className="btn primary" onClick={save} disabled={saving}>Enregistrer</button>
        </div>
      </header>

      <div className="row">
        <div className="col-2">
          {isNew && (
            <div className="banner ok" role="note" style={{ marginBottom: 16 }}>Le planning (pauses et limites de débit par plage horaire) se règle juste après l'enregistrement : bouton « Planning » en haut de cette page, ou menu « Planning ».</div>
          )}
          {isNew && (
            <section className="card">
              <div className="field"><label htmlFor="name">Nom du profil</label><input id="name" value={p.name} onChange={set("name")} placeholder="projets-marseille" /><div className="hint">Lettres, chiffres, . _ - ; ce nom identifie aussi la tâche.</div>{err("name")}</div>
            </section>
          )}
          <section className="card" aria-labelledby="h-src">
            <h2 id="h-src">1. Source</h2>
            <div className="field">
              <label htmlFor="src">Répertoire source (sur ce serveur)</label>
              <div className="inline"><input id="src" className="mono" value={v("source.path")} onChange={set("source.path")} placeholder="/mnt/nfs/projets" /><button type="button" className="btn" style={{ flex: "none" }} onClick={() => setPicker(true)}>Parcourir</button></div>
              <div className="hint">Montage NFS en lecture seule recommandé : ro,hard,nconnect=8</div>{err("source.path")}
            </div>
            <div className="grid-2">
              <div className="field"><label htmlFor="age">Ignorer les fichiers modifiés depuis moins de</label><input id="age" value={v("source.min_age")} onChange={set("source.min_age")} placeholder="15m" /><div className="hint">Exemples : 30s, 15m, 1h. Vide : aucun délai.</div>{err("source.min_age")}</div>
              <div className="field"><label htmlFor="links">Liens symboliques</label>
                <select id="links" value={p.source.follow_symlinks ? "1" : "0"} onChange={(e) => setP(setIn(p, "source.follow_symlinks", e.target.value === "1"))}><option value="0">Ignorer et signaler</option><option value="1">Suivre</option></select>
              </div>
            </div>
            <div className="field"><label htmlFor="excl">Exclusions</label><Chips id="excl" values={p.source.exclude || []} onChange={(x) => setP(setIn(p, "source.exclude", x))} placeholder="Ajouter un motif (Entrée)" /><div className="hint">*.tmp exclut tous les .tmp ; .snapshot exclut le dossier et son contenu.</div></div>
          </section>

          <section className="card" aria-labelledby="h-dst">
            <h2 id="h-dst">2. Destination S3</h2>
            <div className="field"><label htmlFor="ep">Endpoint</label><input id="ep" value={v("destination.endpoint")} onChange={set("destination.endpoint")} placeholder="https://s3.exemple.local (vide : AWS)" />{err("destination.endpoint")}</div>
            <div className="grid-2">
              <div className="field"><label htmlFor="bk">Bucket</label><input id="bk" value={v("destination.bucket")} onChange={set("destination.bucket")} />{err("destination.bucket")}</div>
              <div className="field"><label htmlFor="pf">Préfixe</label><input id="pf" value={v("destination.prefix")} onChange={set("destination.prefix")} placeholder="projets/" /></div>
              <div className="field"><label htmlFor="cred">Identifiants</label>
                <select id="cred" value={v("destination.credentials")} onChange={set("destination.credentials")}>{credOptions.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
                <div className="hint">Les clés s'ajoutent dans Administration › Secrets.</div>{err("destination.credentials")}
              </div>
              <div className="field"><label htmlFor="ca">Certificat de CA interne</label><input id="ca" className="mono" value={v("destination.ca_bundle")} onChange={set("destination.ca_bundle")} placeholder="/etc/pki/tls/certs/ca-interne.pem" /></div>
              <div className="field"><label htmlFor="rg">Région</label><input id="rg" value={v("destination.region")} onChange={set("destination.region")} /></div>
              <div className="field"><label htmlFor="sc">Classe de stockage</label><input id="sc" value={v("destination.storage_class")} onChange={set("destination.storage_class")} placeholder="(défaut du bucket)" /></div>
            </div>
          </section>

          <section className="card" aria-labelledby="h-net">
            <h2 id="h-net">3. Réseau</h2>
            <div className="grid-2">
              <div className="field"><label htmlFor="px">Proxy HTTP(S)</label><input id="px" value={v("network.proxy")} onChange={set("network.proxy")} placeholder="http://proxy.exemple.local:8080" /></div>
              <div className="field"><label htmlFor="pxc">Identifiant proxy</label>
                <select id="pxc" value={v("network.proxy_credentials")} onChange={set("network.proxy_credentials")}><option value="">Aucun</option>{secrets.map((s) => <option key={s} value={`ref:${s}`}>{s} (coffre chiffré)</option>)}</select>{err("network.proxy_credentials")}
              </div>
            </div>
            <div className="field"><label htmlFor="np">Sans proxy pour</label><Chips id="np" values={p.network?.no_proxy || []} onChange={(x) => setP(setIn(p, "network.no_proxy", x))} placeholder="10.0.0.0/8, *.domaine…" /><div className="hint">Adresses, réseaux CIDR ou domaines (*.domaine, .domaine).</div></div>
          </section>

          <section className="card" aria-labelledby="h-cp">
            <h2 id="h-cp">4. Copie</h2>
            <fieldset style={{ border: 0, margin: 0, padding: 0 }}>
              <legend className="label">Vérification d'intégrité</legend>
              <div className="choices">
                {[["none", "Aucune", "MD5 des parts seul"], ["size", "Taille", "+ contrôle de taille"], ["sha256", "SHA-256", "recommandé"], ["download", "Relecture", "double le trafic"]].map(([k, t, s]) => (
                  <label key={k} className={verify === k ? "choice on" : "choice"}>
                    <span><input type="radio" name="verify" checked={verify === k} onChange={() => setP(setIn(p, "copy.verify", k))} style={{ marginRight: 6 }} />{t}</span><small>{s}</small>
                  </label>
                ))}
              </div>
            </fieldset>
            <div className="grid-3">
              <div className="field"><label htmlFor="wk">Fichiers en parallèle</label><input id="wk" type="number" min={1} max={256} value={v("copy.workers")} onChange={setNum("copy.workers")} />{err("copy.workers")}</div>
              <div className="field"><label htmlFor="pc">Parts par fichier</label><input id="pc" type="number" min={1} max={64} value={v("copy.part_concurrency")} onChange={setNum("copy.part_concurrency")} />{err("copy.part_concurrency")}</div>
              <div className="field"><label htmlFor="ps">Taille de part</label><input id="ps" value={v("copy.part_size")} onChange={set("copy.part_size")} /><div className="hint">Agrandie seule pour les très gros fichiers.</div>{err("copy.part_size")}</div>
              <div className="field"><label htmlFor="ow">Objet déjà présent</label>
                <select id="ow" value={v("copy.overwrite") || "if-different"} onChange={set("copy.overwrite")}><option value="if-different">Remplacer s'il diffère</option><option value="never">Ne jamais remplacer</option><option value="always">Toujours remplacer</option></select>
              </div>
              <div className="field"><label htmlFor="rt">Débit hors plages</label><input id="rt" value={v("copy.rate")} onChange={set("copy.rate")} placeholder="illimité" /><div className="hint">Ex. 200MB/s ; vide : illimité.</div>{err("copy.rate")}</div>
              <div className="field"><label htmlFor="mb">Budget mémoire</label><input id="mb" value={v("copy.memory_budget")} onChange={set("copy.memory_budget")} />{err("copy.memory_budget")}</div>
            </div>
            {err("copy")}
          </section>
          {!isNew && <div><ConfirmButton label="Supprimer ce profil" confirm={`Supprimer le profil ${name} ? Les objets déjà copiés sur S3 ne sont pas touchés.`} onConfirm={remove} /></div>}
        </div>

        <aside className="col-1">
          <section className="card" aria-labelledby="h-test">
            <div className="card-head"><h2 id="h-test">Test de connexion</h2><button className="btn small" onClick={test} disabled={testing}>{testing ? "Test…" : checks ? "Relancer" : "Tester"}</button></div>
            {!checks && !testing && <p className="muted" style={{ margin: 0, fontSize: 13 }}>Enregistre le profil, puis vérifie la source, l'accès S3 à travers le proxy, l'écriture et le contrôle d'intégrité.</p>}
            {checks && (
              <ul className="checks">
                {checks.map((c) => (
                  <li key={c.name}><Icon name={c.ok ? "check" : "x"} color={c.ok ? "#1E7F4F" : "#B42318"} label={c.ok ? "Réussi" : "Échec"} /><span>{c.name}{c.detail && <span className="muted"> · {c.detail}</span>}</span></li>
                ))}
              </ul>
            )}
          </section>
        </aside>
      </div>
      {picker && <PathPicker initial={p.source.path} onPick={(x) => setP(setIn(p, "source.path", x))} onClose={() => setPicker(false)} />}
    </>
  );
}
