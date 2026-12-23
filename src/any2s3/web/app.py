"""API web et service de l'interface (application monopage)."""

from __future__ import annotations

from any2s3 import i18n
from any2s3.i18n import carry, tr

import logging
import os
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Optional

import yaml
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from .. import __version__
from ..core import filesearch
from ..core.engine import JobLocked, TargetMismatch
from ..core.probe import Probe
from ..core.scanner import ForbiddenSource, check_source_path
from ..core.sources import internal_dirs
from ..core.s3client import make_client
from ..profiles.model import Profile
from ..scheduler import Schedule
from ..secrets import SecretStore, proxy_origin
from ..units import parse_rate, rate_problem
from .jobs import JobManager
from .overview import overview
from .store import ROLES, ProfileStore, ServerConfig, ServerDB, User
from .system import SystemMonitor
from .tracking import TrackingKeeper

log = logging.getLogger(__name__)

COOKIE = "any2s3_session"
CSRF_HEADER = "x-requested-with"
CSRF_VALUES = ("any2s3", "nfs2s3")   # « nfs2s3 » : scripts écrits pour l'ancien nom
STATIC_DIR = Path(__file__).parent / "static"


# ------------------------------------------------------------------ schémas
RowId = Annotated[int, Field(ge=0, lt=2 ** 63)]     # entier que SQLite sait lire


class LoginIn(BaseModel):   # ouvert sans connexion : longueurs bornées, l'identifiant est écrit dans l'audit
    username: str = Field(max_length=64)
    password: str = Field(max_length=1024)


class MeIn(BaseModel):
    lang: Optional[str] = None


class SecretIn(BaseModel):
    kind: Literal["s3", "proxy"]
    access_key: Optional[str] = None
    secret_key: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    proxy: Optional[str] = None      # adresse du proxy, seul destinataire de l'identifiant


class UserIn(BaseModel):
    username: str
    password: str = Field(max_length=1024)
    role: Literal["viewer", "operator", "admin"] = "viewer"


class UserUpdate(BaseModel):
    password: Optional[str] = Field(None, max_length=1024)
    role: Optional[Literal["viewer", "operator", "admin"]] = None


class StartIn(BaseModel):
    retry_failed: bool = False
    dry_run: bool = False
    on_target_change: Literal["ask", "reset", "keep"] = "ask"
    full_scan: bool = False


class SimulateIn(BaseModel):
    profile: dict
    remaining_bytes: int = Field(ge=0)
    capacity_bps: float = Field(gt=0)


class ImportIn(BaseModel):
    yaml: str
    overwrite: bool = False


def _validation_detail(exc: ValidationError) -> list[dict]:
    return [{"loc": ".".join(str(x) for x in e["loc"]), "msg": e["msg"]} for e in exc.errors()]


