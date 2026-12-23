"""Exécution des tâches dans le serveur : une tâche par profil, en arrière-plan."""

from __future__ import annotations

from any2s3.i18n import N_, tr

import csv
import io
import json
import logging
import os
import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

from ..core import journal as J
from dataclasses import asdict

from ..core import activity, filesearch, insights, searchindex
from ..core.diagnose import explain
from ..core.engine import PHASE_LABELS, Job, JobLocked, TargetMismatch, target_change
from ..core.keys import csv_text, display_path
from ..core.logfiles import (erased_files, first_stamp, forward_lines, matching_lines_reversed, reverse_lines, run_files,
                             run_handler)
from ..profiles.model import Profile
from ..secrets import SecretStore
from ..units import parse_size

log = logging.getLogger(__name__)

LOG_FORMAT = "%(asctime)s %(levelname)s %(threadName)s : %(message)s"
LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:,\d+)? (DEBUG|INFO|WARNING|ERROR|CRITICAL) (\S+) : (.*)$")
LEVELS = {"errors": logging.WARNING, "normal": logging.INFO, "files": logging.INFO, "debug": logging.DEBUG}


class JobLogFilter(logging.Filter):
    """Messages d'une tâche (fils « <nom>:… ») au niveau du profil ; une ligne par fichier en « files »
    et « debug » seulement ; en « debug », le détail interne de any2s3 mais pas celui de boto."""

    def __init__(self, tag: str, level: str):
        super().__init__()
        self.tag, self.level = tag, level
        self.threshold = LEVELS.get(level, logging.INFO)

    def filter(self, record: logging.LogRecord) -> bool:
        if not record.threadName.startswith(self.tag):
            return False
        if record.name == "any2s3.files":
            return self.level in ("files", "debug")
        if record.levelno < self.threshold:
            return False
        if record.levelno < logging.INFO and not record.name.startswith("any2s3"):
            return False
        return True


class NoFileEvents(logging.Filter):
    """Pour le journal du service (journald) : pas de ligne par fichier."""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.name != "any2s3.files"


_reverse_lines = reverse_lines   # ancien nom


STATUS_FR = {J.DONE: N_("copié"), J.SKIPPED: N_("identique"), J.FAILED: N_("échec"), J.PENDING: N_("à copier"),
             J.IN_PROGRESS: N_("en cours"), J.EXCLUDED: N_("exclu"), J.DEFERRED: N_("reporté"), J.VANISHED: N_("disparu")}


def _csv_header() -> list[str]:
    return [tr('statut'), tr('chemin'), tr('clé S3'), tr('taille'), tr('date de modification (source)'), tr('début de copie'),
            tr('fin de copie'), tr('durée (s)'), tr('débit (o/s)'), "sha256", tr('essais'), tr('erreur')]


