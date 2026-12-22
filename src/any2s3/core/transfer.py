"""Envoi d'un fichier vers S3 : PutObject ou multipart reprenable, avec contrôles d'intégrité.

Garanties :
- chaque envoi porte un Content-MD5 : S3 refuse toute part altérée en route ;
- l'ETag renvoyé est comparé au MD5 attendu (et à l'ETag multipart recalculé) ;
- en mode sha256, le hash complet est calculé AVANT l'envoi (stocké en
  x-amz-meta-sha256) avec le MD5 de chaque part ; une part relue différemment
  pendant l'envoi révèle un fichier modifié, et l'objet n'est pas validé ;
- chaque part confirmée est inscrite au journal : après un arrêt brutal, la copie
  reprend à la première part manquante ;
- taille et date sont relues après l'envoi : un fichier modifié pendant la copie
  n'est jamais marqué comme copié.
"""

from __future__ import annotations

from any2s3.i18n import N_, tr

import base64
import errno as _errno
import hashlib
import logging
import random
import threading
import time
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectionClosedError,
    EndpointConnectionError,
    ReadTimeoutError,
    ConnectTimeoutError,
)

from ..units import human_size as _hs
from . import journal as J
from .keys import display_path
from .ratelimit import MemoryBudget, RateLimiter, ThrottledReader

log = logging.getLogger(__name__)
files_log = logging.getLogger("any2s3.files")   # une ligne par fichier (niveau de journal « files »)

MIB = 1024 * 1024
READ_CHUNK = 8 * MIB


class TransferError(Exception):
    """Échec définitif pour ce fichier lors de ce lancement."""


class SourceChanged(TransferError):
    """Le fichier source a changé pendant la copie."""


class TooLarge(TransferError):
    """Fichier plus gros que ce que le stockage S3 accepte pour un objet."""


class Interrupted(Exception):
    """Arrêt demandé : l'état est conservé pour reprendre."""


class Requeued(Exception):
    """Coupure de la source ou du S3 : le fichier est remis en file, sans compter d'échec."""


class UploadLost(Exception):
    """L'upload multipart n'existe plus côté S3 (expiré ou nettoyé)."""


@dataclass
class TransferConfig:
    multipart_threshold: int
    part_size: int
    max_part_size: int
    max_parts: int
    max_object_size: int
    part_concurrency: int
    verify: str            # none | size | sha256 | download
    overwrite: str         # never | if-different | always
    preserve_metadata: bool
    retries: int
    storage_class: str | None = None
    check_etag: bool = True     # désactiver si le stockage chiffre (SSE-KMS/SSE-C : ETag ≠ MD5)
    pool_size: int = 32         # parts envoyées en parallèle, tous fichiers confondus


STEP_LABELS = {
    "start": N_("préparation"),
    "wait": N_("en attente (pause, planning ou mémoire)"),
    "compare": N_("comparaison avec l'objet S3"),
    "hash": N_("calcul de l'empreinte SHA-256"),
    "read": N_("lecture"),
    "send": N_("envoi"),
    "assemble": N_("assemblage des parts"),
    "verify": N_("vérification sur S3"),
}


class FileActivity:
    """Ce que fait un worker sur un fichier, pour l'affichage en direct."""

    __slots__ = ("path", "size", "step", "done", "total", "parts_total", "parts_done", "started", "step_started", "sent")

    def __init__(self, path: str, size: int):
        self.path, self.size = path, size
        self.sent = 0
        self.step, self.done, self.total = "start", 0, 0
        self.parts_total = self.parts_done = 0
        self.started = self.step_started = time.time()

    def as_dict(self) -> dict:
        now = time.time()
        return {"path": self.path, "size": self.size, "step": self.step, "step_label": tr(STEP_LABELS.get(self.step, self.step)),
                "done": self.done, "total": self.total, "parts_total": self.parts_total, "parts_done": self.parts_done,
                "seconds": round(now - self.started, 1), "step_seconds": round(now - self.step_started, 1)}


