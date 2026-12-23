"""Commande any2s3."""

from __future__ import annotations

from any2s3 import i18n
from any2s3.i18n import N_, tr

import argparse
import getpass
import json
import logging
import os
import signal
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from . import __version__, getenv
from .core import journal as J
from .core.engine import Job, JobLocked, TargetMismatch, default_state_dir
from .core.keys import display_path
from .profiles.model import Profile
from .secrets import SecretStore, proxy_origin
from .units import human_duration, human_rate, human_size, human_speed

EXIT_OK, EXIT_FAILED, EXIT_INTERRUPTED, EXIT_USAGE, EXIT_LOCKED = 0, 1, 3, 64, 75

TEMPLATE = N_("""\
version: 1
name: {name}
source:
  path: /mnt/nfs/projets    # répertoire de ce serveur : disque, partage NFS ou SMB monté
  # Source S3 (un bucket vers un autre) : remplacer « path » et « follow_symlinks » par
  #   type: s3
  #   s3:
  #     endpoint: https://ancien-s3.exemple.local
  #     bucket: ancien-bucket
  #     prefix: projets/
  #     credentials: ref:s3-ancien   # lecture seule suffit (s3:ListBucket, s3:GetObject)
  follow_symlinks: false
  min_age: 15m              # ignore les fichiers modifiés il y a moins de 15 min
  exclude: ["*.tmp", ".snapshot"]
destination:
  endpoint: https://s3.exemple.local
  region: us-east-1
  bucket: mon-bucket
  prefix: projets/
  credentials: ref:s3-prod  # any2s3 secret set s3-prod --s3   (ou « env »)
  # ca_bundle: /etc/pki/tls/certs/ca-interne.pem
network:
  # proxy: http://proxy.exemple.local:8080
  # proxy_credentials: ref:proxy-corp
  no_proxy: []
copy:
  workers: 8                # fichiers en parallèle
  part_concurrency: 4       # parts en parallèle par fichier
  part_size: 64MiB          # agrandie automatiquement pour les très gros fichiers
  verify: sha256            # none | size | sha256 | download
  overwrite: if-different   # never | if-different | always
  # rate: 100MB/s           # débit hors plages horaires (illimité par défaut)
schedule:
  timezone: Europe/Paris
  windows:
    - {{ days: [mon-fri], from: "08:00", to: "19:00", rate: 20MB/s }}
    - {{ days: [sat], from: "10:00", to: "14:00", rate: pause }}
""")


# ---------------------------------------------------------------- utilitaires
def _load_profile(path: str) -> Profile:
    try:
        return Profile.load(path)
    except FileNotFoundError:
        raise SystemExit(tr('profil introuvable : {path}', path=path))
    except ValidationError as exc:
        lines = [tr('profil invalide : {path}', path=path)]
        for err in exc.errors():
            loc = ".".join(str(x) for x in err["loc"])
            lines.append(f"  - {loc} : {err['msg']}")
        raise SystemExit("\n".join(lines))
    except ValueError as exc:
        raise SystemExit(tr('profil invalide : {exc}', exc=exc))


class _LevelFilter(logging.Filter):
    """Niveau de journal du profil (errors, normal, files, debug) pour le fichier d'un lancement."""

    def __init__(self, level: str):
        super().__init__()
        self.level = level
        self.threshold = {"errors": logging.WARNING, "debug": logging.DEBUG}.get(level, logging.INFO)

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "any2s3.files":
            return self.level in ("files", "debug")
        return record.levelno >= self.threshold


