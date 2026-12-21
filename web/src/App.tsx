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

const MeCtx = createContext<Me | null>(null);
export const useMe = () => useContext(MeCtx)!;
const ORDER: Role[] = ["viewer", "operator", "admin"];
export const can = (me: Me, role: Role) => ORDER.indexOf(me.role) >= ORDER.indexOf(role);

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
  return (
    <main className="login">
      <form className="card" onSubmit={submit} style={{ padding: 28, gap: 18 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}><Logo size={40} variant="light" /><h1 style={{ fontSize: 22 }}>any2s3</h1></div>
        <p className="muted" style={{ margin: 0 }}>Migration de fichiers vers S3</p>
        <div className="field"><label htmlFor="u">Utilisateur</label><input id="u" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required autoFocus /></div>
        <div className="field"><label htmlFor="p">Mot de passe</label><input id="p" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required /></div>
        {err && <div className="error-text" role="alert">{err}</div>}
        <button className="btn primary" disabled={busy}>Se connecter</button>
      </form>
    </main>
  );
}

function Shell({ me, children, onLogout }: { me: Me; children: ReactNode; onLogout: () => void }) {
  const { pathname } = useLocation();
  const inPlanning = pathname.startsWith("/planning") || pathname.endsWith("/planning");
  return (
    <div className="shell">
      <nav className="side" aria-label="Navigation principale">
        <div className="brand"><Logo />any2s3</div>
        <NavLink to="/" end><Icon name="dash" />Tableau de bord</NavLink>
        <NavLink to="/profiles" className={({ isActive }) => (isActive && !inPlanning ? "active" : "")}><Icon name="file" />Profils et tâches</NavLink>
        <NavLink to="/planning" className={() => (inPlanning ? "active" : "")}><Icon name="cal" />Planning</NavLink>
        {can(me, "admin") && <NavLink to="/admin"><Icon name="user" />Administration</NavLink>}
        <div className="side-foot">
          <div><strong>{me.username}</strong> · {me.role}</div>
          <div>any2s3 {me.version}</div>
          <button onClick={onLogout}>Se déconnecter</button>
        </div>
      </nav>
      <main className="main">{children}</main>
    </div>
  );
}

export default function App() {
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  useEffect(() => {
    api.get<Me>("/api/auth/me").then(setMe).catch(() => setMe(null));
    const out = () => setMe(null);
    window.addEventListener("any2s3:logout", out);
    return () => window.removeEventListener("any2s3:logout", out);
  }, []);
  if (me === undefined) return null;
  if (me === null) return <ToastProvider><Login onLogin={setMe} /></ToastProvider>;
  const logout = async () => {
    await api.post("/api/auth/logout").catch(() => undefined);
    setMe(null);
  };
  return (
    <MeCtx.Provider value={me}>
      <ToastProvider>
        <BrowserRouter>
          <Shell me={me} onLogout={logout}>
            <Routes>
              <Route path="/" element={<Dashboard />} />
              <Route path="/profiles" element={<Profiles />} />
              <Route path="/profiles/new" element={<ProfileEdit />} />
              <Route path="/profiles/:name/edit" element={<ProfileEdit />} />
              <Route path="/planning" element={<PlanningIndex />} />
              <Route path="/profiles/:name/planning" element={<Planning />} />
              <Route path="/jobs/:name" element={<JobPage />} />
              <Route path="/admin" element={can(me, "admin") ? <Admin /> : <Navigate to="/" />} />
              <Route path="*" element={<Navigate to="/" />} />
            </Routes>
          </Shell>
        </BrowserRouter>
      </ToastProvider>
    </MeCtx.Provider>
  );
}