class Stats:
    """Compteurs partagés par les workers (progression, débit, heure de fin, activité en direct)."""

    def __init__(self):
        self._lock = threading.Lock()
        self.bytes_sent = 0          # octets réellement envoyés pendant ce lancement
        self.bytes_resumed = 0       # octets déjà présents (parts reprises)
        self.bytes_done = 0          # octets des fichiers terminés (copiés ou identiques)
        self.files_done = 0
        self.files_skipped = 0
        self.files_failed = 0
        self.files: dict[int, FileActivity] = {}
        self.inflight: dict[int, int] = {}   # octets confirmés des fichiers en cours
        self.net_failures_in_a_row = 0       # coupe-circuit : S3 injoignable
        self.last_event = time.time()        # dernière activité (preuve de vie affichée)
        # où passe le temps des fils de copie (secondes cumulées) : lecture de la source, envoi au S3,
        # attente de la limite de débit, attente de mémoire, requêtes S3 de contrôle
        self._timing: dict[int, tuple] = {}   # mesures en cours : une longue part compte tout de suite
        self.io = {"read": 0.0, "send": 0.0, "throttle": 0.0, "memory": 0.0, "control": 0.0}

    def spent(self, kind: str, seconds: float) -> None:
        with self._lock:
            self.io[kind] += max(0.0, seconds)

    @contextmanager
    def timed(self, kind: str):
        t0 = time.monotonic()
        key = -threading.get_ident()          # un fil ne mesure qu'une chose à la fois
        with self._lock:
            self._timing[key] = (kind, t0, None)
        try:
            yield
        finally:
            with self._lock:
                self._timing.pop(key, None)
                self.io[kind] += time.monotonic() - t0

    @staticmethod
    def _split(io: dict, body, total: float) -> None:
        """Temps d'un envoi : l'attente de la limite de débit et la lecture en flux sont comptées à part."""
        io["throttle"] += body.waited
        io["read"] += body.read_seconds
        io["send"] += max(0.0, total - body.waited - body.read_seconds)

    @contextmanager
    def sending(self, body):
        t0 = time.monotonic()
        with self._lock:
            self._timing[id(body)] = ("send", t0, body)
        try:
            yield body
        finally:
            with self._lock:
                self._timing.pop(id(body), None)
                self._split(self.io, body, time.monotonic() - t0)

    def io_view(self) -> dict:
        now = time.monotonic()
        with self._lock:
            io = dict(self.io)
            for kind, t0, body in self._timing.values():
                if body is not None:
                    self._split(io, body, now - t0)
                else:
                    io[kind] += now - t0
        return {k: round(v, 3) for k, v in io.items()}

    @property
    def active(self) -> dict[int, str]:
        with self._lock:
            return {fid: a.path for fid, a in self.files.items()}

    @property
    def files_finished(self) -> int:
        return self.files_done + self.files_skipped + self.files_failed

    @property
    def progress_bytes(self) -> int:
        """Octets terminés + parts confirmées des fichiers en cours (sert à l'heure de fin)."""
        with self._lock:
            return self.bytes_done + sum(self.inflight.values())

    @property
    def progress_live(self) -> int:
        """Pour l'affichage : compte aussi ce qui est parti sur le réseau sans être encore confirmé."""
        with self._lock:
            live = 0
            for fid, a in self.files.items():
                confirmed = self.inflight.get(fid, 0)
                live += min(a.size, max(confirmed, a.sent))
            return self.bytes_done + live

    def file_progress(self, fid: int, n: int) -> None:
        with self._lock:
            self.inflight[fid] = self.inflight.get(fid, 0) + n
            self.last_event = time.time()

    def add_sent(self, n: int) -> None:
        with self._lock:
            self.bytes_sent += n
            self.last_event = time.time()

    def sent(self, fid: int, n: int) -> None:
        """Octets partis sur le réseau pour ce fichier (débit global et avancement du fichier)."""
        with self._lock:
            self.bytes_sent += n
            a = self.files.get(fid)
            if a is not None:
                a.done += n
                a.sent += n
            self.last_event = time.time()

    def add(self, **kw) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self, k, getattr(self, k) + v)
            self.last_event = time.time()

    def set_active(self, fid: int, name: str | None, size: int = 0) -> None:
        with self._lock:
            if name is None:
                self.files.pop(fid, None)
                self.inflight.pop(fid, None)
            else:
                self.files[fid] = FileActivity(name, size)
            self.last_event = time.time()

    def step(self, fid: int, step: str, *, total: int = 0, done: int = 0, parts_total: int = 0,
             parts_done: int = 0) -> None:
        with self._lock:
            a = self.files.get(fid)
            if a is None:
                return
            a.step, a.total, a.done = step, total, done
            a.parts_total, a.parts_done = parts_total, parts_done
            a.step_started = self.last_event = time.time()

    def advance(self, fid: int, n: int) -> None:
        with self._lock:
            a = self.files.get(fid)
            if a is not None:
                a.done += n
            self.last_event = time.time()

    def part_finished(self, fid: int) -> None:
        with self._lock:
            a = self.files.get(fid)
            if a is not None:
                a.parts_done += 1

    def activity(self, limit: int = 30) -> list[dict]:
        with self._lock:
            items = sorted(self.files.values(), key=lambda a: a.started)[:limit]
            return [a.as_dict() for a in items]


