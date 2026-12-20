"""Orchestration d'une tâche : verrou, scan, copie parallèle, planning, rapport."""

from __future__ import annotations

import csv
import errno
import fcntl
import json
import logging
import os
import queue
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from ..profiles.model import Profile
from ..scheduler import Schedule
from ..secrets import SecretStore
from ..units import parse_rate, parse_size
from . import journal as J
from .keys import display_path
from .ratelimit import MemoryBudget, RateLimiter
from .s3client import make_client
from .scanner import ScanStats, scan
from .transfer import Interrupted, Stats, TransferConfig, Uploader, describe

log = logging.getLogger(__name__)


class JobLocked(RuntimeError):
    pass


class TargetMismatch(RuntimeError):
    pass


def default_state_dir() -> Path:
    env = os.environ.get("NFS2S3_STATE_DIR")
    if env:
        return Path(env)
    if os.geteuid() == 0:
        return Path("/var/lib/nfs2s3")
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "nfs2s3"


class Throughput:
    """Débit glissant sur 30 s et capacité observée hors bridage (pour l'heure de fin)."""

    def __init__(self, window: float = 30.0):
        self.window = window
        self.samples: deque[tuple[float, int]] = deque()
        self.capacity = 0.0

    def sample(self, total_sent: int, throttled: bool) -> float:
        now = time.monotonic()
        self.samples.append((now, total_sent))
        while self.samples and now - self.samples[0][0] > self.window:
            self.samples.popleft()
        rate = self.rate
        if rate > 0 and not throttled:
            self.capacity = rate if self.capacity == 0 else 0.8 * self.capacity + 0.2 * rate
        elif rate > self.capacity:
            self.capacity = rate
        return rate

    @property
    def rate(self) -> float:
        if len(self.samples) < 2:
            return 0.0
        (t0, b0), (t1, b1) = self.samples[0], self.samples[-1]
        return (b1 - b0) / (t1 - t0) if t1 > t0 else 0.0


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
        self.scan_stats: ScanStats | None = None
        self.journal: J.Journal | None = None
        self._lock_fd: int | None = None
        self.stop_monitor = False
        self.fatal: str | None = None
        self.user_paused = False
        self.started_at: float | None = None
        self.history: deque[tuple[float, float, bool]] = deque(maxlen=720)  # (horodatage, octets/s, bridé)
        self.history_interval = 60.0
        self.result: RunResult | None = None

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
                raise JobLocked(f"la tâche « {self.profile.name} » tourne déjà (verrou {self.dir / '.lock'})") from exc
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
        d = self.profile.destination
        return json.dumps({"endpoint": d.endpoint, "bucket": d.bucket, "prefix": d.prefix,
                           "source": os.path.abspath(self.profile.source.path)}, sort_keys=True)

    def _check_target(self, jrnl: J.Journal) -> None:
        stored = jrnl.get_meta("target")
        current = self._target_id()
        if stored is None:
            jrnl.set_meta("target", current)
        elif stored != current:
            raise TargetMismatch(
                "la source ou la destination du profil a changé depuis le dernier lancement de cette tâche ; "
                "utiliser un autre nom de profil, ou repartir de zéro avec --reset")

    def transfer_config(self) -> TransferConfig:
        cp = self.profile.copy_
        return TransferConfig(
            multipart_threshold=parse_size(cp.multipart_threshold), part_size=parse_size(cp.part_size),
            max_part_size=parse_size(cp.max_part_size), max_parts=cp.max_parts,
            max_object_size=parse_size(cp.max_object_size), part_concurrency=cp.part_concurrency,
            verify=cp.verify, overwrite=cp.overwrite, preserve_metadata=cp.preserve_metadata,
            retries=cp.retries, storage_class=self.profile.destination.storage_class,
            check_etag=cp.check_etag, pool_size=cp.workers * cp.part_concurrency)

    # ------------------------------------------------------------------ pilotage
    def current_rate(self) -> float | None:
        return 0.0 if self.user_paused else self.schedule.rate_at()

    def pause(self) -> None:
        """Pause manuelle : les parts en cours se terminent, aucune nouvelle ne démarre."""
        self.user_paused = True
        self.limiter.set_rate(0.0)
        log.info("pause demandée")

    def resume(self) -> None:
        self.user_paused = False
        self.limiter.set_rate(self.schedule.rate_at())
        log.info("reprise demandée")

    def set_schedule(self, model) -> None:
        """Remplace le planning d'une copie en cours ; appliqué tout de suite."""
        self.schedule = Schedule(model, parse_rate(self.profile.copy_.rate))
        if not self.user_paused:
            self.limiter.set_rate(self.schedule.rate_at())
        log.info("planning modifié pendant la copie (%d plage(s))", len(model.windows))

    def remaining_bytes(self) -> int:
        return max(0, self.total_bytes - self.stats.progress_bytes)

    def eta(self) -> datetime | None:
        cap = self.throughput.capacity or self.throughput.rate
        return self.schedule.eta(self.remaining_bytes(), cap)

    # ------------------------------------------------------------------ cycle
    def run(self, *, dry_run: bool = False, reset: bool = False, retry_failed: bool = False,
            retry_passes: int = 1, on_scan=None) -> RunResult:
        t0 = time.time()
        self.started_at = t0
        self._acquire_lock()
        try:
            if reset and self.journal_path.exists():
                for suffix in ("", "-wal", "-shm"):
                    p = Path(str(self.journal_path) + suffix)
                    if p.exists():
                        p.unlink()
            self.journal = jrnl = J.Journal(self.journal_path)
            try:
                self._check_target(jrnl)
                self.result = self._run(jrnl, dry_run=dry_run, retry_failed=retry_failed,
                                        retry_passes=retry_passes, on_scan=on_scan, t0=t0)
                return self.result
            finally:
                jrnl.close()
        finally:
            self.limiter.stop()
            self._release_lock()

    def _run(self, jrnl: J.Journal, *, dry_run: bool, retry_failed: bool, retry_passes: int, on_scan,
             t0: float) -> RunResult:
        src = self.profile.source
        result = RunResult(status="completed")
        if retry_failed:
            jrnl.reset_failed()
        if not dry_run:
            self.client()  # identifiants et proxy validés avant un long scan

        # 1. scan
        self.phase = "scan"
        log.info("scan de %s", src.path)
        try:
            sstats, stale = scan(src.path, jrnl, prefix=self.profile.destination.prefix, exclude=src.exclude,
                                 follow_symlinks=src.follow_symlinks, min_age=src.min_age_seconds,
                                 stop=self.stop, progress=on_scan)
        except InterruptedError:
            result.status = "interrupted"
            return self._finish(jrnl, result, t0)
        self.scan_stats = sstats
        result.scan = asdict(sstats)
        log.info("scan terminé : %d fichiers, %d octets, %d exclus, %d reportés, %d erreurs, %.1fs",
                 sstats.files, sstats.bytes, sstats.excluded, sstats.deferred, len(sstats.errors), sstats.seconds)
        counts = jrnl.counts()
        self.total_files = sum(counts.get(s, (0, 0))[0] for s in (J.PENDING, J.IN_PROGRESS, J.FAILED))
        self.total_bytes = sum(counts.get(s, (0, 0))[1] for s in (J.PENDING, J.IN_PROGRESS, J.FAILED))
        if dry_run:
            self.phase = "done"
            result.counts = {k: list(v) for k, v in jrnl.counts().items()}
            result.seconds = time.time() - t0
            return result

        client = self.client()
        bucket = self.profile.destination.bucket
        for fid in stale:
            up = jrnl.get_upload(fid)
            if up:
                row = jrnl.get_file(fid)
                try:
                    client.abort_multipart_upload(Bucket=bucket, Key=row.key, UploadId=up.upload_id)
                except Exception as exc:  # noqa: BLE001
                    log.debug("abort obsolète %s : %s", up.upload_id, describe(exc))
                jrnl.drop_upload(fid)

        # 2. copie
        self.phase = "copy"
        cp = self.profile.copy_
        budget = MemoryBudget(parse_size(cp.memory_budget))
        uploader = Uploader(client, bucket, jrnl, self.transfer_config(), self.limiter, budget, self.stats, self.stop)
        self.limiter.set_rate(self.current_rate())
        self.stop_monitor = False
        monitor = threading.Thread(target=self._monitor, name="monitor", daemon=True)
        monitor.start()
        root = os.fsencode(os.path.abspath(src.path))
        try:
            passes = [(J.IN_PROGRESS, J.PENDING, J.FAILED)] + [(J.FAILED,)] * retry_passes
            for i, statuses in enumerate(passes):
                if self.stop.is_set():
                    break
                if i > 0:
                    failed = jrnl.counts().get(J.FAILED, (0, 0))[0]
                    if not failed:
                        break
                    log.info("nouvelle passe sur %d fichier(s) en échec", failed)
                    self.stats.files_failed = 0
                self._copy_pass(jrnl, uploader, root, statuses)
        finally:
            self.phase = "finishing"
            uploader.close()
            self.stop_monitor = True
        if self.fatal:
            result.status, result.error = "failed", self.fatal
        elif self.stop.is_set():
            result.status = "interrupted"
        return self._finish(jrnl, result, t0)

    def _copy_pass(self, jrnl: J.Journal, uploader: Uploader, root: bytes, statuses: tuple[str, ...]) -> None:
        workers = self.profile.copy_.workers
        q: queue.Queue = queue.Queue(maxsize=workers * 4)
        errors: list[BaseException] = []

        def worker():
            while True:
                row = q.get()
                if row is None:
                    return
                if self.stop.is_set():
                    continue
                try:
                    path = os.path.join(root, row.relpath)
                    uploader.upload(row, path)
                    self._check_breaker()
                except Interrupted:
                    pass
                except BaseException as exc:  # noqa: BLE001  (bug : on ne perd pas le worker en silence)
                    log.exception("erreur inattendue sur %s", display_path(row.relpath))
                    errors.append(exc)

        threads = [threading.Thread(target=worker, name=f"worker-{i}", daemon=True) for i in range(workers)]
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

    def _monitor(self) -> None:
        last_sched = time.monotonic()
        last_hist, last_bytes = time.monotonic(), self.stats.bytes_sent
        while not self.stop_monitor and not self.stop.is_set():
            now = time.monotonic()
            if now - last_sched >= 15:
                rate = self.current_rate()
                if rate != self.limiter.rate:
                    from ..units import human_rate

                    log.info("planning : débit %s", human_rate(rate))
                    self.limiter.set_rate(rate)
                last_sched = now
            self.throughput.sample(self.stats.bytes_sent, throttled=self.limiter.rate is not None)
            if now - last_hist >= self.history_interval:
                sent = self.stats.bytes_sent
                self.history.append((time.time(), (sent - last_bytes) / (now - last_hist), self.limiter.rate is not None))
                last_hist, last_bytes = now, sent
            time.sleep(1)

    def _check_breaker(self) -> None:
        threshold = max(10, self.profile.copy_.workers * 3)
        if self.stats.net_failures_in_a_row >= threshold and not self.fatal:
            self.fatal = (f"S3 injoignable : {self.stats.net_failures_in_a_row} fichiers de suite en échec réseau ; "
                          "arrêt pour ne pas épuiser les essais (relancer quand le service est rétabli)")
            log.error(self.fatal)
            self.stop.set()

    def _finish(self, jrnl: J.Journal, result: RunResult, t0: float) -> RunResult:
        self.phase = "done"
        counts = jrnl.counts()
        result.counts = {k: list(v) for k, v in counts.items()}
        result.bytes_sent = self.stats.bytes_sent
        result.bytes_resumed = self.stats.bytes_resumed
        result.files_done = self.stats.files_done
        result.files_skipped = self.stats.files_skipped
        result.files_failed = counts.get(J.FAILED, (0, 0))[0]
        result.seconds = time.time() - t0
        if result.status == "completed" and result.files_failed:
            result.status = "failed"
        result.report = str(self.write_report(jrnl, result))
        self.result = result
        return result

    def write_report(self, jrnl: J.Journal, result: RunResult) -> Path:
        rdir = self.dir / "reports"
        rdir.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        summary = rdir / f"{stamp}-summary.json"
        data = asdict(result)
        data["profile"] = self.profile.name
        data["finished_at"] = datetime.now().isoformat(timespec="seconds")
        summary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        with open(rdir / f"{stamp}-files.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["status", "path", "key", "size", "sha256", "error"])
            for row in jrnl.iter_files((J.FAILED, J.EXCLUDED, J.DEFERRED, J.VANISHED, J.IN_PROGRESS)):
                w.writerow([row.status, display_path(row.relpath), row.key or "", row.size, row.sha256 or "",
                            row.error or ""])
        return summary
