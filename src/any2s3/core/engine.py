"""Orchestration d'une tâche : verrou, scan, copie parallèle, planning, rapport."""

from __future__ import annotations

from any2s3.i18n import N_, bind_thread_prefix, default_lang, tr, unbind_thread_prefix

import csv
import errno
import fcntl
import json
import logging
import os
import shutil
import sqlite3
import queue
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .. import LEGACY_NAME, getenv
from ..profiles.model import Profile
from ..scheduler import Schedule
from ..secrets import SecretStore
from ..units import parse_rate, parse_size
from . import journal as J
from .keys import csv_text, display_path
from .ratelimit import MemoryBudget, RateLimiter
from .activity import Recorder
from .health import is_network_fs, s3_check
from .s3client import make_client
from .scanner import ScanStats, SourceUnavailable
from .sources import make_source
from .transfer import Interrupted, Requeued, Stats, TransferConfig, Uploader, describe, is_retriable

log = logging.getLogger(__name__)


class JobLocked(RuntimeError):
    pass


class TargetMismatch(RuntimeError):
    """La source ou la destination a changé depuis le dernier lancement : décision à prendre."""

    def __init__(self, message: str, info: dict | None = None):
        super().__init__(message)
        self.info = info or {}


def target_of(profile: Profile) -> dict:
    d = profile.destination
    src = profile.source
    return {"endpoint": d.endpoint, "bucket": d.bucket, "prefix": d.prefix,
            "source": os.path.abspath(src.path) if src.type == "files" else src.label}


def target_change(profile: Profile, journal_path: Path) -> dict | None:
    """Différence entre la cible du profil et celle enregistrée au journal (None : rien à signaler)."""
    if not Path(journal_path).exists():
        return None
    try:
        j = J.Journal(journal_path, readonly=True)
    except Exception:  # noqa: BLE001
        return None
    try:
        stored = j.get_meta("target")
        if stored is None:
            return None
        old, new = json.loads(stored), target_of(profile)
        if old == new:
            return None
        counts = j.counts()
        copied = [counts.get(s, (0, 0)) for s in (J.DONE, J.SKIPPED)]
        return {"old": old, "new": new, "changed": [k for k in new if old.get(k) != new.get(k)],
                "copied_files": sum(n for n, _ in copied), "copied_bytes": sum(b for _, b in copied),
                "open_uploads": len(j.all_uploads())}
    except Exception:  # noqa: BLE001  (journal ancien ou en cours de création)
        return None
    finally:
        j.close()


def default_state_dir() -> Path:
    """ANY2S3_STATE_DIR (ou NFS2S3_STATE_DIR), sinon /var/lib/any2s3 en root et
    ~/.local/share/any2s3 sinon. Une installation faite sous l'ancien nom (répertoire
    nfs2s3 existant, any2s3 absent) garde son répertoire : rien n'est perdu."""
    env = getenv("STATE_DIR")
    if env:
        return Path(env)
    if os.geteuid() == 0:
        base = Path("/var/lib")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share"))
    new, old = base / "any2s3", base / LEGACY_NAME
    if not new.exists() and old.is_dir():
        return old
    return new


class Throughput:
    """Mesures de débit : instantané (5 s), fichiers/s (10 s), moyenne, pic, et capacité observée
    hors bridage (30 s, pour l'heure de fin)."""

    def __init__(self, window: float = 30.0):
        self.window = window
        self.samples: deque[tuple[float, int, int]] = deque()
        self.capacity = 0.0
        self.peak = 0.0
        self.t0: float | None = None
        self.b0 = self.f0 = 0
        self.last = (0.0, 0, 0)

    def start(self, total_sent: int, files: int) -> None:
        self.t0, self.b0, self.f0 = time.monotonic(), total_sent, files

    def sample(self, total_sent: int, throttled: bool, files: int = 0) -> float:
        now = time.monotonic()
        self.samples.append((now, total_sent, files))
        self.last = (now, total_sent, files)
        while self.samples and now - self.samples[0][0] > self.window:
            self.samples.popleft()
        rate30 = self._rate(self.window)
        if rate30 > 0 and not throttled:
            self.capacity = rate30 if self.capacity == 0 else 0.8 * self.capacity + 0.2 * rate30
        elif rate30 > self.capacity:
            self.capacity = rate30
        current = self.rate
        if current > self.peak:
            self.peak = current
        return current

    def _rate(self, seconds: float, index: int = 1) -> float:
        if len(self.samples) < 2:
            return 0.0
        t1 = self.samples[-1][0]
        first = None
        for s in self.samples:
            if t1 - s[0] <= seconds:
                first = s
                break
        if first is None or first is self.samples[-1]:
            first = self.samples[-2]
        dt = t1 - first[0]
        return (self.samples[-1][index] - first[index]) / dt if dt > 0 else 0.0

    @property
    def rate(self) -> float:
        """Débit actuel (octets/s sur les 5 dernières secondes)."""
        return self._rate(5.0)

    @property
    def files_rate(self) -> float:
        """Fichiers terminés par seconde (10 dernières secondes)."""
        return self._rate(10.0, index=2)

    def averages(self) -> tuple[float, float, float]:
        """(octets/s moyen, fichiers/s moyen, durée) depuis le début de la copie."""
        if self.t0 is None:
            return 0.0, 0.0, 0.0
        t, b, f = self.last
        dt = max(t - self.t0, 0.0)
        if dt < 0.001:
            return 0.0, 0.0, 0.0
        return (b - self.b0) / dt, (f - self.f0) / dt, dt