def _setup_logging(job_dir: Path | None, verbose: bool, console: bool = True, *, run_id: str | None = None,
                   level: str = "normal", logs=None) -> Path | None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for h in list(root.handlers):
        root.removeHandler(h)
    logfile = None
    if job_dir is not None:
        (job_dir / "logs").mkdir(parents=True, exist_ok=True)
        logfile = job_dir / "logs" / f"{run_id or datetime.now().strftime('%Y%m%d-%H%M%S')}.log"
        if logs is not None:   # mêmes règles que l'interface : taille plafonnée, anciens fichiers compressés
            from .core.logfiles import run_handler
            from .units import parse_size

            fh = run_handler(logfile, max_bytes=parse_size(logs.max_size), max_files=logs.max_files,
                             compress=logs.compress)
        else:
            fh = logging.FileHandler(logfile, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.addFilter(_LevelFilter("debug" if verbose else level))
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(threadName)s : %(message)s"))
        root.addHandler(fh)
    if console:
        ch = logging.StreamHandler(sys.stderr)
        ch.setLevel(logging.INFO if verbose else logging.WARNING)
        ch.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        ch.addFilter(lambda r: r.name != "any2s3.files")
        root.addHandler(ch)
    for noisy in ("botocore", "boto3", "urllib3", "s3transfer"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return logfile


def _store(args) -> SecretStore:
    return SecretStore(args.state_dir)


# ---------------------------------------------------------------- run
def cmd_run(args) -> int:
    profile = _load_profile(args.profile)
    job = Job(profile, args.state_dir, store=_store(args))
    job.full_scan = args.full_scan
    interactive = sys.stdout.isatty() and not args.no_progress
    logfile = _setup_logging(job.dir, args.verbose, console=True, run_id=job.run_id, level=profile.logs.level,
                             logs=profile.logs)

    hits = {"n": 0}

    def on_signal(signum, frame):
        hits["n"] += 1
        if hits["n"] == 1:
            print(tr('\narrêt demandé : fin des parts en cours puis sortie (Ctrl-C à nouveau pour forcer)'),
                  file=sys.stderr)
            job.stop.set()
        else:
            os._exit(130)

    previous = {sig: signal.signal(sig, on_signal) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        return _run_job(job, args, interactive, logfile)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _run_job(job: Job, args, interactive: bool, logfile) -> int:
    result_box: dict = {}

    def runner():
        try:
            result_box["result"] = job.run(dry_run=args.dry_run, reset=args.reset, retry_failed=args.retry_failed,
                                             keep_target=args.keep_journal)
        except BaseException as exc:  # noqa: BLE001
            result_box["error"] = exc

    t = threading.Thread(target=runner, name=f"{job.tag}job", daemon=True)
    t.start()
    if interactive:
        _live_progress(job, t)
    else:
        last = 0.0
        while t.is_alive():
            t.join(1)
            if time.time() - last >= 30 and job.phase == "copy":
                print(_status_line(job), flush=True)
                last = time.time()
    t.join()

    if "error" in result_box:
        exc = result_box["error"]
        if isinstance(exc, JobLocked):
            print(tr('ERREUR : {exc}', exc=exc), file=sys.stderr)
            return EXIT_LOCKED
        if isinstance(exc, (TargetMismatch, FileNotFoundError, PermissionError, ValueError, KeyError)):
            print(tr('ERREUR : {exc}', exc=exc), file=sys.stderr)
            return EXIT_USAGE
        logging.getLogger("any2s3").exception(tr('erreur fatale'), exc_info=exc)
        print(tr('ERREUR : {exc}', exc=exc), file=sys.stderr)
        return EXIT_FAILED
    res = result_box["result"]
    _print_summary(job, res, logfile, dry_run=args.dry_run)
    if res.status == "interrupted":
        return EXIT_INTERRUPTED
    return EXIT_OK if res.status == "completed" else EXIT_FAILED


def _eta_text(job: Job) -> str:
    eta = job.eta()
    if eta is None:
        return "—"
    now = datetime.now(eta.tzinfo)
    if eta.date() == now.date():
        return eta.strftime("%H:%M")
    return eta.strftime("%d/%m %H:%M")


def _status_line(job: Job) -> str:
    s = job.stats
    done = s.progress_bytes
    pct = (done / job.total_bytes * 100) if job.total_bytes else 100.0
    nfiles = s.files_done + s.files_skipped
    return (tr('{pct:5.1f} %  {human_size} / {human_size2}  fichiers {nfiles}/{job_total_files}  échecs {s_files_failed}  débit {human_speed}  plafond {human_rate}  fin estimée {eta_text}', pct=pct, human_size=human_size(done), human_size2=human_size(job.total_bytes), nfiles=nfiles, job_total_files=job.total_files, s_files_failed=s.files_failed, human_speed=human_speed(job.throughput.rate), human_rate=human_rate(job.limiter.rate), eta_text=_eta_text(job)))


def _live_progress(job: Job, thread: threading.Thread) -> None:
    from rich.console import Group
    from rich.live import Live
    from rich.progress import BarColumn, Progress, TextColumn
    from rich.text import Text

    bar = Progress(TextColumn("{task.description}"), BarColumn(bar_width=None),
                   TextColumn("{task.percentage:>5.1f} %"), expand=True)
    task = bar.add_task("scan", total=None)

    def render():
        s = job.stats
        if job.phase in ("init", "connect", "scan", "prepare"):
            ss = job.scan_live
            bar.update(task, description="scan", total=None)
            if ss is None:
                return Group(bar, Text(tr('connexion au S3…') if job.phase in ("init", "connect") else tr('parcours de la source…')))
            return Group(bar, Text(tr('parcours de la source : {ss_files} fichiers ({human_size}) dans {ss_dirs} répertoires — {v}', ss_files=ss.files, human_size=human_size(ss.bytes), ss_dirs=ss.dirs, v=ss.current[-70:])))
        o = job.outage_view()
        if o:
            return Group(bar, Text(tr('{v} ne répond plus depuis {int} s : {v2}\ncopie suspendue, reprise automatique à son retour (Ctrl-C pour arrêter)', v=o['label'], int=int(o['seconds']), v2=o['reason'])))
        live = s.progress_live
        if job.phase in ("copy", "finishing", "done"):
            bar.update(task, description=tr('copie'), total=max(job.total_bytes, 1), completed=min(live, job.total_bytes))
        lines = [
            tr('{human_size} / {human_size2}   fichiers {v}/{job_total_files}   identiques {s_files_skipped}   échecs {s_files_failed}', human_size=human_size(live), human_size2=human_size(job.total_bytes), v=s.files_done + s.files_skipped, job_total_files=job.total_files, s_files_skipped=s.files_skipped, s_files_failed=s.files_failed),
            tr('débit {human_speed}   plafond actuel {human_rate}   fin estimée {eta_text}', human_speed=human_speed(job.throughput.rate), human_rate=human_rate(job.limiter.rate), eta_text=_eta_text(job)),
        ]
        active = list(s.active.values())[:5]
        if active:
            lines.append(tr('en cours : ') + ", ".join(a if len(a) < 60 else "…" + a[-57:] for a in active))
        return Group(bar, Text("\n".join(lines)))

    with Live(render(), refresh_per_second=2, transient=False) as live:
        while thread.is_alive():
            thread.join(0.5)
            live.update(render())
        live.update(render())


def _print_summary(job: Job, res, logfile, dry_run: bool) -> None:
    c = {k: tuple(v) for k, v in res.counts.items()}

    def cnt(status):
        n, b = c.get(status, (0, 0))
        return f"{n} ({human_size(b)})"

    if dry_run:
        print(tr("simulation : rien n'a été envoyé"))
        print(tr('  à copier  : {cnt}  + en cours {cnt2} + en échec {cnt3}', cnt=cnt(J.PENDING), cnt2=cnt(J.IN_PROGRESS), cnt3=cnt(J.FAILED)))
        print(tr('  déjà faits: {cnt}  identiques {cnt2}', cnt=cnt(J.DONE), cnt2=cnt(J.SKIPPED)))
        print(tr('  exclus    : {cnt}  reportés (min_age) {cnt2}', cnt=cnt(J.EXCLUDED), cnt2=cnt(J.DEFERRED)))
        return
    status_txt = {"completed": tr('terminé'), "failed": tr('terminé avec des échecs'), "interrupted": tr('interrompu (reprenable)')}
    print("\n" + tr('{status} en {duration}', status=status_txt.get(res.status, res.status), duration=human_duration(res.seconds)))
    if res.error:
        print(tr('  ERREUR : {res_error}', res_error=res.error))
    print(tr('  envoyés ce lancement : {res_files_done} fichiers, {human_size}', res_files_done=res.files_done, human_size=human_size(res.bytes_sent))
          + (tr(' (+ {size} repris)', size=human_size(res.bytes_resumed)) if res.bytes_resumed else ""))
    print(tr('  déjà identiques sur S3 : {res_files_skipped}', res_files_skipped=res.files_skipped))
    print(tr('  état global : copiés {cnt}, identiques {cnt2}, en échec {cnt3}, restants {cnt4}, en cours {cnt5}', cnt=cnt(J.DONE), cnt2=cnt(J.SKIPPED), cnt3=cnt(J.FAILED), cnt4=cnt(J.PENDING), cnt5=cnt(J.IN_PROGRESS)))
    if c.get(J.EXCLUDED, (0,))[0] or c.get(J.DEFERRED, (0,))[0]:
        print(tr('  exclus {cnt}, reportés (min_age) {cnt2}', cnt=cnt(J.EXCLUDED), cnt2=cnt(J.DEFERRED)))
    if res.files_failed:
        print(tr('  voir les échecs : any2s3 failed {job_profile_name}  (relancer : any2s3 run <profil> --retry-failed)', job_profile_name=job.profile.name))
    print(tr('  rapport : {path}', path=res.report))
    if logfile:
        print(tr('  journal : {path}', path=logfile))


# ---------------------------------------------------------------- autres commandes
def cmd_status(args) -> int:
    profile = _load_profile(args.profile)
    job = Job(profile, args.state_dir, store=_store(args))
    if not job.journal_path.exists():
        print(tr('aucun lancement pour cette tâche'))
        return EXIT_OK
    j = J.Journal(job.journal_path, readonly=True)
    try:
        counts = j.counts()
        if args.json:
            print(json.dumps({k: {"files": n, "bytes": b} for k, (n, b) in counts.items()}, indent=2))
            return EXIT_OK
        labels = [(J.DONE, tr('copiés')), (J.SKIPPED, tr('identiques')), (J.PENDING, tr('à copier')), (J.IN_PROGRESS, tr('en cours')),
                  (J.FAILED, tr('en échec')), (J.DEFERRED, tr('reportés')), (J.EXCLUDED, tr('exclus')), (J.VANISHED, tr('disparus'))]
        for st, label in labels:
            n, b = counts.get(st, (0, 0))
            if n:
                print(f"  {label:12s} {n:>12d}   {human_size(b):>12s}")
        uploads = j.all_uploads()
        if uploads:
            print(tr('  uploads multipart ouverts (reprenables) : {n}', n=len(uploads)))
    finally:
        j.close()
    return EXIT_OK


def cmd_failed(args) -> int:
    profile = _load_profile(args.profile)
    job = Job(profile, args.state_dir, store=_store(args))
    if not job.journal_path.exists():
        print(tr('aucun lancement pour cette tâche'))
        return EXIT_OK
    j = J.Journal(job.journal_path, readonly=True)
    try:
        rows = j.failed_files(limit=args.limit)
        for r in rows:
            print(f"{display_path(r.relpath)}\t{r.error}")
        if not rows:
            print(tr('aucun fichier en échec'))
    finally:
        j.close()
    return EXIT_OK


def cmd_test(args) -> int:
    from .core.probe import Probe

    profile = _load_profile(args.profile)
    _setup_logging(None, args.verbose)
    marks = {"ok": "OK   ", "warn": "ATTENTION", "fail": tr('ÉCHEC'), "skip": "—    "}

    def show(step):
        line = f"[{marks.get(step.status, step.status)}] {step.label}"
        if step.detail:
            line += f" — {step.detail}"
        print(line, flush=True)
        if step.hint:
            print(tr('         conseil : {hint}', hint=step.hint), flush=True)

    res = Probe(profile, _store(args), on_change=show).run()
    head = tr('Tout est prêt') if res['ok'] else tr('{n} problème(s) à corriger', n=res['failures'])
    print("\n" + head + tr(' ({n} avertissement(s), {s} s)', n=res['warnings'], s=res['elapsed']))
    return EXIT_OK if res["ok"] else EXIT_FAILED


def cmd_abort_uploads(args) -> int:
    from .core.s3client import make_client

    profile = _load_profile(args.profile)
    job = Job(profile, args.state_dir, store=_store(args))
    if not job.journal_path.exists():
        print(tr('aucun lancement pour cette tâche'))
        return EXIT_OK
    job._acquire_lock()
    try:
        j = J.Journal(job.journal_path)
        client = make_client(profile, _store(args))
        n = 0
        for fid, upload_id, key in j.all_uploads():
            try:
                client.abort_multipart_upload(Bucket=profile.destination.bucket, Key=key, UploadId=upload_id)
            except Exception as exc:  # noqa: BLE001
                print(f"{key} : {exc}", file=sys.stderr)
            j.drop_upload(fid)
            j.set_status(fid, J.PENDING)
            n += 1
        print(tr('{n} upload(s) multipart annulé(s)', n=n))
        j.close()
    finally:
        job._release_lock()
    return EXIT_OK


def cmd_profile(args) -> int:
    if args.action == "init":
        text = tr(TEMPLATE, name=args.name)
        if args.output:
            if os.path.exists(args.output) and not args.force:
                raise SystemExit(tr('{args_output} existe déjà (--force pour écraser)', args_output=args.output))
            Path(args.output).write_text(text, encoding="utf-8")
            print(tr('profil écrit : {args_output}', args_output=args.output))
        else:
            print(text, end="")
        return EXIT_OK
    profile = _load_profile(args.file)
    if args.action == "validate":
        print(tr('profil valide : {profile_name}', profile_name=profile.name))
        return EXIT_OK
    if args.action == "export":
        out = profile.to_yaml()
        if args.output:
            Path(args.output).write_text(out, encoding="utf-8")
            print(tr('profil exporté : {args_output}', args_output=args.output))
        else:
            print(out, end="")
        return EXIT_OK
    return EXIT_USAGE


def cmd_secret(args) -> int:
    store = _store(args)
    if args.action == "list":
        for n in store.names():
            print(n)
        return EXIT_OK
    if args.action == "delete":
        store.delete(args.name)
        print(tr('secret supprimé : {args_name}', args_name=args.name))
        return EXIT_OK
    if args.action == "set":
        if args.proxy:
            address = proxy_origin(args.proxy_url or input(tr('adresse du proxy (http://hôte:port) : ')))
            user = args.username or input(tr('utilisateur proxy : '))
            pwd = getenv("SECRET_VALUE") or getpass.getpass(tr('mot de passe proxy : '))
            store.set(args.name, {"username": user, "password": pwd, "proxy": address})
        else:
            ak = args.access_key or input("access key : ")
            sk = getenv("SECRET_VALUE") or getpass.getpass("secret key : ")
            store.set(args.name, {"access_key": ak, "secret_key": sk})
        print(tr('secret enregistré : {args_name} (chiffré dans {store_store_file})', args_name=args.name, store_store_file=store.store_file))
        return EXIT_OK
    return EXIT_USAGE


def _diagnostics_on_signal() -> None:
    """Service figé : « systemctl kill -s USR1 any2s3 » écrit dans le journal ce que fait chaque fil
    (même si Python ne répond plus), et USR2 la même chose avec le nom de chaque fil."""
    import faulthandler
    import traceback

    try:
        faulthandler.register(signal.SIGUSR1, file=sys.stderr, all_threads=True)
    except (AttributeError, ValueError, RuntimeError):   # pas de signaux (Windows) ou pas dans le fil principal
        return

    def named(_sig, _frame):
        names = {t.ident: t.name for t in threading.enumerate()}
        out = [f"any2s3 {__version__} : {len(names)} fil(s)"]
        for ident, frame in sys._current_frames().items():
            out.append(f"--- fil {names.get(ident, ident)}")
            out.extend(line.rstrip() for line in traceback.format_stack(frame))
        print("\n".join(out), file=sys.stderr, flush=True)

    signal.signal(signal.SIGUSR2, named)


def cmd_serve(args) -> int:
    # le service ne suit pas la langue du système : chaque utilisateur choisit la sienne dans
    # l'interface, et les journaux suivent le profil (français par défaut, ou ANY2S3_LANG)
    i18n.set_default(None)
    try:
        import uvicorn

        from .web.app import create_app
        from .web.store import ServerConfig
    except ImportError:
        print(tr("ERREUR : l'interface web demande les dépendances « web » : pip install 'any2s3[web]'"), file=sys.stderr)
        return EXIT_USAGE
    cfg = ServerConfig.load(Path(args.state_dir))
    host = args.host or cfg.host
    port = args.port or cfg.port
    _setup_logging(None, args.verbose)
    from .web.jobs import NoFileEvents

    logging.getLogger().handlers[0].setLevel(logging.INFO)
    logging.getLogger().handlers[0].addFilter(NoFileEvents())
    _diagnostics_on_signal()
    app = create_app(args.state_dir, cfg)
    if not app.state.db.users():
        print(tr('aucun utilisateur : créer un administrateur avec « any2s3 user add <nom> --role admin »'), file=sys.stderr)
    print(tr('any2s3 {version} : http://{host}:{port}  (état : {args_state_dir})', version=__version__, host=host, port=port, args_state_dir=args.state_dir))
    uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=True, forwarded_allow_ips="127.0.0.1")
    return EXIT_OK


def cmd_user(args) -> int:
    from .web.store import ServerDB

    db = ServerDB(Path(args.state_dir) / "server.db")
    try:
        if args.action == "list":
            for u in db.users():
                print(f"{u['username']}\t{u['role']}")
            return EXIT_OK
        if args.action == "delete":
            db.delete_user(args.name)
            print(tr('utilisateur supprimé : {args_name}', args_name=args.name))
            return EXIT_OK
        pwd = getenv("PASSWORD")
        if not pwd:
            pwd = getpass.getpass(tr('mot de passe (10 caractères min.) : '))
            if pwd != getpass.getpass("confirmation : "):
                print(tr('ERREUR : les mots de passe diffèrent'), file=sys.stderr)
                return EXIT_USAGE
        if args.action == "add":
            db.add_user(args.name, pwd, args.role)
            print(tr('utilisateur créé : {args_name} ({args_role})', args_name=args.name, args_role=args.role))
        else:
            db.update_user(args.name, password=pwd)
            print(tr('mot de passe changé : {args_name}', args_name=args.name))
        return EXIT_OK
    finally:
        db.close()


# ---------------------------------------------------------------- parseur
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="any2s3", description=tr('Migration robuste de fichiers vers S3.'))
    p.add_argument("--version", action="version", version=f"any2s3 {__version__}")
    p.add_argument("--state-dir", default=str(default_state_dir()),
                   help=tr("répertoire d'état : journaux, rapports, secrets (défaut : %(default)s)"))
    p.add_argument("-v", "--verbose", action="store_true", help=tr('journal détaillé'))
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help=tr('lancer ou reprendre une copie'))
    r.add_argument("profile")
    r.add_argument("-n", "--dry-run", action="store_true", help=tr('scanner seulement, ne rien envoyer'))
    r.add_argument("--retry-failed", action="store_true", help=tr('remettre les échecs à zéro avant de lancer'))
    r.add_argument("--reset", action="store_true", help=tr("oublier l'état de la tâche et repartir de zéro"))
    r.add_argument("--full-scan", action="store_true",
                   help=tr('re-parcourir toute la source même pour une reprise (pas de reprise rapide)'))
    r.add_argument("--keep-journal", action="store_true",
                   help=tr('source/destination modifiée mais même stockage (autre adresse) : garder le suivi'))
    r.add_argument("--no-progress", action="store_true", help=tr('pas de barre de progression (une ligne / 30 s)'))
    r.set_defaults(func=cmd_run)

    s = sub.add_parser("status", help=tr('état de la tâche'))
    s.add_argument("profile")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_status)

    f = sub.add_parser("failed", help=tr('lister les fichiers en échec'))
    f.add_argument("profile")
    f.add_argument("--limit", type=int, default=None)
    f.set_defaults(func=cmd_failed)

    t = sub.add_parser("test", help=tr('tester la source, la connexion S3 et le proxy'))
    t.add_argument("profile")
    t.set_defaults(func=cmd_test)

    a = sub.add_parser("abort-uploads", help=tr('annuler les uploads multipart ouverts de la tâche'))
    a.add_argument("profile")
    a.set_defaults(func=cmd_abort_uploads)

    pr = sub.add_parser("profile", help=tr('créer, valider, exporter un profil'))
    prs = pr.add_subparsers(dest="action", required=True)
    pi = prs.add_parser("init", help=tr('écrire un profil modèle'))
    pi.add_argument("name")
    pi.add_argument("-o", "--output")
    pi.add_argument("--force", action="store_true")
    pv = prs.add_parser("validate")
    pv.add_argument("file")
    pe = prs.add_parser("export", help=tr('réécrire le profil normalisé (sans secret)'))
    pe.add_argument("file")
    pe.add_argument("-o", "--output")
    pr.set_defaults(func=cmd_profile)

    se = sub.add_parser("secret", help=tr('gérer les secrets chiffrés'))
    ses = se.add_subparsers(dest="action", required=True)
    ss = ses.add_parser("set")
    ss.add_argument("name")
    kind = ss.add_mutually_exclusive_group()
    kind.add_argument("--s3", action="store_true", help=tr('paire de clés S3 (défaut)'))
    kind.add_argument("--proxy", action="store_true", help=tr('identifiant proxy'))
    ss.add_argument("--access-key")
    ss.add_argument("--username")
    ss.add_argument("--proxy-url", help=tr("adresse du proxy (http://hôte:port) : l'identifiant ne sera envoyé qu'à elle"))
    ses.add_parser("list")
    sd = ses.add_parser("delete")
    sd.add_argument("name")
    se.set_defaults(func=cmd_secret)

    sv = sub.add_parser("serve", help=tr("lancer l'interface web"))
    sv.add_argument("--host", help=tr("adresse d'écoute (défaut : server.yaml, sinon 127.0.0.1)"))
    sv.add_argument("--port", type=int, help=tr('port (défaut : server.yaml, sinon 8080)'))
    sv.set_defaults(func=cmd_serve)

    us = sub.add_parser("user", help=tr("gérer les comptes de l'interface web"))
    uss = us.add_subparsers(dest="action", required=True)
    ua = uss.add_parser("add")
    ua.add_argument("name")
    ua.add_argument("--role", choices=["viewer", "operator", "admin"], default="viewer")
    up = uss.add_parser("passwd")
    up.add_argument("name")
    uss.add_parser("list")
    ud = uss.add_parser("delete")
    ud.add_argument("name")
    us.set_defaults(func=cmd_user)
    return p


def main(argv: list[str] | None = None) -> int:
    # la commande parle la langue de la session (ANY2S3_LANG, sinon LANG / LC_ALL), français par défaut
    i18n.set_default(i18n.system_lang())
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except SystemExit:
        raise
    except (KeyError, FileNotFoundError, PermissionError, ValueError) as exc:
        print(tr('ERREUR : {exc}', exc=exc), file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