class JobManager:
    def __init__(self, state_dir: Path, store: SecretStore, client_factory=None):
        self.state_dir = Path(state_dir)
        self.store = store
        self.client_factory = client_factory  # pour les tests : profil -> client S3
        self._jobs: dict[str, Job] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._errors: dict[str, str] = {}
        self._lock = threading.Lock()
        self._tracking_guard = threading.Lock()
        self._shutting_down = False
        self._insights: dict[str, dict] = {}         # nom -> {"data", "sig", "at", "error"}
        self._computing: dict[str, threading.Thread] = {}
        self._activity: activity.ActivityStore | None = None
        self._tracking: dict[str, threading.Lock] = {}   # tâche en cours ou suivi en conversion, pas les deux
        # les messages de any2s3 sont tous émis ; chaque journal (service, tâche) filtre selon son niveau
        logging.getLogger("any2s3").setLevel(logging.DEBUG)

    # ------------------------------------------------------------ historique d'activité et analyse
    @property
    def activity(self) -> activity.ActivityStore:
        with self._lock:
            if self._activity is None:
                self._activity = activity.ActivityStore(self.state_dir)
            return self._activity

    def backfill_activity(self) -> int:
        """Reprend les lancements faits par une version précédente dans l'historique d'activité."""
        try:
            n = activity.backfill(self.activity, self.state_dir)
        except (sqlite3.Error, OSError) as exc:
            log.warning(tr("historique d'activité non repris : %s"), exc)
            return 0
        if n:
            log.info(tr("historique d'activité : %d lancement(s) repris des versions précédentes"), n)
        return n

    def insights(self, name: str, *, wait: float = 6.0, source_kind: str = "files") -> dict:
        """Répartitions du suivi d'une tâche. Calcul en arrière-plan, un seul à la fois par tâche, gardé
        d'autant plus longtemps qu'il a été long (des millions de fichiers) ; `computing` : résultat à venir.
        Un résultat pris pendant une copie n'est plus servi comme définitif une fois la copie finie."""
        jp = self.journal_path(name)
        if not jp.exists():
            return {"data": None, "computing": False, "error": None}
        with self._lock:
            c = self._insights.get(name)
            t = self._computing.get(name)
            sig = self._journal_signature(jp)
            thread = self._threads.get(name)
            run = (thread, bool(thread and thread.is_alive()))
            recent = c is not None and time.time() - c["at"] < max(5.0, 20 * c["seconds"])
            fresh = c is not None and (c["sig"] == sig or (recent and (run[1] or c["run"] == run)))
            if not fresh and (t is None or not t.is_alive()):
                t = threading.Thread(target=self._compute_insights, args=(name, jp, sig, run), name=f"insights-{name}",
                                     daemon=True)
                self._computing[name] = t
                t.start()
        if not fresh and t is not None:
            t.join(wait if c is None else 0.5)
        with self._lock:
            c = self._insights.get(name)
            busy = bool(self._computing.get(name) and self._computing[name].is_alive())
        data = c and c["data"]
        if data:
            data = {**data, "slowest": [{**{k: v for k, v in s.items() if k != "relpath"},
                                         "path": display_path(s["relpath"])} for s in data["slowest"]],
                    "failures": [{**f, "diagnosis": explain(f["code"], f["message"] or "", source_kind=source_kind)}
                                 for f in data["failures"]]}
        return {"data": data, "computing": busy, "error": c and c["error"]}

    @staticmethod
    def _journal_signature(jp: Path) -> tuple:
        out = []
        for f in (jp, Path(str(jp) + "-wal")):
            try:
                st = f.stat()
                out.append((st.st_mtime_ns, st.st_size))
            except OSError:
                out.append(None)
        return tuple(out)

    def _compute_insights(self, name: str, jp: Path, sig: tuple, run: tuple) -> None:
        t0 = time.monotonic()
        try:   # sous Linux la priorité se règle par fil : l'analyse cède le processeur à la copie
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 15)
        except OSError:
            pass
        try:
            data, error = insights.compute(jp), None
        except (sqlite3.Error, OSError) as exc:
            data, error = None, str(exc)
        with self._lock:
            old = self._insights.get(name)
            self._insights[name] = {"data": data or (old and old["data"]), "error": error, "sig": sig, "run": run,
                                    "at": time.time(), "seconds": time.monotonic() - t0}

    def tracking_lock(self, name: str) -> threading.Lock:
        with self._tracking_guard:
            return self._tracking.setdefault(name, threading.Lock())

    def _marker(self, name: str) -> Path:
        return self.state_dir / "jobs" / name / ".running"

    def resume_interrupted(self, profiles) -> list[str]:
        """Relance les tâches qu'un arrêt du service, un redémarrage ou un plantage du serveur a
        interrompues (réglage du profil : resilience.after_restart = auto). En « manual », la tâche
        attend un clic sur « Reprendre » ; le marqueur reste pour l'afficher."""
        resumed = []
        for marker in sorted((self.state_dir / "jobs").glob("*/.running")):
            name = marker.parent.name
            try:
                profile = profiles.get(name)
            except Exception as exc:  # noqa: BLE001
                log.error(tr('reprise de %s impossible : profil illisible (%s)'), name, exc)
                continue
            if profile.resilience.after_restart == "manual":
                log.info(tr("tâche %s interrompue par l'arrêt du serveur : reprise manuelle (réglage du profil)"), name)
                continue
            try:
                self.start(profile)
                resumed.append(name)
                log.info(tr("tâche %s relancée après l'arrêt du serveur"), name)
            except Exception as exc:  # noqa: BLE001
                log.error(tr('reprise de %s impossible : %s'), name, exc)
                marker.unlink(missing_ok=True)
        return resumed

    def interrupted_by_restart(self, name: str) -> float | None:
        """Heure de lancement d'une tâche coupée par un arrêt du serveur et pas encore reprise."""
        marker = self._marker(name)
        if self.running(name) or not marker.exists():
            return None
        try:
            return float(marker.read_text().strip() or marker.stat().st_mtime)
        except (OSError, ValueError):
            return None

    def resume_info(self, name: str) -> dict:
        """La prochaine reprise peut-elle partir de la liste du dernier scan (sans re-parcourir) ?"""
        jp = self.journal_path(name)
        if not jp.exists():
            return {"quick": False}
        try:
            j = J.Journal(jp, readonly=True)
        except sqlite3.Error:
            return {"quick": False}
        try:
            c = j.counts()
            left = sum(c.get(x, (0, 0))[0] for x in (J.PENDING, J.IN_PROGRESS, J.FAILED))
            complete = j.get_meta("scan_complete")
            quick = bool(left and j.get_meta("run_state") in ("running", "interrupted")
                         and complete is not None and complete == j.get_meta("scan_id"))
            return {"quick": quick, "left": left, "scan_finished_at": j.get_meta("scan_finished_at")}
        except sqlite3.Error:
            return {"quick": False}
        finally:
            j.close()

    # ------------------------------------------------------------ cycle de vie
    def running(self, name: str) -> bool:
        t = self._threads.get(name)
        return bool(t and t.is_alive())

    def start(self, profile: Profile, *, retry_failed: bool = False, dry_run: bool = False,
              on_target_change: str = "ask", full_scan: bool = False) -> Job:
        """on_target_change : que faire si la source ou la destination a changé depuis le dernier
        lancement alors que des fichiers ont déjà été copiés : « ask » (erreur TargetMismatch avec le
        détail, pour demander à l'utilisateur), « reset » (repartir de zéro) ou « keep » (même stockage)."""
        with self._lock:
            if self.running(profile.name):
                raise JobLocked(tr('la tâche « {profile_name} » tourne déjà', profile_name=profile.name))
            reset = keep = False
            info = target_change(profile, self.journal_path(profile.name))
            if info:
                if on_target_change == "reset":
                    reset = True
                elif on_target_change == "keep" or (info["copied_files"] == 0 and info["open_uploads"] == 0):
                    keep = True
                else:
                    raise TargetMismatch(tr('la source ou la destination a changé depuis le dernier lancement'), info)
            client = self.client_factory(profile) if self.client_factory else None
            job = Job(profile, self.state_dir, store=self.store, client=client)
            job.full_scan = full_scan
            self._jobs[profile.name] = job
            self._errors.pop(profile.name, None)
            marker = self._marker(profile.name)
            if not dry_run:
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text(str(time.time()))

            def run():
                handler = self._file_handler(job)
                lock = self.tracking_lock(profile.name)
                if not lock.acquire(blocking=False):   # conversion du suivi en cours : on attend sa fin
                    job.set_phase("upgrade")
                    lock.acquire()
                try:
                    searchindex.check(self.journal_path(profile.name))
                    job.run(retry_failed=retry_failed, dry_run=dry_run, reset=reset, keep_target=keep)
                except Exception as exc:  # noqa: BLE001
                    log.exception(tr('tâche %s'), profile.name)
                    self._errors[profile.name] = str(exc)
                finally:
                    lock.release()
                    # arrêt du service : le marqueur reste, la tâche repartira au prochain démarrage
                    if not self._shutting_down:
                        marker.unlink(missing_ok=True)
                    logging.getLogger().removeHandler(handler)
                    handler.close()

            t = threading.Thread(target=run, name=f"{profile.name}:job", daemon=True)
            self._threads[profile.name] = t
            t.start()
            return job

    def _file_handler(self, job: Job) -> logging.Handler:
        """Journal d'activité de ce lancement : logs/<lancement>.log, au niveau choisi dans le profil.

        Seuls les messages des fils de cette tâche y entrent (plusieurs tâches peuvent tourner)."""
        logs = job.dir / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        lg = job.profile.logs
        h = run_handler(logs / f"{job.run_id}.log", max_bytes=parse_size(lg.max_size), max_files=lg.max_files,
                        compress=lg.compress)
        h.setLevel(logging.DEBUG)
        h.setFormatter(logging.Formatter(LOG_FORMAT))
        h.addFilter(JobLogFilter(job.tag, job.profile.logs.level))
        logging.getLogger().addHandler(h)
        return h

    def get(self, name: str) -> Job | None:
        return self._jobs.get(name)

    def pause(self, name: str) -> None:
        self._require_running(name).pause()

    def resume(self, name: str) -> None:
        self._require_running(name).resume()

    def apply_live(self, name: str, profile: Profile) -> bool:
        """Nouveau débit et nouveau planning appliqués à la copie en cours ; True si elle tourne."""
        job = self._jobs.get(name)
        if job is None or not self.running(name):
            return False
        job.apply_live(profile)
        return True

    def set_schedule(self, name: str, model) -> bool:
        """Applique un planning à la tâche si elle tourne ; renvoie True si c'est le cas."""
        job = self._jobs.get(name)
        if job is None or not self.running(name):
            return False
        job.set_schedule(model)
        return True

    def stop(self, name: str) -> None:
        self._require_running(name).stop.set()

    def _require_running(self, name: str) -> Job:
        job = self._jobs.get(name)
        if job is None or not self.running(name):
            raise KeyError(tr('la tâche « {name} » ne tourne pas', name=name))
        return job

    def stop_all(self, timeout: float = 90) -> None:
        self._shutting_down = True
        for job in list(self._jobs.values()):
            job.stop.set()
        deadline = time.time() + timeout
        for t in list(self._threads.values()):
            t.join(max(0.1, deadline - time.time()))

    # ------------------------------------------------------------ état
    def journal_path(self, name: str) -> Path:
        return self.state_dir / "jobs" / name / "journal.db"

    def last_summary(self, name: str) -> dict | None:
        reports = sorted((self.state_dir / "jobs" / name / "reports").glob("*-summary.json"))
        if not reports:
            return None
        try:
            return json.loads(reports[-1].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def counts(self, name: str) -> dict:
        jp = self.journal_path(name)
        if not jp.exists():
            return {}
        try:
            j = J.Journal(jp, readonly=True)
        except sqlite3.Error:
            return {}
        try:
            return {k: {"files": n, "bytes": b} for k, (n, b) in j.counts().items()}
        except sqlite3.Error:  # journal en cours de création par la tâche
            return {}
        finally:
            j.close()

    def state(self, name: str, *, detail: bool = False) -> dict:
        job = self._jobs.get(name)
        running = self.running(name)
        st: dict = {"name": name, "running": running, "error": self._errors.get(name)}
        counts = self.counts(name)
        st["counts"] = counts
        if job is not None and (running or job.result is not None):
            s = job.stats
            eta = job.eta() if running and job.phase == "copy" else None
            avg_bps, avg_fps, copy_secs = job.throughput.averages()
            scan = job.scan_live
            st.update({
                "run_id": job.run_id,
                "phase": job.phase,
                "phase_label": tr(PHASE_LABELS.get(job.phase, job.phase)),
                "phase_since": job.phases[-1][0],
                "paused": job.user_paused,
                "total_bytes": job.total_bytes,
                "total_files": job.total_files,
                "progress_bytes": s.progress_live,
                "files_done": s.files_done,
                "files_skipped": s.files_skipped,
                "files_failed": s.files_failed,
                "files_active": len(s.files),
                "bytes_sent": s.bytes_sent,
                "bytes_resumed": s.bytes_resumed,
                "throughput": job.throughput.rate if running else 0,
                "throughput_avg": avg_bps,
                "throughput_peak": max(job.throughput.peak, avg_bps),
                "files_rate": job.throughput.files_rate if running else 0,
                "files_rate_avg": avg_fps,
                "copy_seconds": copy_secs,
                "rate_limit": job.limiter.rate if running else None,
                "eta": eta.isoformat() if eta else None,
                "started_at": job.started_at,
                "last_activity": self._last_activity(job),
                "scan": {**{k: v for k, v in scan.__dict__.items() if k != "errors"},
                         "errors": len(scan.errors)} if scan else None,
                "log_level": job.profile.logs.level,
                "outage": job.outage_view() if running else None,
                "outages": job.outages,
                "quick_resume": job.quick_resume,
                "resilience": job.profile.resilience.model_dump(),
                "bottleneck": insights.bottleneck(s.io_view()),
            })
            if running and not detail:   # tableau de bord : petite courbe des 2 dernières minutes
                st["spark"] = [{"t": p["t"], "bps": p["bps"], "throttled": p["throttled"]}
                               for p in job.history.snapshot()[-120:]]
            if detail:
                st["active"] = s.activity(30)
                st["history"] = job.history.snapshot()
                st["phases"] = job.phase_timeline()
            if job.result is not None and not running:
                st["result"] = self._result_view(asdict(job.result), detail)
        if not running:
            summary = self.last_summary(name)
            if summary:
                st.setdefault("result", self._result_view(summary, detail))
                st["last_run"] = summary.get("finished_at")
            st["interrupted_by_restart"] = self.interrupted_by_restart(name)
            if detail:
                st["resume"] = self.resume_info(name)
        st["status"] = self._status_word(st)
        return st

    @staticmethod
    def _last_activity(job: Job) -> float:
        """Dernier signe de vie : un compteur qui bouge (copie) ou un répertoire parcouru (scan)."""
        if job.phase == "scan" and job.scan_live is not None:
            return job.phases[-1][0] + job.scan_live.seconds
        if job.phase in ("copy", "finishing"):
            return job.stats.last_event
        return time.time()

    @staticmethod
    def _result_view(r: dict, detail: bool) -> dict:
        keys = ("status", "error", "seconds", "report", "run_id", "started_at", "finished_at", "files_done",
                "files_skipped", "files_failed", "bytes_sent", "bytes_resumed", "avg_bps", "avg_files_per_sec",
                "peak_bps", "scan_seconds", "copy_seconds", "scan", "outages", "quick_resume")
        out = {k: r.get(k) for k in keys}
        out["bottleneck"] = insights.bottleneck(r.get("io"))
        if detail:
            out["history"] = r.get("history") or []
            out["phases"] = r.get("phases") or []
        return out

    # ------------------------------------------------------------ historique des lancements
    def runs(self, name: str, limit: int = 50) -> list[dict]:
        rdir = self.state_dir / "jobs" / name / "reports"
        out = []
        for f in sorted(rdir.glob("*-summary.json"), reverse=True)[:limit]:
            try:
                r = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            run_id = r.get("run_id") or f.name.split("-summary.json")[0]
            view = self._result_view(r, False)
            view["run_id"] = run_id
            view["has_log"] = bool(self._log_files(name, run_id))
            out.append(view)
        return out

    def run_detail(self, name: str, run_id: str) -> dict | None:
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}", run_id):
            return None
        f = self.state_dir / "jobs" / name / "reports" / f"{run_id}-summary.json"
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        view = self._result_view(r, True)
        view["run_id"] = run_id
        return view

    # ------------------------------------------------------------ journal d'activité
    def log_runs(self, name: str) -> list[str]:
        logs = self.state_dir / "jobs" / name / "logs"
        ids = {p.name.split(".log")[0] for p in logs.glob("*.log*")}
        return sorted((i for i in ids if re.fullmatch(r"(run-)?[0-9]{8}-[0-9]{6}|server", i)), reverse=True)

    def _log_files(self, name: str, run_id: str) -> list[Path]:
        """Fichiers d'un lancement, du plus ancien au plus récent (rotations comprises, compressées ou non)."""
        return run_files(self.state_dir / "jobs" / name / "logs", run_id)

    @staticmethod
    def _line_filter(level: str, search: str, since: str = "", until: str = ""):
        minimum = {"": 0, "debug": 10, "info": 20, "warning": 30, "error": 40}.get(level, 0)
        needle = search.lower()
        since, until = since.replace("T", " "), until.replace("T", " ")

        def parse(raw: str):
            m = LOG_LINE.match(raw)
            return m.groups() if m else ("", "INFO", "", raw)

        def keep(raw: str) -> bool:
            if needle and needle not in raw.lower():
                return False
            t, lvl, _thread, msg = parse(raw)
            if needle and needle not in msg.lower():
                return False
            if getattr(logging, lvl, 20) < minimum:
                return False
            if since and t and t < since:
                return False
            if until and t and t > until:
                return False
            return True

        return keep, parse

    def log_lines(self, name: str, run_id: str | None = None, *, level: str = "", search: str = "",
                  limit: int = 500) -> dict:
        runs = self.log_runs(name)
        job = self._jobs.get(name)
        if not run_id:
            run_id = job.run_id if job is not None and self.running(name) else (runs[0] if runs else None)
        if run_id is None or run_id not in runs:
            return {"run": run_id, "runs": runs, "lines": [], "truncated": False, "erased": None}
        keep, parse = self._line_filter(level, search)
        out: list[dict] = []
        truncated = False
        for f in reversed(self._log_files(name, run_id)):
            got, more = matching_lines_reversed(f, keep, limit - len(out))
            for raw in got:
                t, lvl, thread, msg = parse(raw)
                out.append({"t": t, "level": lvl, "thread": thread.split(":", 1)[-1], "msg": msg})
            if more or len(out) >= limit:
                truncated = more or len(out) >= limit
                break
        out.reverse()
        return {"run": run_id, "runs": runs, "lines": out, "truncated": truncated,
                "erased": self.erased_logs(name, run_id)}

    @staticmethod
    def _covers(since: str, until: str):
        """Ce fichier de journal peut-il contenir des lignes de la période ? (évite d'ouvrir les autres)"""
        def when(v: str) -> float | None:
            try:
                return datetime.fromisoformat(v).timestamp() if v else None
            except ValueError:
                return None
        lo, hi = when(since), when(until)

        def covers(f: Path) -> bool:
            if lo is not None and f.stat().st_mtime < lo - 60:      # dernière écriture avant la période
                return False
            if hi is not None:
                start = when(first_stamp(f).split(",")[0])
                if start is not None and start > hi + 7200:         # marge pour le changement d'heure
                    return False
            return True
        return covers

    def erased_logs(self, name: str, run_id: str) -> dict | None:
        """Lignes les plus anciennes de ce lancement effacées par la limite de taille : jusqu'à quand ?"""
        n = erased_files(self.state_dir / "jobs" / name / "logs" / f"{run_id}.purge")
        files = self._log_files(name, run_id) if n else []
        return {"run": run_id, "files": n, "before": first_stamp(files[0])[:19]} if files else None

    def _erased_runs(self, name: str, runs: list[str]) -> list[dict]:
        return [e for e in (self.erased_logs(name, r) for r in runs) if e]

    def search_logs(self, name: str, *, search: str = "", level: str = "", since: str = "", until: str = "",
                    limit: int = 500, cursor: str = "", budget: float | None = None) -> dict:
        """Recherche dans tous les lancements gardés (fichiers compressés compris), du plus récent au plus
        ancien ; `since` / `until` : « AAAA-MM-JJ HH:MM » (heure locale du serveur).

        Avec `budget` (secondes), la réponse arrive par morceaux : `next` est à redonner dans `cursor` pour
        continuer. Il désigne le dernier fichier lu par la date de sa première ligne, qui ne change pas quand
        les fichiers tournent pendant une copie."""
        keep, parse = self._line_filter(level, search, since, until)
        covers = self._covers(since, until)
        runs = self.log_runs(name)
        at_run, _, at_stamp = cursor.partition("|")
        end = None if budget is None else time.monotonic() + budget
        out: list[dict] = []
        truncated, scanned, following = False, 0, None
        for run_id in runs:
            if at_run and run_id > at_run:
                continue
            for f in reversed(self._log_files(name, run_id)):
                stamp = first_stamp(f) if end is not None else ""
                if run_id == at_run and not stamp < at_stamp:
                    continue
                if end is not None and time.monotonic() > end and following is not None:
                    return {"lines": out, "truncated": False, "runs_searched": scanned, "runs": runs, "next": following,
                            "erased": []}
                following = f"{run_id}|{stamp}"
                try:
                    if not covers(f):
                        continue
                    got, more = matching_lines_reversed(f, keep, limit - len(out))
                except OSError:      # effacé entre-temps par la rotation
                    continue
                for raw in got:
                    t, lvl, thread, msg = parse(raw)
                    out.append({"run": run_id, "t": t, "level": lvl, "thread": thread.split(":", 1)[-1], "msg": msg})
                if more or len(out) >= limit:
                    truncated = True
                    break
            scanned += 1
            if truncated:
                break
        return {"lines": out, "truncated": truncated, "runs_searched": scanned, "runs": runs, "next": None,
                "erased": self._erased_runs(name, runs)}

    def iter_search(self, name: str, *, search: str = "", level: str = "", since: str = "", until: str = ""):
        """Toutes les lignes trouvées, dans l'ordre chronologique (export, sans limite)."""
        keep, _parse = self._line_filter(level, search, since, until)
        covers = self._covers(since, until)
        for run_id in reversed(self.log_runs(name)):
            for f in self._log_files(name, run_id):
                if not covers(f):
                    continue
                for raw in forward_lines(f):
                    if keep(raw):
                        yield f"{run_id} {raw}\n"

    def log_path_list(self, name: str, run_id: str) -> list[Path]:
        if run_id not in self.log_runs(name):
            return []
        return self._log_files(name, run_id)

    @staticmethod
    def _status_word(st: dict) -> str:
        if st.get("running"):
            if st.get("outage"):
                return f"waiting_{st['outage']['kind']}"
            if st.get("paused"):
                return "paused"
            if st.get("phase") in ("init", "connect"):
                return "starting"
            if st.get("phase") in ("scan", "prepare"):
                return "scanning"
            if st.get("rate_limit") == 0:
                return "scheduled_pause"
            if st.get("rate_limit"):
                return "throttled"
            return "running"
        if st.get("error"):
            return "error"
        if st.get("interrupted_by_restart"):
            return "interrupted"
        res = (st.get("result") or {}).get("status")
        failed = (st.get("counts") or {}).get(J.FAILED, {}).get("files", 0)
        if res == "interrupted":
            return "interrupted"
        if failed or res == "failed":
            return "failed"
        if res == "completed":
            return "completed"
        return "never_run"

    @staticmethod
    def relative_path(profile: Profile, text: str) -> str:
        """Chemin complet collé par l'utilisateur -> chemin relatif à la source, comme dans le suivi."""
        src = profile.source
        if src.type == "s3":
            roots = [f"s3://{src.s3.bucket}/{src.s3.prefix}"]  # type: ignore[union-attr]
        else:
            roots = [os.path.abspath(src.path).rstrip("/") + "/"]  # type: ignore[arg-type]
        for root in roots:
            if text.startswith(root):
                return text[len(root):]
            if text.rstrip("/") + "/" == root:
                return ""
        return text

    def find_files(self, name: str, q: filesearch.Query, *, budget: float | None = 10.0) -> filesearch.Result:
        """Fichiers de la tâche : filtres, tri, page (voir core/filesearch)."""
        jp = self.journal_path(name)
        if not jp.exists():
            return filesearch.Result(found=0)
        try:
            j = J.Journal(jp, readonly=True)
        except sqlite3.Error:
            return filesearch.Result()
        try:
            res = filesearch.search(j, q, budget=budget)
            res.rows = [self._file_view(r) for r in res.rows]
            return res
        except sqlite3.Error as exc:   # suivi en cours de création par la tâche
            log.debug("find_files %s : %s", name, exc)
            return filesearch.Result()
        finally:
            j.close()

    def files(self, name: str, statuses: tuple[str, ...] | None, limit: int = 100, offset: int = 0, *,
              search: str = "", order: str = "recent") -> list[dict]:
        return self.find_files(name, filesearch.Query(statuses=statuses, text=search, order=order, limit=limit + offset)).rows[offset:]

    @staticmethod
    def _file_view(r: dict) -> dict:
        started, finished = r["started"], r["finished"]
        duration = (finished - started) if started and finished and finished >= started else None
        rate = r["size"] / duration if duration and r["status"] == J.DONE and duration > 0 else None
        return {"id": r["id"], "path": display_path(r["relpath"]), "key": r["key"], "size": r["size"],
                "mtime": r["mtime_ns"] / 1e9 if r["mtime_ns"] else None, "status": r["status"],
                "error": r["error"], "attempts": r["attempts"], "sha256": r["sha256"],
                "started": started, "finished": finished, "duration": duration, "rate": rate}

    def files_csv(self, name: str, q: filesearch.Query):
        """Export complet (générateur de lignes CSV), par lots : mémoire constante."""
        jp = self.journal_path(name)
        if not jp.exists():
            yield ";".join(_csv_header()) + "\r\n"
            return
        j = J.Journal(jp, readonly=True)
        try:
            buf = io.StringIO()
            w = csv.writer(buf, delimiter=";")
            w.writerow(_csv_header())
            fmt = lambda t: datetime.fromtimestamp(t).isoformat(sep=" ", timespec="seconds") if t else ""  # noqa: E731
            yield buf.getvalue()     # tout de suite : le navigateur sait que l'export a commencé
            buf.seek(0)
            buf.truncate()
            for rows in filesearch.batches(j, q):
                for r in rows:
                    v = self._file_view(r)
                    w.writerow([tr(STATUS_FR.get(v["status"], v["status"])), csv_text(v["path"]), csv_text(v["key"] or ""), v["size"],
                                fmt(v["mtime"]), fmt(v["started"]), fmt(v["finished"]),
                                f"{v['duration']:.2f}" if v["duration"] is not None else "",
                                int(v["rate"]) if v["rate"] else "", v["sha256"] or "", v["attempts"], csv_text(v["error"] or "")])
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate()
        finally:
            j.close()

    def reset(self, name: str) -> None:
        """Oublie le suivi de la tâche (journal) ; rapports et journaux d'activité sont gardés."""
        if self.running(name):
            raise JobLocked(tr("la tâche tourne : l'arrêter avant de réinitialiser son suivi"))
        self._not_converting(name)
        base = self.journal_path(name)
        for suffix in ("", "-wal", "-shm"):
            Path(str(base) + suffix).unlink(missing_ok=True)
        searchindex.remove(base)
        self._jobs.pop(name, None)
        self._errors.pop(name, None)
        log.info(tr('suivi de la tâche %s réinitialisé'), name)

    # ------------------------------------------------------------ fiche d'un fichier
    def _not_converting(self, name: str) -> None:
        if not self.running(name) and self.tracking_lock(name).locked():
            raise JobLocked(tr("le suivi de cette tâche est en cours de conversion : réessayer dans quelques minutes"))

    def _journal_for_write(self, name: str) -> tuple[J.Journal, bool]:
        """Journal de la tâche : celui de la copie en cours, ou ouvert pour l'occasion (à refermer)."""
        job = self._jobs.get(name)
        if job is not None and self.running(name) and job.journal is not None:
            return job.journal, False
        self._not_converting(name)
        return J.Journal(self.journal_path(name)), True

    def _source_path(self, profile: Profile, relpath: bytes) -> str:
        src = profile.source
        if src.type == "s3":
            return f"s3://{src.s3.bucket}/{src.s3.prefix}{relpath.decode('utf-8', 'replace')}"  # type: ignore[union-attr]
        return os.path.join(src.path, display_path(relpath))  # type: ignore[arg-type]

    def file_detail(self, profile: Profile, file_id: int) -> dict | None:
        """Fiche d'un fichier : ce que le scan a vu, sa copie, l'historique de ses incidents et une
        explication de la dernière erreur."""
        from ..core.diagnose import explain, mode_text

        jp = self.journal_path(profile.name)
        if not jp.exists():
            return None
        j = J.Journal(jp, readonly=True)
        try:
            d = j.file_detail(file_id)
            if d is None:
                return None
            events = j.events(file_id)
        finally:
            j.close()
        path = self._source_path(profile, d["relpath"])
        # explication : de la dernière erreur si le fichier n'est pas copié, sinon du dernier test de
        # lecture s'il a échoué (un fichier copié depuis n'a plus rien à expliquer)
        problem = d["status"] in (J.FAILED, J.EXCLUDED, J.DEFERRED, J.VANISHED)
        if problem:
            last = next((e for e in reversed(events) if e["kind"] in ("failed", "check") and e["code"]), None)
        else:
            last = next((e for e in reversed(events) if e["kind"] in ("check", "ok")), None)
            last = last if last and last["kind"] == "check" and last["code"] else None
        diagnosis = None
        if problem or last:
            diagnosis = explain(last["code"] if last else None, (last or {}).get("message") or d["error"] or "",
                                source_kind=profile.source.type, path=path, uid=d["uid"], gid=d["gid"], mode=d["mode"])
            if diagnosis is None and d["status"] == J.VANISHED:
                diagnosis = explain("ENOENT", source_kind=profile.source.type, path=path)
        view = self._file_view({**d, "relpath": d["relpath"]})
        view.update({"source_path": path, "etag": d["etag"], "uid": d["uid"], "gid": d["gid"],
                     "mode": mode_text(d["mode"]) if d["mode"] is not None else None, "updated": d["updated"],
                     "status_label": tr(STATUS_FR.get(d["status"], d["status"])), "source_type": profile.source.type})
        return {"file": view, "events": events, "diagnosis": diagnosis}

    def check_file(self, profile: Profile, file_id: int) -> dict:
        """Test de lecture immédiat du fichier (ou de l'objet S3), noté dans son historique."""
        from ..core.diagnose import CHECK_TIMEOUT, check_file, check_object, explain
        from ..core.probe import _with_timeout
        from ..core.sources import make_source

        j, close = self._journal_for_write(profile.name)
        try:
            row = j.get_file(file_id)
            job = self._jobs.get(profile.name)
            source = job.source if job is not None and self.running(profile.name) else make_source(profile, self.store)
            try:
                if source.kind == "s3":
                    res = _with_timeout(lambda: check_object(source, row), CHECK_TIMEOUT)
                else:
                    res = _with_timeout(lambda: check_file(source.root, row.relpath, size=row.size,
                                                           mtime_ns=row.mtime_ns), CHECK_TIMEOUT)
            except TimeoutError:
                res = {"ok": False, "path": self._source_path(profile, row.relpath), "code": "ETIMEDOUT",
                       "steps": [{"label": "Lecture", "ok": False, "code": "ETIMEDOUT",
                                  "detail": tr('aucune réponse en {CHECK_TIMEOUT:.0f} s (montage NFS bloqué ?)', CHECK_TIMEOUT=CHECK_TIMEOUT)}]}
            failed = next((s for s in res["steps"] if not s["ok"]), None)
            j.add_event(file_id, "check", tr('test de lecture réussi') if res["ok"] else
                        tr('test de lecture : {lower} — {v}', lower=failed['label'].lower(), v=failed['detail']) if failed else tr('échec'),
                        code=res.get("code"))
            res["diagnosis"] = None if res["ok"] else explain(
                res.get("code"), failed["detail"] if failed else "", source_kind=profile.source.type,
                path=self._source_path(profile, row.relpath), uid=res.get("uid", row.uid), gid=res.get("gid", row.gid),
                mode=res.get("mode", row.mode))
            return res
        finally:
            if close:
                j.close()

    def retry_file(self, name: str, file_id: int) -> None:
        if self.running(name):
            raise JobLocked(tr('la tâche tourne : relancer les échecs après son arrêt, ou utiliser « Relancer les échecs »'))
        self._not_converting(name)
        if not self.journal_path(name).exists():
            raise KeyError(file_id)
        j = J.Journal(self.journal_path(name))
        try:
            if j.file_detail(file_id) is None:
                raise KeyError(file_id)
            j.set_status(file_id, J.PENDING)
        finally:
            j.close()