def create_app(state_dir: str | Path, config: ServerConfig | None = None, *, client_factory=None) -> FastAPI:
    state = Path(state_dir)
    state.mkdir(parents=True, exist_ok=True)
    cfg = config or ServerConfig.load(state)
    db = ServerDB(state / "server.db")
    secrets_store = SecretStore(state)
    profiles = ProfileStore(state / "profiles")
    jobs = JobManager(state, secrets_store, client_factory=client_factory)
    system = SystemMonitor(state)
    keeper = TrackingKeeper(jobs, profiles)

    @asynccontextmanager
    async def lifespan(_app):
        db.purge_audit(cfg.audit_days)
        jobs.backfill_activity()   # avant toute reprise : les lancements passés d'abord
        system.start()
        if cfg.resume_on_start:
            jobs.resume_interrupted(profiles)
        keeper.start()
        yield
        keeper.stop()
        system.stop()
        jobs.stop_all()
        db.close()

    app = FastAPI(title="any2s3", version=__version__, docs_url=None, openapi_url=None,
                  redoc_url=None, lifespan=lifespan)
    app.state.db, app.state.jobs, app.state.profiles, app.state.cfg = db, jobs, profiles, cfg
    app.state.keeper = keeper

    # ------------------------------------------------------------ langue des réponses
    # celle choisie par l'utilisateur connecté, sinon celle que demande le navigateur (Accept-Language)
    class LangMiddleware:
        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                return await self.inner(scope, receive, send)
            req = Request(scope)
            lang = None
            token = req.cookies.get(COOKIE)
            if token:
                try:
                    lang = i18n.normalize(db.session_lang(token))
                except Exception:  # noqa: BLE001
                    lang = None
            lang = lang or i18n.normalize(req.headers.get("accept-language")) or i18n.default_lang()
            ctx = i18n.set_request_lang(lang)
            try:
                await self.inner(scope, receive, send)
            finally:
                i18n.reset_request_lang(ctx)

    # ------------------------------------------------------------ sécurité
    @app.middleware("http")
    async def csrf_and_headers(request: Request, call_next):
        if request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
            if request.headers.get(CSRF_HEADER) not in CSRF_VALUES:
                return JSONResponse({"detail": tr('en-tête X-Requested-With manquant')}, status_code=403)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        # la page de documentation charge Swagger UI depuis jsdelivr, elle seule
        extra = " 'unsafe-inline' https://cdn.jsdelivr.net" if request.url.path == "/api/docs" else ""
        response.headers.setdefault(
            "Content-Security-Policy",
            f"default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'{extra}; script-src 'self'{extra}; "
            "connect-src 'self'; font-src 'self'; frame-ancestors 'none'")
        return response

    def current_user(request: Request) -> User:
        token = request.cookies.get(COOKIE)
        user = db.session_user(token) if token else None
        if user is None:
            raise HTTPException(401, tr('non connecté'))
        return user

    def need(role: str):
        def dep(user: User = Depends(current_user)) -> User:
            if not user.can(role):
                raise HTTPException(403, tr('droit insuffisant (rôle {role} requis)', role=role))
            return user
        return dep

    viewer, operator, admin = need("viewer"), need("operator"), need("admin")

    def get_profile(name: str) -> Profile:
        try:
            return profiles.get(name)
        except KeyError:
            raise HTTPException(404, tr('profil inconnu : {name}', name=name))
        except (ValueError, ValidationError) as exc:
            raise HTTPException(422, tr('profil illisible : {exc}', exc=exc))

    # ------------------------------------------------------------ authentification
    @app.post("/api/auth/login")
    def login(body: LoginIn, response: Response, request: Request):
        try:
            user = db.authenticate(body.username, body.password, cfg.max_login_failures, cfg.lockout_minutes * 60)
        except PermissionError as exc:
            db.audit(body.username, "login_locked", detail={"ip": request.client.host if request.client else None})
            raise HTTPException(429, str(exc))
        if user is None:
            db.audit(body.username, "login_failed", detail={"ip": request.client.host if request.client else None})
            raise HTTPException(401, tr('identifiant ou mot de passe incorrect'))
        token = db.create_session(user.username, cfg.session_hours)
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict",
                            secure=cfg.secure_cookies or request.url.scheme == "https",   # HTTPS annoncé par nginx
                            max_age=int(cfg.session_hours * 3600), path="/")
        db.audit(user.username, "login")
        return {"username": user.username, "role": user.role, "lang": db.user_lang(user.username)}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        token = request.cookies.get(COOKIE)
        if token:
            db.delete_session(token)
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(user: User = Depends(current_user)):
        return {"username": user.username, "role": user.role, "version": __version__,
                "lang": db.user_lang(user.username)}

    @app.put("/api/auth/me")
    def update_me(body: MeIn, user: User = Depends(current_user)):
        """Préférences de l'utilisateur connecté : langue de l'interface et des messages (fr, en ; vide = navigateur)."""
        lang = i18n.normalize(body.lang) if body.lang else None
        if body.lang and not lang:
            raise HTTPException(422, tr('langue inconnue : {lang} (fr ou en)', lang=body.lang))
        db.set_user_lang(user.username, lang)
        return {"username": user.username, "role": user.role, "version": __version__, "lang": lang}

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__}

    @app.get("/api/openapi.json", include_in_schema=False)
    def openapi(user: User = Depends(viewer)):
        return app.openapi()

    @app.get("/api/docs", include_in_schema=False)
    def api_docs(user: User = Depends(viewer)):
        return get_swagger_ui_html(openapi_url="/api/openapi.json", title="any2s3")

    # ------------------------------------------------------------ profils
    def _check_safe(p: Profile) -> None:
        """Refuse à l'enregistrement une source interne à any2s3, et un mot de passe écrit dans l'adresse du proxy."""
        problems = []
        if p.source.type == "files":
            try:
                check_source_path(p.source.path, internal_dirs(secrets_store), resolve=False)
            except ForbiddenSource as exc:
                problems.append({"loc": "source.path", "msg": str(exc)})
        if p.network.proxy and "@" in p.network.proxy:
            problems.append({"loc": "network.proxy", "msg": tr("pas d'identifiant dans l'adresse du proxy : l'enregistrer dans Administration › Secrets et le choisir dans « Identifiant proxy »")})
        if problems:
            raise HTTPException(422, problems)

    def _masked(p: Profile) -> Profile:
        """Profil d'avant la 0.12.2 avec un mot de passe dans l'adresse du proxy : jamais affiché ni exporté."""
        if p.network.proxy and "@" in p.network.proxy:
            p = p.model_copy(deep=True)
            p.network.proxy = re.sub(r"^(\w+://)?.*@", r"\1***@", p.network.proxy)
        return p

    def profile_summary(p: Profile) -> dict:
        st = jobs.state(p.name)
        return {"name": p.name, "source": p.source.label, "source_type": p.source.type, "endpoint": p.destination.endpoint,
                "bucket": p.destination.bucket, "prefix": p.destination.prefix, "job": st,
                "rate": p.copy_.rate,
                "schedule": p.schedule.model_dump(by_alias=True)}

    @app.get("/api/profiles")
    def list_profiles(user: User = Depends(viewer)):
        out = []
        for name in profiles.names():
            try:
                out.append(profile_summary(profiles.get(name)))
            except Exception as exc:  # noqa: BLE001
                out.append({"name": name, "invalid": str(exc)})
        return out

    @app.get("/api/profiles/{name}")
    def read_profile(name: str, user: User = Depends(viewer)):
        return _masked(get_profile(name)).model_dump(by_alias=True, exclude_none=True)

    def _check_rates(p: Profile, *, windows_only: bool = False) -> None:
        """Débits saisis : « 20 » sans unité (20 octets/s) est refusé avec un message clair.
        windows_only : planning seul (un ancien débit hors plages ne bloque pas son enregistrement)."""
        problems = []
        if not windows_only and p.copy_.rate is not None and (msg := rate_problem(p.copy_.rate)):
            problems.append({"loc": "copy.rate", "msg": msg})
        for i, w in enumerate(p.schedule.windows):
            if (msg := rate_problem(w.rate)):
                problems.append({"loc": f"schedule.windows.{i}.rate", "msg": msg})
        if problems:
            raise HTTPException(422, problems)

    def _live_only(old: Profile, new: Profile) -> bool:
        """Seuls le débit et le planning diffèrent : modifiable pendant la copie, appliqué tout de suite."""
        def strip(p: Profile) -> dict:
            d = p.model_dump(by_alias=True)
            d["copy"].pop("rate", None)
            d.pop("schedule", None)
            return d
        return strip(old) == strip(new)

    @app.put("/api/profiles/{name}")
    def write_profile(name: str, body: dict, user: User = Depends(operator)):
        try:
            p = Profile.model_validate({**body, "name": name})
        except ValidationError as exc:
            raise HTTPException(422, _validation_detail(exc))
        _check_rates(p)
        _check_safe(p)
        applied = False
        if jobs.running(name):
            try:
                live = _live_only(profiles.get(name), p)
            except Exception:  # noqa: BLE001
                live = False
            if not live:
                raise HTTPException(409, tr("la tâche de ce profil tourne : pendant la copie, seuls le débit et le planning peuvent changer (appliqués tout de suite) ; l'arrêter pour modifier le reste du profil"))
            applied = jobs.apply_live(name, p)
        existed = name in profiles.names()
        profiles.save(p)
        db.audit(user.username, "profile_update" if existed else "profile_create", name)
        return {**p.model_dump(by_alias=True, exclude_none=True), "applied_to_running_job": applied}

    @app.put("/api/profiles/{name}/schedule")
    def write_schedule(name: str, body: dict, user: User = Depends(operator)):
        """Planning seul : modifiable même pendant la copie, appliqué immédiatement."""
        p = get_profile(name)
        try:
            p = Profile.model_validate({**p.model_dump(by_alias=True, exclude_none=True), "schedule": body})
        except ValidationError as exc:
            raise HTTPException(422, _validation_detail(exc))
        _check_rates(p, windows_only=True)
        profiles.save(p)
        applied = jobs.set_schedule(name, p.schedule)
        db.audit(user.username, "schedule_update", f"{name} ({len(p.schedule.windows)} plage(s))")
        return {"schedule": p.schedule.model_dump(by_alias=True), "applied_to_running_job": applied}

    @app.delete("/api/profiles/{name}")
    def delete_profile(name: str, user: User = Depends(operator)):
        if jobs.running(name):
            raise HTTPException(409, tr('la tâche de ce profil tourne'))
        try:
            profiles.delete(name)
        except KeyError:
            raise HTTPException(404, tr('profil inconnu : {name}', name=name))
        db.audit(user.username, "profile_delete", name)
        return {"ok": True}

    @app.post("/api/profiles/import")
    def import_profile(body: ImportIn, user: User = Depends(operator)):
        try:
            data = yaml.safe_load(body.yaml)
        except yaml.YAMLError as exc:
            raise HTTPException(422, tr('YAML invalide : {exc}', exc=exc))
        if not isinstance(data, dict):
            raise HTTPException(422, tr('le profil doit être un objet YAML'))
        try:
            p = Profile.model_validate(data)
        except ValidationError as exc:
            raise HTTPException(422, _validation_detail(exc))
        _check_safe(p)
        if p.name in profiles.names() and not body.overwrite:
            raise HTTPException(409, tr('un profil « {p_name} » existe déjà', p_name=p.name))
        profiles.save(p)
        db.audit(user.username, "profile_import", p.name)
        return p.model_dump(by_alias=True, exclude_none=True)

    @app.get("/api/profiles/{name}/export")
    def export_profile(name: str, user: User = Depends(viewer)):
        return PlainTextResponse(_masked(get_profile(name)).to_yaml(), media_type="application/x-yaml",
                                 headers={"Content-Disposition": f'attachment; filename="{name}.yaml"'})

    tests: dict[str, Probe] = {}
    tests_lock = threading.Lock()

    @app.post("/api/profiles/{name}/test")
    def test_profile(name: str, wait: bool = False, user: User = Depends(operator)):
        """Lance le test de connexion en arrière-plan ; suivre l'avancement avec GET /api/tests/{id}.

        Chaque étape a un délai court : le test se termine toujours, même si le S3 ne répond pas.
        """
        p = get_profile(name)
        probe = Probe(p, secrets_store, client_factory=client_factory)
        tid = uuid.uuid4().hex
        with tests_lock:
            for k in [k for k, v in tests.items() if v.finished and time.time() - v.finished > 3600]:
                del tests[k]
            tests[tid] = probe
        db.audit(user.username, "profile_test", name)
        if wait:
            probe.run()
        else:
            threading.Thread(target=carry(probe.run), name=f"{name}:test", daemon=True).start()
        return {"id": tid, "profile": name, **probe.snapshot()}

    @app.get("/api/tests/{tid}")
    def test_state(tid: str, user: User = Depends(operator)):
        probe = tests.get(tid)
        if probe is None:
            raise HTTPException(404, tr('test inconnu ou expiré'))
        return {"id": tid, "profile": probe.profile.name, **probe.snapshot()}

    @app.post("/api/schedule/simulate")
    def simulate(body: SimulateIn, user: User = Depends(viewer)):
        try:
            p = Profile.model_validate({**body.profile, "name": body.profile.get("name") or "simulation"})
        except ValidationError as exc:
            raise HTTPException(422, _validation_detail(exc))
        sched = Schedule(p.schedule, parse_rate(p.copy_.rate))
        eta = sched.eta(body.remaining_bytes, body.capacity_bps)
        return {"eta": eta.isoformat() if eta else None}

    # ------------------------------------------------------------ tâches
    @app.get("/api/jobs/{name}")
    def job_state(name: str, user: User = Depends(viewer)):
        get_profile(name)
        return jobs.state(name, detail=True)

    @app.post("/api/jobs/{name}/start")
    def job_start(name: str, body: StartIn = StartIn(), user: User = Depends(operator)):
        p = get_profile(name)
        try:
            jobs.start(p, retry_failed=body.retry_failed, dry_run=body.dry_run, on_target_change=body.on_target_change,
                       full_scan=body.full_scan)
        except JobLocked as exc:
            raise HTTPException(409, str(exc))
        except TargetMismatch as exc:
            raise HTTPException(409, {"code": "target_changed", "message": str(exc), **exc.info})
        db.audit(user.username, "job_start", name, {"retry_failed": body.retry_failed, "dry_run": body.dry_run,
                                                    "on_target_change": body.on_target_change,
                                                    "full_scan": body.full_scan})
        return jobs.state(name)

    @app.post("/api/jobs/{name}/reset")
    def job_reset(name: str, user: User = Depends(operator)):
        get_profile(name)
        try:
            jobs.reset(name)
        except JobLocked as exc:
            raise HTTPException(409, str(exc))
        db.audit(user.username, "job_reset", name)
        return jobs.state(name)

    def _control(name: str, action: str, user: User):
        try:
            getattr(jobs, action)(name)
        except KeyError as exc:
            raise HTTPException(409, str(exc).strip("'\""))
        db.audit(user.username, f"job_{action}", name)
        return jobs.state(name)

    @app.post("/api/jobs/{name}/pause")
    def job_pause(name: str, user: User = Depends(operator)):
        return _control(name, "pause", user)

    @app.post("/api/jobs/{name}/resume")
    def job_resume(name: str, user: User = Depends(operator)):
        return _control(name, "resume", user)

    @app.post("/api/jobs/{name}/stop")
    def job_stop(name: str, user: User = Depends(operator)):
        return _control(name, "stop", user)

    FILE_STATUSES = ("failed", "excluded", "deferred", "vanished", "in_progress", "pending", "done", "skipped")

    def _statuses(status: str) -> tuple[str, ...] | None:
        if status in ("", "all"):
            return None
        out = tuple(x for x in status.split(",") if x)
        if any(x not in FILE_STATUSES for x in out):
            raise HTTPException(422, tr('statut inconnu'))
        return out

    @app.get("/api/jobs/{name}/files")
    def job_files(name: str, status: str = "failed", limit: int = 100, offset: int = 0, q: str = "",
                  order: Literal["recent", "path", "size", "id"] = "recent", user: User = Depends(viewer)):
        """Fichiers de la tâche avec heures de copie : statut(s) séparés par des virgules, recherche, tri."""
        return jobs.files(name, _statuses(status), max(1, min(limit, 1000)), max(0, min(offset, 10 ** 9)), search=q[:200], order=order)

    def _file_query(name: str, status: str, q: str, folder: str, since: str, until: str, **more) -> filesearch.Query:
        p = get_profile(name)

        def when(v: str, end: bool = False) -> float | None:
            if not v:
                return None
            try:
                t = datetime.fromisoformat(v)
                t.timestamp()
            except (ValueError, OverflowError, OSError):   # date illisible, ou hors de portée (an 1)
                raise HTTPException(422, tr('date non reconnue : {v}', v=v)) from None
            # « jusqu'à 14:30 » comprend toute la minute, « jusqu'au 22 » toute la journée
            return t.timestamp() + (0 if not end else 86399.999 if len(v) == 10 else 59.999 if len(v) == 16 else 0.999)

        return filesearch.Query(statuses=_statuses(status), text=jobs.relative_path(p, q.strip()[:500]),
                                folder=jobs.relative_path(p, folder.strip()[:2000]).strip("/").encode("utf-8", "surrogateescape"),
                                since=when(since), until=when(until, True), **more)

    @app.get("/api/jobs/{name}/files/search")
    def job_files_search(name: str, status: str = "", q: str = "", folder: str = "", since: str = "", until: str = "",
                         order: Literal["recent", "path", "size", "id"] = "recent", limit: int = 100,
                         after: RowId | None = None, user: User = Depends(viewer)):
        """Recherche de fichiers : texte dans le chemin, répertoire, statuts, période de copie. `after` : id du
        dernier fichier reçu, pour la page suivante. `partial` : arrêtée au bout du temps accordé."""
        query = _file_query(name, status, q, folder, since, until, order=order, limit=max(1, min(limit, 1000)), after=after)
        res = jobs.find_files(name, query)
        return {"rows": res.rows, "more": res.more, "partial": res.partial, "found": res.found,
                "index": keeper.info(name, get_profile(name).tracking.search_index)}

    @app.get("/api/jobs/{name}/files.csv")
    def job_files_csv(name: str, status: str = "", q: str = "", folder: str = "", since: str = "", until: str = "",
                      user: User = Depends(viewer)):
        query = _file_query(name, status, q, folder, since, until)
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        return StreamingResponse(jobs.files_csv(name, query), media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition": tr('attachment; filename="{name}-fichiers-{stamp}.csv"', name=name, stamp=stamp)})

    @app.get("/api/overview")
    def activity_overview(period: Literal["6h", "24h", "7d", "30d", "90d"] = "24h", job: str = "",
                          user: User = Depends(viewer)):
        """Activité de toutes les tâches (ou d'une seule) sur une période : volumes, fichiers, lancements."""
        return overview(jobs.activity, period, job=job or None)

    @app.get("/api/system")
    def system_view(user: User = Depends(viewer)):
        """Ressources du serveur sur les deux dernières heures (un point toutes les 10 s)."""
        return system.view()

    @app.get("/api/jobs/{name}/insights")
    def job_insights(name: str, user: User = Depends(viewer)):
        """Répartition des fichiers par taille, type, répertoire et âge ; causes d'échec ; fichiers les plus longs."""
        return jobs.insights(name, source_kind=get_profile(name).source.type)

    @app.get("/api/jobs/{name}/runs")
    def job_runs(name: str, user: User = Depends(viewer)):
        return jobs.runs(name)

    @app.get("/api/jobs/{name}/runs/{run_id}")
    def job_run(name: str, run_id: str, user: User = Depends(viewer)):
        r = jobs.run_detail(name, run_id)
        if r is None:
            raise HTTPException(404, tr('lancement inconnu'))
        return r

    @app.get("/api/jobs/{name}/log")
    def job_log(name: str, run: str = "", level: Literal["", "debug", "info", "warning", "error"] = "",
                q: str = "", limit: int = 500, user: User = Depends(viewer)):
        """Journal d'activité d'un lancement (le plus récent par défaut), filtrable."""
        return jobs.log_lines(name, run or None, level=level, search=q[:200], limit=max(1, min(limit, 5000)))

    @app.get("/api/jobs/{name}/log/download")
    def job_log_download(name: str, run: str, user: User = Depends(viewer)):
        files = jobs.log_path_list(name, run)
        if not files:
            raise HTTPException(404, tr('journal introuvable'))

        def stream():
            import gzip

            for f in files:   # fichiers compressés décompressés à la volée : un seul journal, dans l'ordre
                with (gzip.open(f, "rb") if f.name.endswith(".gz") else open(f, "rb")) as fh:
                    while chunk := fh.read(1024 * 1024):
                        yield chunk

        return StreamingResponse(stream(), media_type="text/plain; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}-{run}.log"'})

    @app.get("/api/jobs/{name}/log/search")
    def job_log_search(name: str, q: str = "", level: Literal["", "debug", "info", "warning", "error"] = "",
                       since: str = "", until: str = "", limit: int = 500, step: bool = False, cursor: str = "",
                       user: User = Depends(viewer)):
        """Recherche dans tous les lancements gardés (fichiers compressés compris), plus récents d'abord.
        `step` : réponse au bout d'une seconde environ, `next` est à redonner dans `cursor` pour la suite."""
        get_profile(name)
        return jobs.search_logs(name, search=q[:200], level=level, since=since[:19], until=until[:19],
                                limit=max(1, min(limit, 5000)), cursor=cursor[:80], budget=1.0 if step else None)

    @app.get("/api/jobs/{name}/log/search.txt")
    def job_log_search_export(name: str, q: str = "", level: Literal["", "debug", "info", "warning", "error"] = "",
                              since: str = "", until: str = "", user: User = Depends(viewer)):
        """Toutes les lignes trouvées, dans l'ordre chronologique, préfixées par le lancement."""
        get_profile(name)
        lines = jobs.iter_search(name, search=q[:200], level=level, since=since[:19], until=until[:19])
        return StreamingResponse((line.encode("utf-8") for line in lines), media_type="text/plain; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}-recherche.log"'})

    @app.get("/api/jobs/{name}/files/{file_id}")
    def job_file(name: str, file_id: RowId, user: User = Depends(viewer)):
        d = jobs.file_detail(get_profile(name), file_id)
        if d is None:
            raise HTTPException(404, tr('fichier inconnu dans le suivi de cette tâche'))
        return d

    @app.post("/api/jobs/{name}/files/{file_id}/check")
    def job_file_check(name: str, file_id: RowId, user: User = Depends(operator)):
        p = get_profile(name)
        if jobs.file_detail(p, file_id) is None:
            raise HTTPException(404, tr('fichier inconnu dans le suivi de cette tâche'))
        try:
            res = jobs.check_file(p, file_id)
        except JobLocked as exc:
            raise HTTPException(409, str(exc)) from None
        db.audit(user.username, "file_check", name, {"file_id": file_id, "ok": res["ok"]})
        return res

    @app.post("/api/jobs/{name}/files/{file_id}/retry")
    def job_retry_file(name: str, file_id: RowId, user: User = Depends(operator)):
        get_profile(name)
        try:
            jobs.retry_file(name, file_id)
        except JobLocked as exc:
            raise HTTPException(409, str(exc))
        except KeyError:
            raise HTTPException(404, tr('fichier inconnu dans le suivi de cette tâche')) from None
        db.audit(user.username, "file_retry", name, {"file_id": file_id})
        return {"ok": True}

    # ------------------------------------------------------------ secrets
    @app.get("/api/secrets")
    def list_secrets(user: User = Depends(operator)):
        return [{"name": n} for n in secrets_store.names()]

    @app.put("/api/secrets/{name}")
    def set_secret(name: str, body: SecretIn, user: User = Depends(admin)):
        if not name or not all(c.isalnum() or c in "._-" for c in name):
            raise HTTPException(422, tr('nom de secret invalide'))
        if body.kind == "s3":
            if not body.access_key or not body.secret_key:
                raise HTTPException(422, tr('access_key et secret_key requis'))
            value = {"access_key": body.access_key, "secret_key": body.secret_key}
        else:
            if not body.username or not body.password:
                raise HTTPException(422, tr('username et password requis'))
            try:
                value = {"username": body.username, "password": body.password, "proxy": proxy_origin(body.proxy or "")}
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
        secrets_store.set(name, value)
        db.audit(user.username, "secret_set", name, {"kind": body.kind})
        return {"name": name}

    @app.delete("/api/secrets/{name}")
    def delete_secret(name: str, user: User = Depends(admin)):
        try:
            secrets_store.delete(name)
        except (KeyError, FileNotFoundError):
            raise HTTPException(404, tr('secret inconnu'))
        db.audit(user.username, "secret_delete", name)
        return {"ok": True}

    # ------------------------------------------------------------ utilisateurs, audit
    @app.get("/api/users")
    def list_users(user: User = Depends(admin)):
        return db.users()

    @app.post("/api/users")
    def add_user(body: UserIn, user: User = Depends(admin)):
        try:
            db.add_user(body.username, body.password, body.role)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        db.audit(user.username, "user_create", body.username, {"role": body.role})
        return {"username": body.username, "role": body.role}

    @app.put("/api/users/{username}")
    def update_user(username: str, body: UserUpdate, user: User = Depends(admin)):
        if body.role and body.role != "admin" and username == user.username and db.count_admins() <= 1:
            raise HTTPException(409, tr('impossible de retirer le dernier administrateur'))
        try:
            db.update_user(username, password=body.password, role=body.role)
        except KeyError:
            raise HTTPException(404, tr('utilisateur inconnu'))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        db.audit(user.username, "user_update", username, {"role": body.role, "password": bool(body.password)})
        return {"ok": True}

    @app.delete("/api/users/{username}")
    def delete_user(username: str, user: User = Depends(admin)):
        if username == user.username:
            raise HTTPException(409, tr('impossible de supprimer son propre compte'))
        try:
            db.delete_user(username)
        except KeyError:
            raise HTTPException(404, tr('utilisateur inconnu'))
        db.audit(user.username, "user_delete", username)
        return {"ok": True}

    @app.get("/api/audit")
    def audit_log(limit: int = 200, user: User = Depends(admin)):
        return db.audit_log(max(1, min(limit, 2000)))

    # ------------------------------------------------------------ explorateur
    @app.get("/api/browse")
    def browse(path: str = "", user: User = Depends(operator)):
        roots = [os.path.realpath(r) for r in cfg.browse_roots if os.path.isdir(r)]
        if not path:
            return {"path": "", "parent": None, "dirs": [{"name": r, "path": r} for r in roots]}
        real = os.path.realpath(path)
        if not any(real == r or real.startswith(r.rstrip("/") + "/") for r in roots):
            raise HTTPException(403, tr('chemin hors des racines autorisées (browse_roots dans server.yaml)'))
        try:
            entries = sorted((e for e in os.scandir(real) if e.is_dir(follow_symlinks=False)), key=lambda e: e.name)
        except OSError as exc:
            raise HTTPException(422, tr('lecture impossible : {exc_strerror}', exc_strerror=exc.strerror))
        parent = os.path.dirname(real) if real not in roots else ""
        return {"path": real, "parent": parent,
                "dirs": [{"name": e.name, "path": os.path.join(real, e.name)} for e in entries[:2000]]}

    # ------------------------------------------------------------ interface
    if STATIC_DIR.is_dir() and (STATIC_DIR / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(404)
            target = (STATIC_DIR / full_path).resolve()
            if full_path and target.is_file() and STATIC_DIR.resolve() in target.parents:
                return FileResponse(target)
            return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
    else:
        @app.get("/", include_in_schema=False)
        def no_ui():
            return PlainTextResponse(tr('Interface non construite : lancer « npm run build » dans web/. API : /api/docs'))

    app.add_middleware(LangMiddleware)   # ajouté en dernier : enveloppe tout le reste
    return app