class History:
    """Courbe du débit d'un lancement : un point par seconde au début, puis des points de plus
    en plus larges (moyennes) pour rester sous max_points, même sur une copie de plusieurs jours."""

    def __init__(self, max_points: int = 600, step: float = 1.0):
        self.max_points, self.step = max_points, step
        self.points: list[dict] = []
        self._bucket: dict | None = None
        self._lock = threading.Lock()

    def add(self, t: float, dt: float, nbytes: int, nfiles: int, throttled: bool, limit: float | None) -> None:
        with self._lock:
            b = self._bucket
            if b is None:
                b = self._bucket = {"t": t - dt, "dt": 0.0, "b": 0, "f": 0, "throttled": False, "limit": limit}
            b["dt"] += dt
            b["b"] += nbytes
            b["f"] += nfiles
            b["throttled"] = b["throttled"] or throttled
            b["limit"] = limit
            if b["dt"] >= self.step:
                self._emit()

    def _emit(self) -> None:
        b = self._bucket
        self._bucket = None
        if not b or b["dt"] <= 0:
            return
        self.points.append({"t": round(b["t"], 1), "dt": round(b["dt"], 2), "bps": b["b"] / b["dt"],
                            "fps": b["f"] / b["dt"], "throttled": b["throttled"], "limit": b["limit"]})
        if len(self.points) > self.max_points:
            merged = []
            for i in range(0, len(self.points) - 1, 2):
                a, c = self.points[i], self.points[i + 1]
                dt = a["dt"] + c["dt"]
                merged.append({"t": a["t"], "dt": dt, "bps": (a["bps"] * a["dt"] + c["bps"] * c["dt"]) / dt,
                               "fps": (a["fps"] * a["dt"] + c["fps"] * c["dt"]) / dt,
                               "throttled": a["throttled"] or c["throttled"], "limit": c["limit"]})
            if len(self.points) % 2:
                merged.append(self.points[-1])
            self.points = merged
            self.step *= 2

    def flush(self) -> None:
        with self._lock:
            self._emit()

    def snapshot(self) -> list[dict]:
        with self._lock:
            pts = list(self.points)
            b = self._bucket
            if b and b["dt"] > 0:
                pts.append({"t": round(b["t"], 1), "dt": round(b["dt"], 2), "bps": b["b"] / b["dt"],
                            "fps": b["f"] / b["dt"], "throttled": b["throttled"], "limit": b["limit"]})
        return pts


