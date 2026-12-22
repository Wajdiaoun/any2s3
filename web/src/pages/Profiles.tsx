import { ChangeEvent, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, ProfileData, ProfileSummary } from "../api";
import { can, useMe } from "../App";
import { Icon, Status, usePoll, useToast } from "../components/ui";
import { t } from "../i18n";

export default function Profiles() {
  const me = useMe();
  const toast = useToast();
  const nav = useNavigate();
  const [params] = useSearchParams();
  const { data, reload } = usePoll<ProfileSummary[]>("/api/profiles", 5000);
  const fileRef = useRef<HTMLInputElement>(null);
  const [conflict, setConflict] = useState<string | null>(null);

  useEffect(() => {
    if (params.get("import") && fileRef.current) fileRef.current.click();
  }, [params]);

  const doImport = async (text: string, overwrite = false) => {
    try {
      const p = await api.post<ProfileData>("/api/profiles/import", { yaml: text, overwrite });
      toast(t("Profil « {name} » importé", { name: p.name }));
      setConflict(null);
      reload();
      nav(`/profiles/${p.name}/edit`);
    } catch (e) {
      const err = e as { status?: number; message: string };
      if (err.status === 409) setConflict(text);
      else toast(err.message, true);
    }
  };

  const onFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0];
    e.target.value = "";
    if (f) doImport(await f.text());
  };

  return (
    <>
      <header className="page-head">
        <div><h1>{t("Profils et tâches")}</h1><p>{t("Un profil décrit une copie ; il s'exporte en YAML, sans aucun secret.")}</p></div>
        {can(me, "operator") && (
          <div className="btn-row">
            <button className="btn" onClick={() => fileRef.current?.click()}>{t("Importer un profil YAML")}</button>
            <input ref={fileRef} type="file" accept=".yaml,.yml,text/yaml" className="sr-only" onChange={onFile} aria-label={t("Fichier YAML à importer")} />
            <Link className="btn primary" to="/profiles/new"><Icon name="plus" />{t("Nouveau profil")}</Link>
          </div>
        )}
      </header>
      {conflict && (
        <div className="banner warn" role="alert">
          <span style={{ flex: "1 1 300px" }}>{t("Un profil du même nom existe déjà.")}</span>
          <button className="btn small" onClick={() => setConflict(null)}>{t("Annuler")}</button>
          <button className="btn small primary" onClick={() => doImport(conflict, true)}>{t("Remplacer")}</button>
        </div>
      )}
      <section className="card flush">
        <div className="table-wrap">
          <table className="t" style={{ minWidth: 820 }}>
            <thead><tr>
              <th scope="col" style={{ width: "22%" }}>{t("Profil")}</th>
              <th scope="col" style={{ width: "30%" }}>{t("Source")}</th>
              <th scope="col" style={{ width: "24%" }}>{t("Destination")}</th>
              <th scope="col" style={{ width: "12%" }}>{t("Statut")}</th>
              <th scope="col" style={{ width: "12%" }}><span className="sr-only">{t("Actions")}</span></th>
            </tr></thead>
            <tbody>
              {(data || []).map((p) => (
                <tr key={p.name}>
                  <th scope="row" style={{ fontWeight: 600 }}><Link to={`/jobs/${p.name}`} style={{ color: "var(--ink)" }}>{p.name}</Link></th>
                  <td className="mono">{p.invalid ? <span style={{ color: "var(--bad-ink)" }}>{t("profil illisible : {error}", { error: p.invalid })}</span> : p.source}</td>
                  <td className="mono">{p.bucket}/{p.prefix}<div className="muted">{p.endpoint || "AWS"}</div></td>
                  <td>{p.job && <Status status={p.job.status} />}</td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    {can(me, "operator") && <Link to={`/profiles/${p.name}/edit`} style={{ fontWeight: 600, fontSize: 13, marginRight: 12 }}>{t("Modifier")}</Link>}
                    {!p.invalid && <Link to={`/profiles/${p.name}/planning`} style={{ fontWeight: 600, fontSize: 13, marginRight: 12 }}>{t("Planning")}</Link>}
                    <a href={`/api/profiles/${p.name}/export`} style={{ fontWeight: 600, fontSize: 13 }}>YAML</a>
                  </td>
                </tr>
              ))}
              {data && !data.length && <tr><td colSpan={5} className="empty">{t("Aucun profil pour l'instant.")}</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}
