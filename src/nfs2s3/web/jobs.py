"""Exécution des tâches dans le serveur : une tâche par profil, en arrière-plan."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from ..core import journal as J
from ..core.engine import Job, JobLocked
from ..core.keys import display_path
from ..profiles.model import Profile
from ..secrets import SecretStore

log = logging.getLogger(__name__)


class JobManager:
    def __init__(self, state_dir: Path, store: SecretStore, client_factory=None):
        self.state_dir = Path(state_dir)
        self.store = store
        self.client_factory = client_factory  # pour les tests : profil -> client S3
        self._jobs: dict[str, Job] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._errors: dict[str, str] = {}
        self._lock = threading.Lock()
        self._shutting_down = False

    def _marker(self, name: str) -> Path:
        return self.state_dir / "jobs" / name / ".running"

    def resume_interrupted(self, profiles) -> list[str]:
        """Relance les tâches que l'arrêt du service (ou un reboot) a interrompues."""
        resumed = []
        for marker in sorted((self.state_dir / "jobs").glob("*/.running")):
            name = marker.parent.name
            try:
                self.start(profiles.get(name))
                resumed.append(name)
                log.info("tâche %s relancée après redémarrage du service", name)
            except Exception as exc:  # noqa: BLE001
                log.error("reprise de %s impossible : %s", name, exc)
                marker.unlink(missing_ok=True)
        return resumed

    # ------------------------------------------------------------ cycle de vie
    def running(self, name: str) -> bool:
        t = self._threads.get(name)
        return bool(t and t.is_alive())

    def start(self, profile: Profile, *, retry_failed: bool = False, dry_run: bool = False) -> Job:
        with self._lock:
            if self.running(profile.name):
                raise JobLocked(f"la tâche « {profile.name} » tourne déjà")
            client = self.client_factory(profile) if self.client_factory else None
            job = Job(profile, self.state_dir, store=self.store, client=client)
            self._jobs[profile.name] = job
            self._errors.pop(profile.name, None)
            marker = self._marker(profile.name)
            if not dry_run:
                marker.parent.mkdir(parents=True, exist_ok=True)
                marker.write_text(str(time.time()))

            def run():
                handler = self._file_handler(job)
                try:
                    job.run(retry_failed=retry_failed, dry_run=dry_run)
                except Exception as exc:  # noqa: BLE001
                    log.exception("tâche %s", profile.name)
                    self._errors[profile.name] = str(exc)
                finally:
                    # arrêt du service : le marqueur reste, la tâche repartira au prochain démarrage
                    if not self._shutting_down:
                        marker.unlink(missing_ok=True)
                    logging.getLogger().removeHandler(handler)
                    handler.close()

            t = threading.Thread(target=run, name=f"job-{profile.name}", daemon=True)
            self._threads[profile.name] = t
            t.start()
            return job

    def _file_handler(self, job: Job) -> logging.Handler:
        logs = job.dir / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        h = RotatingFileHandler(logs / "server.log", maxBytes=20 * 1024 * 1024, backupCount=5, encoding="utf-8")
        h.setLevel(logging.INFO)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(threadName)s : %(message)s"))
        logging.getLogger().addHandler(h)
        return h

    def get(self, name: str) -> Job | None:
        return self._jobs.get(name)

    def pause(self, name: str) -> None:
        self._require_running(name).pause()

    def resume(self, name: str) -> None:
        self._require_running(name).resume()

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
            raise KeyError(f"la tâche « {name} » ne tourne pas")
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
            eta = job.eta() if running else None
            st.update({
                "phase": job.phase,
                "paused": job.user_paused,
                "total_bytes": job.total_bytes,
                "total_files": job.total_files,
                "progress_bytes": s.progress_bytes,
                "files_done": s.files_done,
                "files_skipped": s.files_skipped,
                "files_failed": s.files_failed,
                "bytes_sent": s.bytes_sent,
                "bytes_resumed": s.bytes_resumed,
                "throughput": job.throughput.rate if running else 0,
                "rate_limit": job.limiter.rate if running else None,
                "eta": eta.isoformat() if eta else None,
                "started_at": job.started_at,
                "scan": job.scan_stats.__dict__ if job.scan_stats else None,
            })
            if detail:
                st["active"] = [{"path": p} for p in list(s.active.values())[:20]]
                st["history"] = [{"t": t, "bps": b, "throttled": th} for t, b, th in list(job.history)]
            if job.result is not None and not running:
                st["result"] = {"status": job.result.status, "error": job.result.error,
                                "seconds": job.result.seconds, "report": job.result.report}
        if not running:
            summary = self.last_summary(name)
            if summary:
                st.setdefault("result", {"status": summary.get("status"), "error": summary.get("error"),
                                         "seconds": summary.get("seconds"), "report": None})
                st["last_run"] = summary.get("finished_at")
        st["status"] = self._status_word(st)
        return st

    @staticmethod
    def _status_word(st: dict) -> str:
        if st.get("running"):
            if st.get("paused"):
                return "paused"
            if st.get("phase") in ("init", "scan"):
                return "scanning"
            if st.get("rate_limit") == 0:
                return "scheduled_pause"
            if st.get("rate_limit"):
                return "throttled"
            return "running"
        if st.get("error"):
            return "error"
        res = (st.get("result") or {}).get("status")
        failed = (st.get("counts") or {}).get(J.FAILED, {}).get("files", 0)
        if res == "interrupted":
            return "interrupted"
        if failed or res == "failed":
            return "failed"
        if res == "completed":
            return "completed"
        return "never_run"

    def files(self, name: str, status: str, limit: int = 100, offset: int = 0) -> list[dict]:
        jp = self.journal_path(name)
        if not jp.exists():
            return []
        try:
            j = J.Journal(jp, readonly=True)
        except sqlite3.Error:
            return []
        try:
            out = []
            for i, r in enumerate(j.iter_files((status,))):
                if i < offset:
                    continue
                if len(out) >= limit:
                    break
                out.append({"id": r.id, "path": display_path(r.relpath), "key": r.key, "size": r.size,
                            "error": r.error, "attempts": r.attempts, "sha256": r.sha256})
            return out
        except sqlite3.Error:
            return []
        finally:
            j.close()

    def retry_file(self, name: str, file_id: int) -> None:
        if self.running(name):
            raise JobLocked("la tâche tourne : relancer les échecs après son arrêt, ou utiliser « Relancer les échecs »")
        j = J.Journal(self.journal_path(name))
        try:
            j.set_status(file_id, J.PENDING)
        finally:
            j.close()