def human_duration(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    if s < 86400:
        return f"{s // 3600} h {(s % 3600) // 60:02d}"
    return tr('{d} j {h} h', d=s // 86400, h=(s % 86400) // 3600)


KIND_LABELS = {"source": N_("la source"), "s3": N_("le stockage S3")}

PHASE_LABELS = {
    "init": N_("démarrage"),
    "upgrade": N_("conversion du suivi (une seule fois)"),
    "connect": N_("connexion au S3"),
    "scan": N_("scan de la source"),
    "prepare": N_("préparation (reprise des envois interrompus)"),
    "copy": N_("copie"),
    "finishing": N_("fin des envois en cours"),
    "done": N_("terminé"),
}


@dataclass
class RunResult:
    status: str                          # completed | interrupted | failed
    error: str | None = None
    scan: dict = field(default_factory=dict)
    counts: dict = field(default_factory=dict)
    bytes_sent: int = 0
    bytes_resumed: int = 0
    files_done: int = 0
    files_skipped: int = 0
    files_failed: int = 0
    seconds: float = 0.0
    report: str | None = None
    run_id: str = ""
    started_at: str = ""
    finished_at: str = ""
    scan_seconds: float = 0.0
    copy_seconds: float = 0.0
    avg_bps: float = 0.0
    avg_files_per_sec: float = 0.0
    peak_bps: float = 0.0
    phases: list = field(default_factory=list)
    history: list = field(default_factory=list)
    outages: list = field(default_factory=list)
    quick_resume: bool = False
    io: dict = field(default_factory=dict)      # secondes cumulées des fils de copie, par activité
    workers: int = 0


class Job:
    def __init__(self, profile: Profile, state_dir: str | Path | None = None, *,
                 store: SecretStore | None = None, client=None):
        self.profile = profile
        self.state_dir = Path(state_dir) if state_dir else default_state_dir()
        self.dir = self.state_dir / "jobs" / profile.name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.store = store or SecretStore(self.state_dir)
        self._client = client
        self.stop = threading.Event()
        self.stats = Stats()
        self.throughput = Throughput()
        cp = profile.copy_
        self.limiter = RateLimiter(parse_rate(cp.rate))
        self.schedule = Schedule(profile.schedule, parse_rate(cp.rate))
        self.total_bytes = 0
        self.total_files = 0
        self.phase = "init"
        self.phases: list[tuple[float, str]] = [(time.time(), "init")]
        self.run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.tag = f"{profile.name}:"            # préfixe des fils : le journal d'activité les reconnaît
        self.scan_stats: ScanStats | None = None
        self.scan_live: ScanStats | None = None
        self.journal: J.Journal | None = None
        self._lock_fd: int | None = None
        self.stop_monitor = False
        self.fatal: str | None = None
        self.user_paused = False
        self.started_at: float | None = None
        self.history = History()
        self.recorder = Recorder(self.state_dir, profile.name)
        self._sample_lock = threading.Lock()
        self.result: RunResult | None = None
        self.full_scan = False                    # forcer un scan complet (pas de reprise rapide)
        self.quick_resume = False
        # source (répertoire ou bucket S3) et coupures de la source ou du S3
        cp = profile.copy_
        self.source = make_source(profile, self.store, max_connections=cp.workers * cp.part_concurrency + cp.workers + 8)
        self.source_health = self.source.health
        if self.source.kind == "s3":
            self.source.in_outage, self.source.stop = self.in_outage, self.stop
        self.outage: dict | None = None
        self.outages: list[dict] = []
        self._outage_lock = threading.Lock()
        self._healthy = threading.Event()
        self._healthy.set()
        self._scan_abort = threading.Event()
        self._health_client = None
        self.stopped_by_outage = False

    # ------------------------------------------------------------------ outils
    @property
    def journal_path(self) -> Path:
        return self.dir / "journal.db"

    def client(self):
        if self._client is None:
            cp = self.profile.copy_
            self._client = make_client(self.profile, self.store,
                                       max_connections=cp.workers * cp.part_concurrency + cp.workers + 8)
        return self._client

    def _acquire_lock(self) -> None:
        fd = os.open(self.dir / ".lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            if exc.errno in (errno.EAGAIN, errno.EACCES):
                raise JobLocked(tr('la tâche « {self_profile_name} » tourne déjà (verrou {v})', self_profile_name=self.profile.name, v=self.dir / '.lock')) from exc
            raise
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        self._lock_fd = fd

    def _release_lock(self) -> None:
        if self._lock_fd is not None:
            fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            os.close(self._lock_fd)
            self._lock_fd = None

    def _target_id(self) -> str:
        return json.dumps(target_of(self.profile), sort_keys=True)

    def _check_target(self, jrnl: J.Journal, keep: bool = False) -> None:
        stored = jrnl.get_meta("target")
        current = self._target_id()
        if stored is None:
            jrnl.set_meta("target", current)
            return
        if json.loads(stored) == json.loads(current):
            return
        counts = jrnl.counts()
        copied = sum(counts.get(s, (0, 0))[0] for s in (J.DONE, J.SKIPPED))
        uploads = jrnl.all_uploads()
        if keep or (copied == 0 and not uploads):
            # Rien n'a encore été copié (adresse corrigée après un premier essai, par exemple),
            # ou l'utilisateur confirme que c'est le même stockage : le suivi continue.
            for fid, _upload_id, _key in uploads:
                jrnl.drop_upload(fid)
                jrnl.set_status(fid, J.PENDING)
            jrnl.set_meta("target", current)
            log.info(tr('source/destination modifiée (%s) : suivi conservé%s'),
                     ", ".join(k for k, v in json.loads(current).items() if json.loads(stored).get(k) != v),
                     "" if keep else tr(' (aucun fichier encore copié)'))
            return
        raise TargetMismatch(
            tr("la source ou la destination du profil a changé depuis le dernier lancement, alors que {copied} fichier(s) ont déjà été copiés vers l'ancienne destination : choisir entre repartir de zéro (any2s3 run --reset) et garder le suivi si c'est le même stockage sous une autre adresse (any2s3 run --keep-journal)", copied=copied), target_change(self.profile, self.journal_path))

    def transfer_config(self) -> TransferConfig:
        cp = self.profile.copy_
        return TransferConfig(
            multipart_threshold=parse_size(cp.multipart_threshold), part_size=parse_size(cp.part_size),
            max_part_size=parse_size(cp.max_part_size), max_parts=cp.max_parts,
            max_object_size=parse_size(cp.max_object_size), part_concurrency=cp.part_concurrency,
            verify=cp.verify, overwrite=cp.overwrite, preserve_metadata=cp.preserve_metadata,
            retries=cp.retries, storage_class=self.profile.destination.storage_class,
            check_etag=cp.check_etag, pool_size=cp.workers * cp.part_concurrency)

    def set_phase(self, phase: str) -> None:
        if phase != self.phase:
            self.phase = phase
            self.phases.append((time.time(), phase))
            if phase not in ("init", "done"):
                log.info(tr('étape : %s'), tr(PHASE_LABELS.get(phase, phase)))

    def phase_timeline(self) -> list[dict]:
        out = []
        for i, (t, ph) in enumerate(self.phases):
            end = self.phases[i + 1][0] if i + 1 < len(self.phases) else None
            out.append({"phase": ph, "label": tr(PHASE_LABELS.get(ph, ph)), "start": t, "end": end})
        return out

    # ------------------------------------------------------------------ pilotage
    def current_rate(self) -> float | None:
        return 0.0 if self.user_paused else self.schedule.rate_at()

    def pause(self) -> None:
        """Pause manuelle : les parts en cours se terminent, aucune nouvelle ne démarre."""
        self.user_paused = True
        self.limiter.set_rate(0.0)
        log.info(tr('pause demandée'))

    def resume(self) -> None:
        self.user_paused = False
        self.limiter.set_rate(self.schedule.rate_at())
        log.info(tr('reprise demandée'))

    def apply_live(self, profile: Profile) -> None:
        """Débit hors plages et planning modifiés pendant la copie (le reste du profil est identique)."""
        from ..units import human_rate

        self.profile = profile
        self.set_schedule(profile.schedule)
        log.info(tr('débit hors plages modifié pendant la copie : %s'), human_rate(parse_rate(profile.copy_.rate)))

    def set_schedule(self, model) -> None:
        """Remplace le planning d'une copie en cours ; appliqué tout de suite."""
        self.schedule = Schedule(model, parse_rate(self.profile.copy_.rate))
        if not self.user_paused:
            self.limiter.set_rate(self.schedule.rate_at())
        log.info(tr('planning modifié pendant la copie (%d plage(s))'), len(model.windows))

    # ------------------------------------------------------------------ coupures
    def _health(self, kind: str) -> tuple[bool, str]:
        if kind == "source":
            return self.source_health.check(max_age=0)
        if self._health_client is None:
            if self._client is not None:
                self._health_client = self._client
            else:
                self._health_client = make_client(self.profile, self.store, max_connections=2, connect_timeout=5,
                                                  read_timeout=15, max_attempts=1)
        d = self.profile.destination
        return s3_check(self._health_client, d.bucket, d.prefix)

    def outage_check(self, kind: str, exc: BaseException) -> bool:
        """Erreur sur un fichier : coupure générale (True : fichier remis en file, rien en échec) ou
        problème propre à ce fichier (False)."""
        if self.outage is not None or self.stopped_by_outage:
            return True
        if self.stop.is_set():
            return False
        if kind == "source":
            if not self.source.is_suspect(exc):
                return False
            ok, reason = self.source_health.check(max_age=0)
        else:
            if not is_retriable(exc):
                return False
            ok, reason = self._health("s3")
        if ok:
            return False
        self.report_outage(kind, reason)
        return True

    def in_outage(self) -> bool:
        return self.outage is not None

    def report_outage(self, kind: str, reason: str) -> None:
        res = self.profile.resilience
        with self._outage_lock:
            if self.outage is not None or self.stop.is_set():
                return
            self._scan_abort.set()
            label = tr(KIND_LABELS[kind])
            mode = res.source_unavailable if kind == "source" else res.s3_unavailable
            now = time.time()
            if mode == "stop":
                self.fatal = (tr("{upper}{v} ne répond plus ({reason}) : tâche arrêtée (réglage « arrêter »), aucun fichier compté en échec ; la relancer à son retour, elle reprendra là où elle s'est arrêtée", upper=label[0].upper(), v=label[1:], reason=reason))
                self.outages.append({"kind": kind, "since": now, "end": now, "reason": reason, "checks": 0,
                                     "stopped": True})
                log.error(self.fatal)
                self.stopped_by_outage = True
                self.stop.set()
                return
            self.outage = {"kind": kind, "since": now, "reason": reason, "checks": 0,
                           "next_check": now + res.check_seconds, "max_wait": res.max_wait_seconds}
            self._healthy.clear()
        limit = tr(', abandon après {human_duration}', human_duration=human_duration(res.max_wait_seconds)) if res.max_wait_seconds else ""
        log.warning(tr('%s ne répond plus : %s — copie suspendue, reprise automatique à son retour (vérification toutes les %s%s)'), label[0].upper() + label[1:], reason,
                    human_duration(res.check_seconds), limit)
        threading.Thread(target=self._watch_outage, name=f"{self.tag}outage", daemon=True).start()

    def _watch_outage(self) -> None:
        o = self.outage
        if o is None:
            return
        res = self.profile.resilience
        label = tr(KIND_LABELS[o["kind"]])
        try:
            while not self.stop.is_set():
                if self.stop.wait(res.check_seconds):
                    break
                ok, reason = self._health(o["kind"])
                o["checks"] += 1
                now = time.time()
                if ok:
                    log.info(tr('%s%s est de retour après %s de coupure : reprise de la copie'), label[0].upper(),
                             label[1:], human_duration(now - o["since"]))
                    with self._outage_lock:
                        self.outages.append({**o, "end": now})
                        self.outage = None
                    return
                o["reason"], o["next_check"] = reason, now + res.check_seconds
                if res.max_wait_seconds and now - o["since"] > res.max_wait_seconds:
                    self.fatal = (tr("{upper}{v} est toujours indisponible après {human_duration} ({reason}) : tâche arrêtée, aucun fichier compté en échec ; la relancer à son retour, elle reprendra là où elle s'est arrêtée", upper=label[0].upper(), v=label[1:], human_duration=human_duration(now - o['since']), reason=reason))
                    log.error(self.fatal)
                    with self._outage_lock:
                        self.outages.append({**o, "end": now, "stopped": True})
                        self.outage = None
                    self.stopped_by_outage = True
                    self.stop.set()
                    return
        finally:
            self._healthy.set()

    def _source_ready(self) -> bool:
        """Source disponible avant le scan (au démarrage du serveur, le partage n'est pas toujours monté)."""
        ok, reason = self.source_health.check(max_age=0)
        if not ok:
            self.report_outage("source", reason)
            if not self.wait_healthy():
                return False
        self.source.check_allowed()
        return True

    def wait_healthy(self) -> bool:
        """Attend la fin d'une coupure. False si la tâche doit s'arrêter."""
        while not self._healthy.wait(0.5):
            if self.stop.is_set():
                return False
        return not self.stop.is_set()

    def _watch_source(self) -> None:
        """Pendant le scan et la copie : la source répond-elle toujours ? (montage « hard » figé :
        les lectures attendent sans erreur ; seule cette vérification le voit)."""
        every = self.profile.resilience.check_seconds
        last = time.monotonic()
        while not self.stop_monitor and not self.stop.is_set():
            time.sleep(0.2)
            if time.monotonic() - last < every:
                continue
            last = time.monotonic()
            if self.outage is None and self.phase in ("scan", "copy") and not self.user_paused:
                ok, reason = self.source_health.check(max_age=0)
                if not ok and not self.stop_monitor:
                    self.report_outage("source", reason)

    def outage_view(self) -> dict | None:
        o = self.outage
        if o is None:
            return None
        now = time.time()
        return {"kind": o["kind"], "label": tr(KIND_LABELS[o["kind"]]), "since": o["since"], "seconds": now - o["since"],
                "reason": o["reason"], "checks": o["checks"], "next_check": o["next_check"],
                "give_up_at": o["since"] + o["max_wait"] if o["max_wait"] else None}

    def remaining_bytes(self) -> int:
        return max(0, self.total_bytes - self.stats.progress_bytes)

    def eta(self) -> datetime | None:
        cap = self.throughput.capacity or self.throughput.rate
        return self.schedule.eta(self.remaining_bytes(), cap)

    # ------------------------------------------------------------------ cycle
    def run(self, *, dry_run: bool = False, reset: bool = False, retry_failed: bool = False,
            retry_passes: int | None = None, on_scan=None, keep_target: bool = False) -> RunResult:
        t0 = time.time()
        self.started_at = t0
        if retry_passes is None:
            retry_passes = self.profile.resilience.retry_passes
        self._acquire_lock()
        # langue des journaux et messages de cette tâche : celle du profil, pour tous ses fils
        bind_thread_prefix(self.tag, self.profile.logs.lang or default_lang())
        monitor = threading.Thread(target=self._monitor, name=f"{self.tag}monitor", daemon=True)
        watcher = threading.Thread(target=self._watch_source, name=f"{self.tag}source-watch", daemon=True)
        try:
            if reset and self.journal_path.exists():
                for suffix in ("", "-wal", "-shm"):
                    p = Path(str(self.journal_path) + suffix)
                    if p.exists():
                        p.unlink()
                log.info(tr('suivi de la tâche réinitialisé : départ de zéro'))
            self.journal = jrnl = J.Journal(self.journal_path)
            jrnl.run_id = self.run_id
            self.stop_monitor = False
            monitor.start()
            watcher.start()
            try:
                self._upgrade_journal(jrnl)
                self._check_target(jrnl, keep=keep_target)
                self.result = self._run(jrnl, dry_run=dry_run, retry_failed=retry_failed,
                                        retry_passes=retry_passes, on_scan=on_scan, t0=t0)
                return self.result
            finally:
                self.stop_monitor = True
                jrnl.close()
        finally:
            self.limiter.stop()
            self._release_lock()
            if monitor.is_alive():
                monitor.join(3)
            self.recorder.close()
            unbind_thread_prefix(self.tag)

    def _upgrade_journal(self, jrnl: J.Journal) -> None:
        """Gros suivi d'une version antérieure : totaux et index de tri ajoutés avant la copie."""
        if not jrnl.needs_upgrade:
            return
        if shutil.disk_usage(self.dir).free < jrnl.upgrade_bytes() + (1 << 30):
            log.warning(tr("suivi de %s non converti : pas assez de place sur le disque"), self.profile.name)
            return
        self.set_phase("upgrade")
        jrnl.upgrade(self.stop.is_set)

    def _run(self, jrnl: J.Journal, *, dry_run: bool, retry_failed: bool, retry_passes: int, on_scan,
             t0: float) -> RunResult:
        src = self.profile.source
        result = RunResult(status="completed")
        log.info(tr('lancement %s : %s → %s/%s%s'), self.run_id, src.label, self.profile.destination.bucket,
                 self.profile.destination.prefix, " (simulation)" if dry_run else "")
        if retry_failed:
            n = jrnl.reset_failed()
            log.info(tr('%d fichier(s) en échec remis dans la file'), n)
        stored_fs = jrnl.get_meta("source_fs")
        if stored_fs:
            self.source_health.expected = tuple(json.loads(stored_fs))
        res = self.profile.resilience
        previous = jrnl.get_meta("run_state")
        if not dry_run:
            jrnl.set_meta("run_state", "running")
            self.set_phase("connect")
            self.client()  # identifiants et proxy validés avant un long scan
            self.source.prepare()

        # reprise rapide : liste du dernier scan complet, sans re-parcourir la source
        counts = jrnl.counts()
        left = sum(counts.get(x, (0, 0))[0] for x in (J.PENDING, J.IN_PROGRESS, J.FAILED))
        self.quick_resume = bool(
            not dry_run and not retry_failed and not self.full_scan and res.quick_resume and left
            and previous in ("running", "interrupted")
            and jrnl.get_meta("scan_complete") is not None and jrnl.get_meta("scan_complete") == jrnl.get_meta("scan_id"))

        # 1. scan (refait au retour de la source si elle tombe pendant le parcours)
        stale: list[int] = []
        if self.quick_resume:
            log.info(tr('reprise rapide : liste du scan complet du %s, %d fichier(s) restant(s) ; les fichiers apparus depuis seront pris en compte au prochain lancement complet'),
                     (jrnl.get_meta("scan_finished_at") or "?").replace("T", " "), left)
            result.quick_resume = True
            if not self._source_ready():
                result.status = "interrupted"
                return self._finish(jrnl, result, t0)
        while not self.quick_resume:
            if not self._source_ready():
                result.status = "interrupted"
                result.error = self.fatal
                return self._finish(jrnl, result, t0, write=not dry_run)
            self.set_phase("scan")
            self._scan_abort.clear()

            def scan_progress(st: ScanStats) -> None:
                self.scan_live = st
                if on_scan:
                    on_scan(st)

            try:
                sstats, stale = self.source.scan(jrnl, prefix=self.profile.destination.prefix, exclude=src.exclude,
                                                 min_age=src.min_age_seconds, stop=self.stop, progress=scan_progress,
                                                 thread_prefix=self.tag,
                                                 on_error=lambda exc: self.outage_check("source", exc),
                                                 abort=self._scan_abort)
            except InterruptedError:
                result.status = "interrupted"
                return self._finish(jrnl, result, t0, write=not dry_run)
            except (SourceUnavailable, FileNotFoundError) as exc:
                if self.outage is None and not self.stop.is_set():
                    self.report_outage("source", str(exc))
                if not self.wait_healthy():
                    result.status = "interrupted"
                    return self._finish(jrnl, result, t0, write=not dry_run)
                log.info(tr('nouveau scan de la source après son retour'))
                continue
            break
        if not self.quick_resume:
            self.scan_stats = self.scan_live = sstats
            result.scan = asdict(sstats)
            result.scan_seconds = sstats.seconds
            jrnl.set_meta("scan_complete", jrnl.get_meta("scan_id") or "")
            jrnl.set_meta("scan_finished_at", datetime.now().isoformat(timespec="seconds"))
            fs = self.source_health.current_fs()
            if fs and is_network_fs(fs[0]):
                jrnl.set_meta("source_fs", json.dumps(list(fs)))
                self.source_health.expected = fs
            log.info(tr('scan terminé : %d fichiers, %d octets, %d exclus, %d reportés, %d erreurs, %.1fs'),
                     sstats.files, sstats.bytes, sstats.excluded, sstats.deferred, len(sstats.errors), sstats.seconds)
            for err in sstats.errors[:50]:
                log.warning("scan : %s", err)
        counts = jrnl.counts()
        self.total_files = sum(counts.get(s, (0, 0))[0] for s in (J.PENDING, J.IN_PROGRESS, J.FAILED))
        self.total_bytes = sum(counts.get(s, (0, 0))[1] for s in (J.PENDING, J.IN_PROGRESS, J.FAILED))
        already = sum(counts.get(s, (0, 0))[0] for s in (J.DONE, J.SKIPPED))
        log.info(tr('à copier : %d fichier(s), %d octets%s'), self.total_files, self.total_bytes,
                 tr(' ({already} déjà copiés lors des lancements précédents)', already=already) if already else "")
        if dry_run:
            result.counts = {k: list(v) for k, v in jrnl.counts().items()}
            return self._finish(jrnl, result, t0, write=False)

        client = self.client()
        bucket = self.profile.destination.bucket
        if stale:
            self.set_phase("prepare")
        for fid in stale:
            up = jrnl.get_upload(fid)
            if up:
                row = jrnl.get_file(fid)
                try:
                    client.abort_multipart_upload(Bucket=bucket, Key=row.key, UploadId=up.upload_id)
                except Exception as exc:  # noqa: BLE001
                    log.debug(tr('abort obsolète %s : %s'), up.upload_id, describe(exc))
                jrnl.drop_upload(fid)

        # 2. copie
        self.set_phase("copy")
        cp = self.profile.copy_
        budget = MemoryBudget(parse_size(cp.memory_budget))
        uploader = Uploader(client, bucket, jrnl, self.transfer_config(), self.limiter, budget, self.stats, self.stop,
                            tag=self.tag, outage_check=self.outage_check, in_outage=self.in_outage,
                            source=self.source)
        self.limiter.set_rate(self.current_rate())
        self.throughput.start(self.stats.bytes_sent, self.stats.files_finished)
        copy_t0 = time.time()
        try:
            errors = self._copy_pass(jrnl, uploader, (J.IN_PROGRESS, J.PENDING, J.FAILED))
            extra = 0
            # fichiers remis en file pendant une coupure : une passe de plus après le retour
            while not errors and not self.stop.is_set() and extra < 1000:
                c = jrnl.counts()
                requeued = c.get(J.PENDING, (0, 0))[0] + c.get(J.IN_PROGRESS, (0, 0))[0]
                if not requeued or not self.wait_healthy():
                    break
                log.info(tr('%d fichier(s) remis en file pendant une coupure : nouvelle passe'), requeued)
                errors = self._copy_pass(jrnl, uploader, (J.IN_PROGRESS, J.PENDING))
                extra += 1
            for _ in range(retry_passes):
                if self.stop.is_set():
                    break
                failed = jrnl.counts().get(J.FAILED, (0, 0))[0]
                if not failed:
                    break
                log.info(tr('nouvelle passe sur %d fichier(s) en échec'), failed)
                self.stats.files_failed = 0
                self._copy_pass(jrnl, uploader, (J.FAILED,))
        finally:
            self.set_phase("finishing")
            uploader.close()
            self._sample()
        result.copy_seconds = time.time() - copy_t0
        if self.fatal and not self.stopped_by_outage:
            result.status, result.error = "failed", self.fatal
        elif self.stop.is_set():
            result.status, result.error = "interrupted", self.fatal
        else:
            c = jrnl.counts()
            left = c.get(J.PENDING, (0, 0))[0] + c.get(J.IN_PROGRESS, (0, 0))[0]
            if left:   # jamais « terminé » tant qu'il reste des fichiers à copier
                result.status = "failed"
                result.error = tr("{left} fichier(s) n'ont pas pu être traités (erreur inattendue, voir le journal) : relancer la tâche", left=left)
                log.error(result.error)
        return self._finish(jrnl, result, t0)

    def _copy_pass(self, jrnl: J.Journal, uploader: Uploader, statuses: tuple[str, ...]) -> list[BaseException]:
        """Une passe sur les fichiers de ces statuts ; renvoie les erreurs inattendues (hors échecs de fichiers)."""
        workers = self.profile.copy_.workers
        q: queue.Queue = queue.Queue(maxsize=workers * 4)
        errors: list[BaseException] = []

        def worker():
            while True:
                row = q.get()
                if row is None:
                    return
                if self.stop.is_set() or not self.wait_healthy():
                    continue
                try:
                    uploader.upload(row)
                    self._check_breaker()
                except (Interrupted, Requeued):
                    pass
                except BaseException as exc:  # noqa: BLE001  (bug : on ne perd pas le worker en silence)
                    log.exception(tr('erreur inattendue sur %s'), display_path(row.relpath))
                    errors.append(exc)
                    if isinstance(exc, sqlite3.Error) and not self.fatal:
                        # sans suivi, chaque fichier serait envoyé sans être noté : on s'arrête là
                        self.fatal = tr("suivi de la tâche impossible à écrire ({exc}) : vérifier la place et l'état du disque du serveur ({dir}), puis relancer", exc=exc, dir=self.dir)
                        log.error(self.fatal)
                        self.stop.set()

        threads = [threading.Thread(target=worker, name=f"{self.tag}worker-{i}", daemon=True) for i in range(workers)]
        for t in threads:
            t.start()
        try:
            for row in jrnl.files_to_copy(statuses):
                while not self.stop.is_set():
                    try:
                        q.put(row, timeout=0.5)
                        break
                    except queue.Full:
                        continue
                if self.stop.is_set():
                    break
        finally:
            for _ in threads:
                q.put(None)
            for t in threads:
                t.join()
        return errors

    def _sample(self) -> None:
        """Mesure du débit et point de courbe (appelé chaque seconde par le moniteur)."""
        with self._sample_lock:   # moniteur et fil principal : chaque octet compté une seule fois
            now = time.monotonic()
            sent, files = self.stats.bytes_sent, self.stats.files_finished
            done, skipped = self.stats.files_done, self.stats.files_skipped
            throttled = self.limiter.rate is not None and self.phase == "copy"
            self.throughput.sample(sent, throttled=throttled, files=files)
            last = getattr(self, "_last_sample", None)
            if last is not None:
                dt = now - last[0]
                if dt > 0:
                    # la passe des échecs remet leur compteur à zéro : jamais de nombre négatif dans la courbe
                    self.history.add(time.time(), dt, sent - last[1], max(0, files - last[2]), throttled,
                                     self.limiter.rate if self.phase == "copy" else None)
                    self.recorder.sample(time.time(), dt, sent - last[1], done - last[3], skipped - last[4],
                                         self.phase == "copy" and self.outage is None and self.limiter.rate != 0,
                                         self.throughput.rate)
            self._last_sample = (now, sent, files, done, skipped)

    def _monitor(self) -> None:
        last_sched = time.monotonic()
        while not self.stop_monitor:
            now = time.monotonic()
            if self.phase == "copy" and now - last_sched >= 15:
                rate = self.current_rate()
                if rate != self.limiter.rate:
                    from ..units import human_rate

                    log.info(tr('planning : débit %s'), human_rate(rate))
                    self.limiter.set_rate(rate)
                last_sched = now
            self._sample()
            for _ in range(10):
                if self.stop_monitor:
                    break
                time.sleep(0.1)

    def _check_breaker(self) -> None:
        threshold = max(10, self.profile.copy_.workers * 3)
        if self.stats.net_failures_in_a_row >= threshold and not self.fatal:
            self.fatal = (tr('S3 injoignable : {self_stats_net_failures_in_a_row} fichiers de suite en échec réseau ; arrêt pour ne pas épuiser les essais (relancer quand le service est rétabli)', self_stats_net_failures_in_a_row=self.stats.net_failures_in_a_row))
            log.error(self.fatal)
            self.stop.set()

    def _finish(self, jrnl: J.Journal, result: RunResult, t0: float, write: bool = True) -> RunResult:
        self._sample()
        self.history.flush()
        self.set_phase("done")
        counts = jrnl.counts()
        result.counts = {k: list(v) for k, v in counts.items()}
        result.bytes_sent = self.stats.bytes_sent
        result.bytes_resumed = self.stats.bytes_resumed
        result.files_done = self.stats.files_done
        result.files_skipped = self.stats.files_skipped
        result.files_failed = counts.get(J.FAILED, (0, 0))[0]
        result.seconds = time.time() - t0
        result.run_id = self.run_id
        result.started_at = datetime.fromtimestamp(t0).isoformat(timespec="seconds")
        result.finished_at = datetime.now().isoformat(timespec="seconds")
        if result.copy_seconds > 0:
            result.avg_bps = result.bytes_sent / result.copy_seconds
            result.avg_files_per_sec = (result.files_done + result.files_skipped) / result.copy_seconds
        result.peak_bps = max(self.throughput.peak, result.avg_bps)
        result.phases = self.phase_timeline()
        result.history = self.history.snapshot()
        result.io = self.stats.io_view()
        result.workers = self.profile.copy_.workers
        with self._outage_lock:
            if self.outage is not None:
                self.outages.append({**self.outage, "end": time.time(), "stopped": True})
                self.outage = None
            result.outages = list(self.outages)
        if result.status == "completed" and result.files_failed:
            result.status = "failed"
        if self.fatal and not result.error:
            result.error = self.fatal
        if write:
            jrnl.set_meta("run_state", result.status)
        from ..units import human_rate, human_size

        if result.outages:
            log.info(tr('coupures pendant ce lancement : %s'), " ; ".join(
                f"{tr(KIND_LABELS[o['kind']])} {human_duration(o['end'] - o['since'])}" for o in result.outages))
        log.info(tr('fin : %s en %.1f s · %d copiés, %d identiques, %d en échec · %s envoyés (moyenne %s)'),
                 {"completed": tr('terminé'), "failed": tr('terminé avec des échecs'),
                  "interrupted": "interrompu"}.get(result.status, result.status), result.seconds,
                 result.files_done, result.files_skipped, result.files_failed, human_size(result.bytes_sent),
                 human_rate(result.avg_bps) if result.avg_bps else "—")
        if write:
            result.report = str(self.write_report(jrnl, result))
        self.recorder.finish(asdict(result) if write else None)
        self.result = result
        return result

    def write_report(self, jrnl: J.Journal, result: RunResult) -> Path:
        rdir = self.dir / "reports"
        rdir.mkdir(exist_ok=True)
        stamp = self.run_id
        summary = rdir / f"{stamp}-summary.json"
        data = asdict(result)
        data["profile"] = self.profile.name
        summary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        with open(rdir / f"{stamp}-files.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["status", "path", "key", "size", "sha256", "error"])
            for row in jrnl.iter_files((J.FAILED, J.EXCLUDED, J.DEFERRED, J.VANISHED, J.IN_PROGRESS)):
                w.writerow([row.status, csv_text(display_path(row.relpath)), csv_text(row.key or ""), row.size, row.sha256 or "",
                            csv_text(row.error or "")])
        self._prune(rdir)
        return summary

    def _prune(self, rdir: Path) -> None:
        """Garde les rapports et journaux d'activité des derniers lancements seulement (logs.keep_runs)."""
        keep = self.profile.logs.keep_runs
        runs = sorted({p.name.split("-summary.json")[0] for p in rdir.glob("*-summary.json")})
        for old in runs[:-keep] if len(runs) > keep else []:
            for f in list(rdir.glob(f"{old}-*")) + list((self.dir / "logs").glob(f"{old}.log*")) \
                    + [self.dir / "logs" / f"{old}.purge"]:
                try:
                    f.unlink()
                except OSError:
                    pass
