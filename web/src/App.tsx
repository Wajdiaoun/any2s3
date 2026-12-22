import { createContext, FormEvent, ReactNode, useContext, useEffect, useState } from "react";
import { BrowserRouter, Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { api, Me, Role } from "./api";
import { Icon, Logo, ToastProvider } from "./components/ui";
import Admin from "./pages/Admin";
import Dashboard from "./pages/Dashboard";
import JobPage from "./pages/Job";
import Planning from "./pages/Planning";
import PlanningIndex from "./pages/PlanningIndex";
import ProfileEdit from "./pages/ProfileEdit";
import Profiles from "./pages/Profiles";
import Report from "./pages/Report";
import { lang, LANGS, remember, t } from "./i18n";

const MeCtx = createContext<Me | null>(null);
export const useMe = () => useContext(MeCtx)!;
const ORDER: Role[] = ["viewer", "operator", "admin"];
export const can = (me: Me, role: Role) => ORDER.indexOf(me.role) >= ORDER.indexOf(role);

function LangPicker({ onPick, id }: { onPick: (l: string) => void; id: string }) {
  return (
    <label className="lang-pick" htmlFor={id}>
      <span className="sr-only">{t("Langue")}</span>
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18" /></svg>
      <select id={id} value={lang} onChange={(e) => onPick(e.target.value)}>
        {LANGS.map((l) => <option key={l.code} value={l.code}>{l.label}</option>)}
      </select>
    </label>
  );
}

function Login({ onLogin }: { onLogin: (m: Me) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await api.post("/api/auth/login", { username, password });
      onLogin(await api.get<Me>("/api/auth/me"));
    } catch (ex) {
      setErr((ex as Error).message);
    } finally {
      setBusy(false);
    }
  };
  // avant connexion : la langue choisie s'applique tout de suite (elle sera enregistrée pour le compte)
  const pick = (l: string) => remember(l) && window.location.reload();
  return (
    <main className="login">
      <form className="card" onSubmit={submit} style={{ padding: 28, gap: 18 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <Logo size={40} variant="light" /><h1 style={{ fontSize: 22, flex: 1 }}>any2s3</h1>
          <LangPicker id="lang-login" onPick={pick} />
        </div>
        <p className="muted" style={{ margin: 0 }}>{t("Migration de fichiers vers S3")}</p>
        <div className="field"><label htmlFor="u">{t("Utilisateur")}</label><input id="u" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required autoFocus /></div>
        <div className="field"><label htmlFor="p">{t("Mot de passe")}</label><input id="p" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></div>
        {err && <div className="error-text" role="alert">{err}</div>}
        <button className="btn primary" disabled={busy}>{t("Se connecter")}</button>
      </form>
    </main>
  );
}

const ROLE_LABEL: Record<Role, string> = { viewer: t("lecture seule"), operator: t("opérateur"), admin: t("administrateur") };

function Shell({ me, children, onLogout, onLang }: { me: Me; children: ReactNode; onLogout: () => void; onLang: (l: string) => void }) {
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  useEffect(() => setOpen(false), [pathname]);   // le menu du téléphone se referme après un choix
  const inPlanning = pathname.startsWith("/planning") || pathname.endsWith("/planning");
  return (
    <div className={open ? "shell menu-open" : "shell"}>
      <nav className="side" aria-label={t("Navigation principale")}>
        <div className="brand">
          <Logo />any2s3
          <button className="menu-btn" aria-expanded={open} aria-controls="side-menu" onClick={() => setOpen(!open)}>
            <Icon name={open ? "x" : "list"} /><span>{open ? t("Fermer") : t("Menu")}</span>
          </button>
        </div>
        <div className="side-menu" id="side-menu">
          <NavLink to="/" end><Icon name="dash" />{t("Tableau de bord")}</NavLink>
          <NavLink to="/profiles" className={({ isActive }) => (isActive && !inPlanning ? "active" : "")}><Icon name="file" />{t("Profils et tâches")}</NavLink>
          <NavLink to="/planning" className={() => (inPlanning ? "active" : "")}><Icon name="cal" />{t("Planning")}</NavLink>
          {can(me, "admin") && <NavLink to="/admin"><Icon name="user" />{t("Administration")}</NavLink>}
          <div className="side-foot">
            <div><strong>{me.username}</strong> · {ROLE_LABEL[me.role] || me.role}</div>
            <div>any2s3 {me.version}</div>
            <div><LangPicker id="lang-side" onPick={onLang} /></div>
            <button onClick={onLogout}>{t("Se déconnecter")}</button>
          </div>
        </div>
      </nav>
      <main className="main">{children}</main>
    </div>
  );
}

export default function App() {
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  // la langue enregistrée du compte l'emporte ; sans choix enregistré, on garde celle de la page
  // (navigateur ou choix fait à la connexion) et on l'enregistre pour le compte
  const welcome = (m: Me) => {
    if (m.lang) {
      if (remember(m.lang)) return window.location.reload();
    } else {
      api.put("/api/auth/me", { lang }).catch(() => undefined);
    }
    setMe(m);
  };
  const changeLang = async (l: string) => {
    try {
      await api.put("/api/auth/me", { lang: l });
    } finally {
      if (remember(l)) window.location.reload();
    }
  };
  useEffect(() => {
    api.get<Me>("/api/auth/me").then(welcome).catch(() => setMe(null));
    const out = () => setMe(null);
    window.addEventListener("any2s3:logout", out);
    return () => window.removeEventListener("any2s3:logout", out);
  }, []);
  if (me === undefined) return null;
  if (me === null) return <ToastProvider><Login onLogin={welcome} /></ToastProvider>;
  const logout = async () => {
    await api.post("/api/auth/logout").catch(() => undefined);
    setMe(null);
  };
  return (
    <MeCtx.Provider value={me}>
      <ToastProvider>
        <BrowserRouter>
          <Shell me={me} onLogout={logout} onLang={changeLang}>
            <Routes>
              <Route path="/" element={<Dashboard />} />
              <Route path="/profiles" element={<Profiles />} />
              <Route path="/profiles/new" element={<ProfileEdit />} />
              <Route path="/profiles/:name/edit" element={<ProfileEdit />} />
              <Route path="/planning" element={<PlanningIndex />} />
              <Route path="/profiles/:name/planning" element={<Planning />} />
              <Route path="/jobs/:name" element={<JobPage />} />
              <Route path="/jobs/:name/rapport" element={<Report />} />
              <Route path="/admin" element={can(me, "admin") ? <Admin /> : <Navigate to="/" />} />
              <Route path="*" element={<Navigate to="/" />} />
            </Routes>
          </Shell>
        </BrowserRouter>
      </ToastProvider>
    </MeCtx.Provider>
  );
}