def plan_part_size(size: int, cfg: TransferConfig) -> int:
    """Taille de part : celle du profil, agrandie pour tenir en max_parts parts (multiple de 1 Mio)."""
    if size > cfg.max_object_size:
        raise TooLarge(tr("fichier de {size} octets : dépasse la taille maximale d'un objet ({cfg_max_object_size} octets, réglage copy.max_object_size)", size=size, cfg_max_object_size=cfg.max_object_size))
    part = max(cfg.part_size, -(-size // cfg.max_parts))
    part = -(-part // MIB) * MIB
    if part > cfg.max_part_size:
        raise TooLarge(tr('fichier de {size} octets : il faudrait des parts de {part} octets, au-delà de copy.max_part_size ({cfg_max_part_size})', size=size, part=part, cfg_max_part_size=cfg.max_part_size))
    return part


def mtime_str(ns: int) -> str:
    return f"{ns // 1_000_000_000}.{ns % 1_000_000_000:09d}"


def _md5_b64(hexdigest: str) -> str:
    return base64.b64encode(bytes.fromhex(hexdigest)).decode()


def _etag(raw: str | None) -> str:
    return (raw or "").strip('"').lower()


def _is_plain_md5(etag: str) -> bool:
    return len(etag) == 32 and all(c in "0123456789abcdef" for c in etag)


def _error_code(exc: Exception) -> str:
    if isinstance(exc, ClientError):
        return str(exc.response.get("Error", {}).get("Code", ""))
    return ""


def _http_status(exc: Exception) -> int:
    if isinstance(exc, ClientError):
        return int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") or 0)
    return 0


_RETRIABLE_CODES = {"RequestTimeout", "SlowDown", "InternalError", "ServiceUnavailable", "Throttling",
                    "ThrottlingException", "RequestTimeTooSkewed", "BadDigest", "InvalidDigest",
                    "IncompleteBody", "OperationAborted", "XAmzContentSHA256Mismatch"}


def is_retriable(exc: Exception) -> bool:
    if isinstance(exc, (EndpointConnectionError, ConnectionClosedError, ReadTimeoutError, ConnectTimeoutError)):
        return True
    if isinstance(exc, ClientError):
        return _error_code(exc) in _RETRIABLE_CODES or _http_status(exc) >= 500
    if isinstance(exc, BotoCoreError):
        return True  # erreurs de transport diverses (IncompleteRead, SSL...)
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    return False


def error_code(exc: BaseException) -> str:
    """Code court d'une erreur, pour l'historique d'un fichier : EACCES, EIO, AccessDenied…"""
    if isinstance(exc, SourceChanged):
        return "MODIFIE"
    if isinstance(exc, TooLarge):
        return "TROP_GROS"
    if isinstance(exc, UploadLost):
        return "UPLOAD_PERDU"
    if isinstance(exc, OSError) and exc.errno:
        return _errno.errorcode.get(exc.errno, str(exc.errno))
    return _error_code(exc) or exc.__class__.__name__  # type: ignore[arg-type]


def describe(exc: Exception) -> str:
    code = _error_code(exc)
    if code:
        msg = exc.response.get("Error", {}).get("Message", "")  # type: ignore[attr-defined]
        return f"{code} : {msg}" if msg else code
    text = str(exc) or exc.__class__.__name__
    return text if len(text) < 500 else text[:500] + "…"


class Uploader:
    def __init__(self, client, bucket: str, jrnl: J.Journal, cfg: TransferConfig, limiter: RateLimiter,
                 budget: MemoryBudget, stats: Stats, stop: threading.Event, tag: str = "",
                 outage_check=None, in_outage=None, source=None):
        """source : d'où lire (sources.FileSource, sources.S3Source) ; absente, `path` est un fichier."""
        self.source = source
        self.s3 = client
        self.bucket = bucket
        self.j = jrnl
        self.cfg = cfg
        self.limiter = limiter
        self.budget = budget
        self.stats = stats
        self.stop = stop
        self._parts_pool = ThreadPoolExecutor(max_workers=max(1, cfg.pool_size), thread_name_prefix=f"{tag}part")
        self._started: dict[int, float] = {}
        # outage_check(kind, exc) -> True si l'erreur vient d'une coupure générale (source ou S3)
        self.outage_check = outage_check or (lambda kind, exc: False)
        self.in_outage = in_outage or (lambda: False)
        self._tl = threading.local()   # fichier traité par ce fil (historique des incidents)

    def _step_of(self, fid: int) -> str | None:
        with self.stats._lock:
            a = self.stats.files.get(fid)
            return a.step if a is not None else None

    def close(self) -> None:
        self._parts_pool.shutdown(wait=True)

    # ------------------------------------------------------------------ retries
    def _call(self, what: str, fn, *args, **kwargs):
        """Appel S3 avec reprise sur erreur transitoire (en plus des retries de botocore)."""
        attempt = 0
        while True:
            if self.stop.is_set():
                raise Interrupted()
            try:
                return fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001
                if _error_code(exc) == "NoSuchUpload":
                    raise UploadLost(describe(exc)) from exc
                if is_retriable(exc) and self.in_outage():
                    raise Requeued() from exc
                if not is_retriable(exc) or attempt >= self.cfg.retries:
                    raise
                attempt += 1
                delay = min(60.0, (2 ** attempt)) * (0.5 + random.random() / 2)
                log.warning(tr('%s : %s — nouvel essai %d/%d dans %.0fs'), what, describe(exc), attempt,
                            self.cfg.retries, delay)
                fid = getattr(self._tl, "fid", None)
                if fid is not None:
                    self.j.add_event(fid, "retry", tr('{what} : {err} — nouvel essai {attempt}/{retries}', what=what, err=describe(exc), attempt=attempt, retries=self.cfg.retries),
                                     code=error_code(exc), step=self._step_of(fid))
                if self.stop.wait(delay):
                    raise Interrupted() from exc

    # ------------------------------------------------------------------ fichier
    def upload(self, row: J.FileRow, path: bytes | None = None) -> str:
        """Copie un fichier. Renvoie le statut final (done, skipped, failed) ou lève Interrupted."""
        name = display_path(row.relpath)
        self.stats.set_active(row.id, name, row.size)
        t0 = time.time()
        self._started[row.id] = t0
        self._tl.fid = row.id

        def failed(msg: str, exc: BaseException | None = None) -> str:
            self.j.set_status(row.id, J.FAILED, msg, attempt=True, started=t0)
            self.j.add_event(row.id, "failed", msg, code=error_code(exc) if exc is not None else None,
                             step=self._step_of(row.id))
            log.error("%s : %s", name, msg)
            self.stats.add(files_failed=1)
            return J.FAILED

        def requeue(exc: BaseException | None = None) -> str:
            # en cours d'envoi multipart : on garde l'upload, il reprendra à la part manquante
            self.j.set_status(row.id, J.IN_PROGRESS if self.j.get_upload(row.id) else J.PENDING, None)
            cause = exc.__cause__ if exc is not None and exc.__cause__ is not None else exc
            self.j.add_event(row.id, "requeued", tr('remis en file pendant une coupure')
                             + (f" ({describe(cause)})" if cause is not None and not isinstance(cause, Requeued) else ""),
                             code=error_code(cause) if cause is not None and not isinstance(cause, Requeued) else None,
                             step=self._step_of(row.id))
            log.debug(tr('%s : remis en file (coupure)'), name)
            raise Requeued()

        try:
            status = self._upload(row, path)
            if status == J.DONE and row.attempts:
                self.j.add_event(row.id, "ok", tr('copié après {row_attempts} échec(s)', row_attempts=row.attempts))
            with self.stats._lock:
                self.stats.net_failures_in_a_row = 0
            secs = max(time.time() - t0, 1e-6)
            if status == J.DONE:
                files_log.info(tr('copié : %s (%s en %.1f s, %s/s)'), name, _hs(row.size), secs, _hs(row.size / secs))
            else:
                files_log.info(tr('identique sur S3, non renvoyé : %s (%s)'), name, _hs(row.size))
            return status
        except Interrupted:
            raise
        except Requeued as exc:
            return requeue(exc)
        except TransferError as exc:
            return failed(str(exc), exc)
        except UploadLost as exc:
            self.j.drop_upload(row.id)
            return failed(tr('upload multipart perdu côté S3, à reprendre : {exc}', exc=exc), exc)
        except OSError as exc:
            if isinstance(exc, (ConnectionError, TimeoutError)):
                if self.outage_check("s3", exc):
                    return requeue(exc)
                self.stats.add(net_failures_in_a_row=1)
                return failed(tr('réseau : {describe}', describe=describe(exc)), exc)
            if self.outage_check("source", exc):
                return requeue(exc)
            return failed(tr('lecture source : {err}', err=exc.strerror or exc), exc)
        except Exception as exc:  # noqa: BLE001
            if is_retriable(exc):
                if self.outage_check("s3", exc):
                    return requeue(exc)
                self.stats.add(net_failures_in_a_row=1)
            return failed(describe(exc), exc)
        finally:
            self._started.pop(row.id, None)
            self.stats.set_active(row.id, None)

    def _open(self, row: J.FileRow, path: bytes | None):
        if self.source is not None:
            return self.source.open(row, path)
        from .sources import FileHandle
        return FileHandle(path, row)  # type: ignore[arg-type]

    def _identity(self, row: J.FileRow) -> dict:
        if self.source is not None:
            return self.source.identity_meta(row)
        return {"mtime": mtime_str(row.mtime_ns)}

    def _upload(self, row: J.FileRow, path: bytes | None) -> str:
        h = self._open(row, path)   # relit la source : SourceChanged si elle a changé depuis le scan
        try:
            return self._upload_open(row, h)
        finally:
            h.close()

    def _upload_open(self, row: J.FileRow, h) -> str:
        cfg = self.cfg
        if row.size > cfg.max_object_size:
            plan_part_size(row.size, cfg)  # lève TooLarge avec un message clair

        t0 = self._started.get(row.id)
        upload = self.j.get_upload(row.id)
        if upload is None and cfg.overwrite != "always":
            self.stats.step(row.id, "compare")
            with self.stats.timed("control"):
                verdict = self._compare_existing(row)
            if verdict == "same":
                self.j.set_status(row.id, J.SKIPPED, None, started=t0)
                self.stats.add(files_skipped=1, bytes_done=row.size)
                return J.SKIPPED
            if verdict == "different" and cfg.overwrite == "never":
                raise TransferError(tr("l'objet existe déjà sur S3 avec un contenu différent (overwrite: never)"))

        self.j.set_status(row.id, J.IN_PROGRESS, None, started=t0)
        if row.size < cfg.multipart_threshold:
            sha256, etag = self._put_single(row, h)
        else:
            sha256, etag = self._put_multipart(row, h, upload)

        h.check_unchanged()
        with self.stats.timed("control"):
            self._verify(row, sha256)
        self.j.set_status(row.id, J.DONE, None, sha256=sha256, etag=etag, started=t0)
        self.stats.add(files_done=1, bytes_done=row.size)
        return J.DONE

    # ------------------------------------------------------------------ comparaison
    def _head(self, key: str) -> dict | None:
        try:
            return self._call(f"HEAD {key}", self.s3.head_object, Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if _http_status(exc) == 404 or _error_code(exc) in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def _compare_existing(self, row: J.FileRow) -> str:
        head = self._head(row.key)
        if head is None:
            return "absent"
        meta = {k.lower(): v for k, v in (head.get("Metadata") or {}).items()}
        if head.get("ContentLength") != row.size:
            return "different"
        if any(meta.get(k) != v for k, v in self._identity(row).items()):
            return "different"
        if row.sha256 and meta.get("sha256") and meta["sha256"] != row.sha256:
            return "different"
        return "same"

    def _metadata(self, h, sha256: str | None) -> dict:
        """Métadonnées de l'objet, fournies par la source (dates et droits d'origine, ou métadonnées
        de l'objet S3 source), plus le SHA-256 du contenu."""
        meta = h.metadata(self.cfg.preserve_metadata)
        if sha256:
            meta["sha256"] = sha256
        return meta

    def _extra(self, h=None) -> dict:
        extra = {"StorageClass": self.cfg.storage_class} if self.cfg.storage_class else {}
        if h is not None and getattr(h, "content_type", None):
            extra["ContentType"] = h.content_type
        return extra

    # ------------------------------------------------------------------ PutObject
    def _put_single(self, row: J.FileRow, h) -> tuple[str | None, str]:
        need_sha = self.cfg.verify in ("sha256", "download")
        self.stats.step(row.id, "wait")
        if not self.limiter.wait_not_paused(self.stop):
            raise Interrupted()
        with self.stats.timed("memory"):
            if not self.budget.acquire(row.size, self.stop):
                raise Interrupted()
        self.stats.step(row.id, "read")
        try:
            with self.stats.timed("read"):
                data = h.read_exact(row.size, 0) if row.size else b""
                md5 = hashlib.md5(data).hexdigest()
                sha256 = hashlib.sha256(data).hexdigest() if need_sha else None
            if sha256:
                self.j.set_sha256(row.id, sha256)

            meta = self._metadata(h, sha256)
            self.stats.step(row.id, "send", total=row.size)

            def send():
                body = ThrottledReader(self.limiter, data=data, on_read=lambda n: self.stats.sent(row.id, n))
                try:
                    with self.stats.sending(body):
                        return self.s3.put_object(Bucket=self.bucket, Key=row.key, Body=body, ContentLength=row.size,
                                                  ContentMD5=_md5_b64(md5), Metadata=meta, **self._extra(h))
                finally:
                    body.close()

            resp = self._call(f"PUT {row.key}", send)
        finally:
            self.budget.release(row.size)
        etag = _etag(resp.get("ETag"))
        if self.cfg.check_etag and _is_plain_md5(etag) and etag != md5:
            raise TransferError(tr('ETag renvoyé par S3 ({etag}) différent du MD5 envoyé ({md5})', etag=etag, md5=md5))
        return sha256, etag

    # ------------------------------------------------------------------ multipart
    def _prehash(self, row: J.FileRow, h, part_size: int) -> str:
        """Lit le fichier une fois : SHA-256 complet + MD5 de chaque part, inscrits au journal."""
        sha = hashlib.sha256()
        md5s: list[tuple[int, int, str]] = []
        self.stats.step(row.id, "hash", total=row.size)
        offset, number = 0, 1
        while offset < row.size:
            length = min(part_size, row.size - offset)
            m = hashlib.md5()
            done = 0
            while done < length:
                if self.stop.is_set():
                    raise Interrupted()
                b = h.pread(min(READ_CHUNK, length - done), offset + done)
                if not b:
                    raise SourceChanged(tr('fichier source raccourci pendant la lecture'))
                sha.update(b)
                m.update(b)
                done += len(b)
                self.stats.advance(row.id, len(b))
            md5s.append((number, length, m.hexdigest()))
            offset += length
            number += 1
        digest = sha.hexdigest()
        self.j.set_planned_parts(row.id, md5s)
        self.j.set_sha256(row.id, digest)
        return digest

    def _abort(self, key: str, upload_id: str) -> None:
        try:
            self.s3.abort_multipart_upload(Bucket=self.bucket, Key=key, UploadId=upload_id)
        except Exception as exc:  # noqa: BLE001
            log.debug("abort %s : %s", upload_id, describe(exc))

    def _server_parts(self, key: str, upload_id: str) -> dict[int, tuple[int, str]]:
        parts: dict[int, tuple[int, str]] = {}
        marker = 0
        while True:
            resp = self._call(f"LIST PARTS {key}", self.s3.list_parts, Bucket=self.bucket, Key=key,
                              UploadId=upload_id, PartNumberMarker=marker, MaxParts=1000)
            for p in resp.get("Parts", []):
                parts[p["PartNumber"]] = (p["Size"], _etag(p["ETag"]))
            if not resp.get("IsTruncated"):
                return parts
            marker = int(resp["NextPartNumberMarker"])

    def _put_multipart(self, row: J.FileRow, h, upload: J.UploadRow | None) -> tuple[str | None, str]:
        cfg = self.cfg
        part_size = plan_part_size(row.size, cfg)
        n_parts = -(-row.size // part_size)
        need_sha = cfg.verify in ("sha256", "download")
        done: dict[int, tuple[int, str, str]] = {}

        # 1. reprise d'un upload existant ?
        if upload is not None:
            version = self.j.get_meta(f"srcver:{row.id}")
            if (upload.size, upload.mtime_ns, upload.part_size) != (row.size, row.mtime_ns, part_size) or \
                    (need_sha and not row.sha256) or (h.version is not None and version != h.version):
                log.info(tr('%s : upload précédent obsolète, recommencé'), row.key)
                self._abort(row.key, upload.upload_id)
                self.j.drop_upload(row.id)
                upload = None
            else:
                try:
                    server = self._server_parts(row.key, upload.upload_id)
                except UploadLost:
                    log.info(tr('%s : upload précédent introuvable côté S3, recommencé'), row.key)
                    self.j.drop_upload(row.id)
                    upload = None
                else:
                    for n, (size, md5, etag) in self.j.done_parts(row.id).items():
                        if server.get(n) == (size, etag):
                            done[n] = (size, md5, etag)
                    resumed = sum(s for s, _, _ in done.values())
                    if done:
                        log.info(tr('%s : reprise, %d/%d parts déjà envoyées'), row.key, len(done), n_parts)
                    self.stats.add(bytes_resumed=resumed)
                    self.stats.file_progress(row.id, resumed)

        sha256 = row.sha256 if upload is not None else None
        planned: dict[int, tuple[int, str]] = {}
        if upload is None:
            if need_sha:
                with self.stats.timed("read"):
                    sha256 = self._prehash(row, h, part_size)
            with self.stats.timed("control"):
                resp = self._call(f"CREATE {row.key}", self.s3.create_multipart_upload, Bucket=self.bucket,
                                  Key=row.key, Metadata=self._metadata(h, sha256), **self._extra(h))
            upload = J.UploadRow(resp["UploadId"], part_size, row.size, row.mtime_ns)
            self.j.start_upload(row.id, upload.upload_id, part_size, row.size, row.mtime_ns)
            if h.version is not None:
                # version de l'objet source : une reprise ne mélange jamais les parts de deux versions
                self.j.set_meta(f"srcver:{row.id}", h.version)
        if need_sha:
            planned = self.j.planned_parts(row.id)

        # 2. envoi des parts manquantes, en parallèle
        todo = [n for n in range(1, n_parts + 1) if n not in done]
        self.stats.step(row.id, "send", total=row.size, done=sum(sz for sz, _, _ in done.values()),
                        parts_total=n_parts, parts_done=len(done))
        on_sent = lambda n: self.stats.sent(row.id, n)  # noqa: E731
        lost = threading.Event()

        def send_part(n: int) -> None:
            self._tl.fid = row.id
            if self.stop.is_set() or lost.is_set():
                raise Interrupted()
            if not self.limiter.wait_not_paused(self.stop):
                raise Interrupted()
            offset = (n - 1) * part_size
            length = min(part_size, row.size - offset)
            buffered = length <= self.budget.total
            data = None
            if buffered:
                with self.stats.timed("memory"):
                    if not self.budget.acquire(length, self.stop):
                        raise Interrupted()
            try:
                tr0 = time.monotonic()
                if buffered:
                    data = h.read_exact(length, offset)
                    md5 = hashlib.md5(data).hexdigest()
                else:  # part plus grosse que le budget mémoire : lue deux fois, en flux
                    m = hashlib.md5()
                    pos = 0
                    while pos < length:
                        b = h.pread(min(READ_CHUNK, length - pos), offset + pos)
                        if not b:
                            raise SourceChanged(tr('fichier source raccourci pendant la lecture'))
                        m.update(b)
                        pos += len(b)
                    md5 = m.hexdigest()
                self.stats.spent("read", time.monotonic() - tr0)
                if planned and planned.get(n, (None, None))[1] != md5:
                    raise SourceChanged(tr("part {n} relue différemment pendant l'envoi : fichier modifié", n=n))

                def send():
                    if data is not None:
                        body = ThrottledReader(self.limiter, data=data, on_read=on_sent)
                    else:
                        body = ThrottledReader(self.limiter, reader=h, offset=offset, length=length,
                                               on_read=on_sent)
                    try:
                        with self.stats.sending(body):
                            return self.s3.upload_part(Bucket=self.bucket, Key=row.key, UploadId=upload.upload_id,
                                                       PartNumber=n, Body=body, ContentLength=length,
                                                       ContentMD5=_md5_b64(md5))
                    finally:
                        body.close()

                resp = self._call(f"PART {n}/{n_parts} {row.key}", send)
            finally:
                if buffered:
                    self.budget.release(length)
            etag = _etag(resp.get("ETag"))
            if self.cfg.check_etag and _is_plain_md5(etag) and etag != md5:
                raise TransferError(tr('part {n} : ETag renvoyé ({etag}) différent du MD5 envoyé ({md5})', n=n, etag=etag, md5=md5))
            self.j.part_done(row.id, n, length, md5, etag)
            self.stats.file_progress(row.id, length)
            self.stats.part_finished(row.id)
            log.debug(tr('%s : part %d/%d confirmée (%s)'), row.key, n, n_parts, _hs(length))

        futures = [self._parts_pool.submit(send_part, n) for n in todo]
        finished, not_done = wait(futures, return_when=FIRST_EXCEPTION)
        first_exc = None
        for f in finished:
            exc = f.exception()
            if exc is not None and not isinstance(exc, Interrupted):
                first_exc = first_exc or exc
        if first_exc is not None or not_done:
            lost.set()
            wait(not_done)
            for f in not_done:
                exc = f.exception()
                if exc is not None and not isinstance(exc, Interrupted) and first_exc is None:
                    first_exc = exc
        if first_exc is None and any(isinstance(f.exception(), Interrupted) for f in futures if f.done()):
            raise Interrupted()
        if first_exc is not None:
            if isinstance(first_exc, SourceChanged):
                self._abort(row.key, upload.upload_id)
                self.j.drop_upload(row.id)
            raise first_exc

        # 3. assemblage
        self.stats.step(row.id, "assemble", parts_total=n_parts, parts_done=n_parts)
        parts = self.j.done_parts(row.id)
        if sorted(parts) != list(range(1, n_parts + 1)):
            raise TransferError(tr('parts manquantes avant assemblage : {n}', n=n_parts - len(parts)))
        md5_concat = b"".join(bytes.fromhex(parts[n][1]) for n in range(1, n_parts + 1))
        expected = f"{hashlib.md5(md5_concat).hexdigest()}-{n_parts}"
        try:
            with self.stats.timed("control"):
                resp = self._call(f"COMPLETE {row.key}", self.s3.complete_multipart_upload, Bucket=self.bucket,
                                  Key=row.key, UploadId=upload.upload_id,
                                  MultipartUpload={"Parts": [{"PartNumber": n, "ETag": f'"{parts[n][2]}"'}
                                                             for n in range(1, n_parts + 1)]})
            etag = _etag(resp.get("ETag"))
        except UploadLost:
            # La réponse d'un assemblage réussi a pu se perdre : on vérifie l'objet.
            head = self._head(row.key)
            meta = {k.lower(): v for k, v in ((head or {}).get("Metadata") or {}).items()}
            if head and head.get("ContentLength") == row.size and \
                    all(meta.get(k) == v for k, v in self._identity(row).items()):
                etag = _etag(head.get("ETag"))
            else:
                raise
        self.j.drop_upload(row.id)
        if self.cfg.check_etag and "-" in etag and etag != expected:
            raise TransferError(tr("ETag final ({etag}) différent de l'ETag attendu ({expected}) : objet incohérent", etag=etag, expected=expected))
        return sha256, etag

    # ------------------------------------------------------------------ vérification
    def _verify(self, row: J.FileRow, sha256: str | None) -> None:
        mode = self.cfg.verify
        if mode == "none":
            return
        self.stats.step(row.id, "verify", total=row.size if mode == "download" else 0)
        head = self._head(row.key)
        if head is None:
            raise TransferError(tr("vérification : objet introuvable après l'envoi"))
        if head.get("ContentLength") != row.size:
            raise TransferError(tr('vérification : taille {get} sur S3, {row_size} attendue', get=head.get('ContentLength'), row_size=row.size))
        if mode in ("sha256", "download"):
            meta = {k.lower(): v for k, v in (head.get("Metadata") or {}).items()}
            if meta.get("sha256") != sha256:
                raise TransferError(tr('vérification : x-amz-meta-sha256 absent ou différent'))
        if mode == "download":
            h = hashlib.sha256()
            resp = self._call(f"GET {row.key}", self.s3.get_object, Bucket=self.bucket, Key=row.key)
            body = resp["Body"]
            try:
                for chunk in iter(lambda: body.read(READ_CHUNK), b""):
                    if self.stop.is_set():
                        raise Interrupted()
                    h.update(chunk)
                    self.stats.advance(row.id, len(chunk))
            finally:
                body.close()
            if h.hexdigest() != sha256:
                raise TransferError(tr('vérification : le contenu relu sur S3 ne correspond pas au SHA-256 source'))
