import { FormEvent, useState } from "react";
import { api, Role } from "../api";
import { useMe } from "../App";
import { usePoll, useToast } from "../components/ui";
import { LOCALE, t } from "../i18n";

interface UserRow { username: string; role: Role; created: number }
interface AuditRow { at: number; username: string | null; action: string; target: string | null; detail: Record<string, unknown> | null }

const ACTIONS: Record<string, string> = {
  login: t("connexion"), login_failed: t("connexion refusée"), login_locked: t("compte verrouillé"),
  profile_create: t("profil créé"), profile_update: t("profil modifié"), profile_delete: t("profil supprimé"), profile_import: t("profil importé"), profile_test: t("profil testé"),
  job_start: t("tâche lancée"), job_pause: t("tâche en pause"), job_resume: t("tâche reprise"), job_stop: t("tâche arrêtée"), file_retry: t("fichier relancé"),
  secret_set: t("secret enregistré"), secret_delete: t("secret supprimé"), user_create: t("utilisateur créé"), user_update: t("utilisateur modifié"), user_delete: t("utilisateur supprimé"),
};

function Users() {
  const me = useMe();
  const toast = useToast();
  const { data, reload } = usePoll<UserRow[]>("/api/users", 0);
  const [form, setForm] = useState({ username: "", password: "", role: "viewer" as Role });
  const add = async (e: FormEvent) => {
    e.preventDefault();
    try { await api.post("/api/users", form); toast(t("Utilisateur {username} créé", { username: form.username })); setForm({ username: "", password: "", role: "viewer" }); reload(); }
    catch (ex) { toast((ex as Error).message, true); }
  };
  const change = async (u: string, body: object, msg: string) => {
    try { await api.put(`/api/users/${encodeURIComponent(u)}`, body); toast(msg); reload(); }
    catch (ex) { toast((ex as Error).message, true); }
  };
  const remove = async (u: string) => {
    if (!window.confirm(t("Supprimer {u} ?", { u }))) return;
    try { await api.del(`/api/users/${encodeURIComponent(u)}`); reload(); } catch (ex) { toast((ex as Error).message, true); }
  };
  return (
    <div className="row">
      <section className="card flush col-2">
        <div className="table-wrap">
          <table className="t">
            <thead><tr><th scope="col" style={{ width: "35%" }}>{t("Utilisateur")}</th><th scope="col" style={{ width: "30%" }}>{t("Rôle")}</th><th scope="col" style={{ width: "35%" }}><span className="sr-only">{t("Actions")}</span></th></tr></thead>
            <tbody>
              {data?.map((u) => (
                <tr key={u.username}>
                  <th scope="row" style={{ fontWeight: 600 }}>{u.username}{u.username === me.username && <span className="muted"> {t("(vous)")}</span>}</th>
                  <td>
                    <select aria-label={t("Rôle de {username}", { username: u.username })} value={u.role} onChange={(e) => change(u.username, { role: e.target.value }, t("Rôle modifié"))} style={{ minHeight: 36, borderRadius: 8, border: "1px solid var(--input)", padding: "0 8px" }}>
                      <option value="viewer">{t("lecture seule")}</option><option value="operator">{t("opérateur")}</option><option value="admin">{t("administrateur")}</option>
                    </select>
                  </td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    <button className="link-btn" style={{ marginRight: 14 }} onClick={() => { const p = window.prompt(t("Nouveau mot de passe pour {username} (10 caractères min.)", { username: u.username })); if (p) change(u.username, { password: p }, t("Mot de passe changé, sessions fermées")); }}>{t("Mot de passe")}</button>
                    {u.username !== me.username && <button className="link-btn" style={{ color: "var(--bad-ink)" }} onClick={() => remove(u.username)}>{t("Supprimer")}</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <form className="card col-1" onSubmit={add} aria-labelledby="h-nu">
        <h2 id="h-nu">{t("Nouvel utilisateur")}</h2>
        <div className="field"><label htmlFor="nu">{t("Nom")}</label><input id="nu" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} required /></div>
        <div className="field"><label htmlFor="np">{t("Mot de passe")}</label><input id="np" type="password" autoComplete="new-password" minLength={10} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required /><div className="hint">{t("10 caractères minimum.")}</div></div>
        <div className="field"><label htmlFor="nr">{t("Rôle")}</label><select id="nr" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}><option value="viewer">{t("lecture seule")}</option><option value="operator">{t("opérateur (lance et pilote les tâches)")}</option><option value="admin">{t("administrateur")}</option></select></div>
        <button className="btn primary">{t("Créer")}</button>
      </form>
    </div>
  );
}

function Secrets() {
  const toast = useToast();
  const { data, reload } = usePoll<{ name: string }[]>("/api/secrets", 0);
  const [f, setF] = useState({ name: "", kind: "s3", a: "", b: "", proxy: "" });
  const add = async (e: FormEvent) => {
    e.preventDefault();
    const body = f.kind === "s3" ? { kind: "s3", access_key: f.a, secret_key: f.b } : { kind: "proxy", username: f.a, password: f.b, proxy: f.proxy };
    try { await api.put(`/api/secrets/${encodeURIComponent(f.name)}`, body); toast(t("Secret {name} enregistré", { name: f.name })); setF({ name: "", kind: f.kind, a: "", b: "", proxy: "" }); reload(); }
    catch (ex) { toast((ex as Error).message, true); }
  };
  const remove = async (n: string) => {
    if (!window.confirm(t("Supprimer le secret {n} ? Les profils qui l'utilisent ne pourront plus se connecter.", { n }))) return;
    try { await api.del(`/api/secrets/${encodeURIComponent(n)}`); reload(); } catch (ex) { toast((ex as Error).message, true); }
  };
  return (
    <div className="row">
      <section className="card flush col-2">
        <div className="card-head"><h2>{t("Secrets enregistrés")}</h2><span className="muted" style={{ fontSize: 13 }}>{t("Chiffrés (AES-256-GCM), jamais réaffichés")}</span></div>
        <div className="table-wrap">
          <table className="t">
            <thead><tr><th scope="col" style={{ width: "70%" }}>{t("Nom (référence dans les profils)")}</th><th scope="col" style={{ width: "30%" }}><span className="sr-only">{t("Actions")}</span></th></tr></thead>
            <tbody>
              {data?.map((s) => <tr key={s.name}><th scope="row" className="mono">ref:{s.name}</th><td><button className="link-btn" style={{ color: "var(--bad-ink)" }} onClick={() => remove(s.name)}>{t("Supprimer")}</button></td></tr>)}
              {data && !data.length && <tr><td colSpan={2} className="empty">{t("Aucun secret.")}</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
      <form className="card col-1" onSubmit={add} aria-labelledby="h-ns">
        <h2 id="h-ns">{t("Ajouter ou remplacer")}</h2>
        <div className="field"><label htmlFor="sn">{t("Nom")}</label><input id="sn" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} placeholder="s3-prod" required /></div>
        <div className="field"><label htmlFor="sk">{t("Type")}</label><select id="sk" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="s3">{t("Clés S3")}</option><option value="proxy">{t("Identifiant proxy")}</option></select></div>
        {f.kind === "proxy" && <div className="field"><label htmlFor="sp">{t("Adresse du proxy")}</label><input id="sp" value={f.proxy} onChange={(e) => setF({ ...f, proxy: e.target.value })} placeholder={t("http://proxy.exemple.local:8080")} required /><div className="hint">{t("L'identifiant ne sera envoyé qu'à cette adresse.")}</div></div>}
        <div className="field"><label htmlFor="sa">{f.kind === "s3" ? "Access key" : t("Utilisateur")}</label><input id="sa" autoComplete="off" value={f.a} onChange={(e) => setF({ ...f, a: e.target.value })} required /></div>
        <div className="field"><label htmlFor="sb">{f.kind === "s3" ? t("Secret key") : t("Mot de passe")}</label><input id="sb" type="password" autoComplete="new-password" value={f.b} onChange={(e) => setF({ ...f, b: e.target.value })} required /></div>
        <button className="btn primary">{t("Enregistrer")}</button>
      </form>
    </div>
  );
}

function Audit() {
  const { data } = usePoll<AuditRow[]>("/api/audit?limit=300", 10000);
  return (
    <section className="card flush">
      <div className="table-wrap">
        <table className="t" style={{ minWidth: 700 }}>
          <thead><tr><th scope="col" style={{ width: "20%" }}>{t("Date")}</th><th scope="col" style={{ width: "18%" }}>{t("Utilisateur")}</th><th scope="col" style={{ width: "22%" }}>{t("Action")}</th><th scope="col" style={{ width: "40%" }}>{t("Cible")}</th></tr></thead>
          <tbody>
            {data?.map((a, i) => (
              <tr key={i}>
                <th scope="row">{new Date(a.at * 1000).toLocaleString(LOCALE)}</th>
                <td>{a.username || "—"}</td>
                <td>{ACTIONS[a.action] || a.action}</td>
                <td className="mono">{a.target || ""}{a.detail ? ` ${JSON.stringify(a.detail)}` : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export default function Admin() {
  const [tab, setTab] = useState<"users" | "secrets" | "audit">("users");
  return (
    <>
      <header className="page-head"><div><h1>{t("Administration")}</h1><p>{t("Comptes, secrets chiffrés et journal d'audit.")}</p></div></header>
      <div className="tabs" role="tablist">
        {([["users", t("Utilisateurs")], ["secrets", t("Secrets")], ["audit", t("Journal d'audit")]] as const).map(([k, l]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{l}</button>
        ))}
      </div>
      {tab === "users" && <Users />}
      {tab === "secrets" && <Secrets />}
      {tab === "audit" && <Audit />}
    </>
  );
}
