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

import base64
import hashlib
import logging
import os
import random
import threading
import time
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import dataclass

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectionClosedError,
    EndpointConnectionError,
    ReadTimeoutError,
    ConnectTimeoutError,
)

from . import journal as J
from .keys import display_path
from .ratelimit import MemoryBudget, RateLimiter, ThrottledReader

log = logging.getLogger(__name__)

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


class Stats:
    """Compteurs partagés par les workers (progression, débit, heure de fin)."""

    def __init__(self):
        self._lock = threading.Lock()
        self.bytes_sent = 0          # octets réellement envoyés pendant ce lancement
        self.bytes_resumed = 0       # octets déjà présents (parts reprises)
        self.bytes_done = 0          # octets des fichiers terminés (copiés ou identiques)
        self.files_done = 0
        self.files_skipped = 0
        self.files_failed = 0
        self.active: dict[int, str] = {}
        self.inflight: dict[int, int] = {}   # octets confirmés des fichiers en cours
        self.net_failures_in_a_row = 0       # coupe-circuit : S3 injoignable

    @property
    def progress_bytes(self) -> int:
        with self._lock:
            return self.bytes_done + sum(self.inflight.values())

    def file_progress(self, fid: int, n: int) -> None:
        with self._lock:
            self.inflight[fid] = self.inflight.get(fid, 0) + n

    def add_sent(self, n: int) -> None:
        with self._lock:
            self.bytes_sent += n

    def add(self, **kw) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self, k, getattr(self, k) + v)

    def set_active(self, fid: int, name: str | None) -> None:
        with self._lock:
            if name is None:
                self.active.pop(fid, None)
                self.inflight.pop(fid, None)
            else:
                self.active[fid] = name


def plan_part_size(size: int, cfg: TransferConfig) -> int:
    """Taille de part : celle du profil, agrandie pour tenir en max_parts parts (multiple de 1 Mio)."""
    if size > cfg.max_object_size:
        raise TooLarge(f"fichier de {size} octets : dépasse la taille maximale d'un objet "
                       f"({cfg.max_object_size} octets, réglage copy.max_object_size)")
    part = max(cfg.part_size, -(-size // cfg.max_parts))
    part = -(-part // MIB) * MIB
    if part > cfg.max_part_size:
        raise TooLarge(f"fichier de {size} octets : il faudrait des parts de {part} octets, au-delà de "
                       f"copy.max_part_size ({cfg.max_part_size})")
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


def describe(exc: Exception) -> str:
    code = _error_code(exc)
    if code:
        msg = exc.response.get("Error", {}).get("Message", "")  # type: ignore[attr-defined]
        return f"{code} : {msg}" if msg else code
    text = str(exc) or exc.__class__.__name__
    return text if len(text) < 500 else text[:500] + "…"


def _pread_exact(fd: int, length: int, offset: int) -> bytearray:
    """Lit exactement `length` octets dans un seul buffer (pas de copie intermédiaire)."""
    buf = bytearray(length)
    view = memoryview(buf)
    got = 0
    try:
        while got < length:
            n = os.preadv(fd, [view[got:got + READ_CHUNK]], offset + got)
            if n == 0:
                raise SourceChanged("fichier source raccourci pendant la lecture")
            got += n
    finally:
        view.release()
    return buf


class Uploader:
    def __init__(self, client, bucket: str, jrnl: J.Journal, cfg: TransferConfig, limiter: RateLimiter,
                 budget: MemoryBudget, stats: Stats, stop: threading.Event):
        self.s3 = client
        self.bucket = bucket
        self.j = jrnl
        self.cfg = cfg
        self.limiter = limiter
        self.budget = budget
        self.stats = stats
        self.stop = stop
        self._parts_pool = ThreadPoolExecutor(max_workers=max(1, cfg.pool_size), thread_name_prefix="part")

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
                if not is_retriable(exc) or attempt >= self.cfg.retries:
                    raise
                attempt += 1
                delay = min(60.0, (2 ** attempt)) * (0.5 + random.random() / 2)
                log.warning("%s : %s — nouvel essai %d/%d dans %.0fs", what, describe(exc), attempt,
                            self.cfg.retries, delay)
                if self.stop.wait(delay):
                    raise Interrupted() from exc

    # ------------------------------------------------------------------ fichier
    def upload(self, row: J.FileRow, path: bytes) -> str:
        """Copie un fichier. Renvoie le statut final (done, skipped, failed) ou lève Interrupted."""
        name = display_path(row.relpath)
        self.stats.set_active(row.id, name)
        try:
            status = self._upload(row, path)
            with self.stats._lock:
                self.stats.net_failures_in_a_row = 0
            return status
        except Interrupted:
            raise
        except TransferError as exc:
            self.j.set_status(row.id, J.FAILED, str(exc), attempt=True)
            log.error("%s : %s", name, exc)
            self.stats.add(files_failed=1)
            return J.FAILED
        except UploadLost as exc:
            self.j.drop_upload(row.id)
            self.j.set_status(row.id, J.FAILED, f"upload multipart perdu côté S3, à reprendre : {exc}", attempt=True)
            self.stats.add(files_failed=1)
            return J.FAILED
        except OSError as exc:
            if isinstance(exc, (ConnectionError, TimeoutError)):
                msg = f"réseau : {describe(exc)}"
                self.stats.add(net_failures_in_a_row=1)
            else:
                msg = f"lecture source : {exc.strerror or exc}"
            self.j.set_status(row.id, J.FAILED, msg, attempt=True)
            log.error("%s : %s", name, msg)
            self.stats.add(files_failed=1)
            return J.FAILED
        except Exception as exc:  # noqa: BLE001
            self.j.set_status(row.id, J.FAILED, describe(exc), attempt=True)
            log.error("%s : %s", name, describe(exc))
            self.stats.add(files_failed=1)
            if is_retriable(exc):
                self.stats.add(net_failures_in_a_row=1)
            return J.FAILED
        finally:
            self.stats.set_active(row.id, None)

    def _upload(self, row: J.FileRow, path: bytes) -> str:
        st = os.stat(path)
        if st.st_size != row.size or st.st_mtime_ns != row.mtime_ns:
            raise SourceChanged("fichier modifié depuis le scan : sera recopié au prochain passage")
        cfg = self.cfg
        if row.size > cfg.max_object_size:
            plan_part_size(row.size, cfg)  # lève TooLarge avec un message clair

        upload = self.j.get_upload(row.id)
        if upload is None and cfg.overwrite != "always":
            verdict = self._compare_existing(row)
            if verdict == "same":
                self.j.set_status(row.id, J.SKIPPED, None)
                self.stats.add(files_skipped=1, bytes_done=row.size)
                return J.SKIPPED
            if verdict == "different" and cfg.overwrite == "never":
                raise TransferError("l'objet existe déjà sur S3 avec un contenu différent (overwrite: never)")

        self.j.set_status(row.id, J.IN_PROGRESS, None)
        if row.size < cfg.multipart_threshold:
            sha256, etag = self._put_single(row, path)
        else:
            sha256, etag = self._put_multipart(row, path, upload)

        st2 = os.stat(path)
        if st2.st_size != row.size or st2.st_mtime_ns != row.mtime_ns:
            raise SourceChanged("fichier modifié pendant la copie : sera recopié au prochain passage")
        self._verify(row, sha256)
        self.j.set_status(row.id, J.DONE, None, sha256=sha256, etag=etag)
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
        if meta.get("mtime") != mtime_str(row.mtime_ns):
            return "different"
        if row.sha256 and meta.get("sha256") and meta["sha256"] != row.sha256:
            return "different"
        return "same"

    def _metadata(self, row: J.FileRow, sha256: str | None) -> dict:
        meta = {"mtime": mtime_str(row.mtime_ns)}
        if self.cfg.preserve_metadata:
            if row.uid is not None:
                meta["uid"] = str(row.uid)
            if row.gid is not None:
                meta["gid"] = str(row.gid)
            if row.mode is not None:
                meta["mode"] = oct(row.mode & 0o7777)
        if sha256:
            meta["sha256"] = sha256
        return meta

    def _extra(self) -> dict:
        return {"StorageClass": self.cfg.storage_class} if self.cfg.storage_class else {}

    # ------------------------------------------------------------------ PutObject
    def _put_single(self, row: J.FileRow, path: bytes) -> tuple[str | None, str]:
        need_sha = self.cfg.verify in ("sha256", "download")
        if not self.limiter.wait_not_paused(self.stop):
            raise Interrupted()
        if not self.budget.acquire(row.size, self.stop):
            raise Interrupted()
        try:
            fd = os.open(path, os.O_RDONLY)
            try:
                data = _pread_exact(fd, row.size, 0) if row.size else b""
            finally:
                os.close(fd)
            md5 = hashlib.md5(data).hexdigest()
            sha256 = hashlib.sha256(data).hexdigest() if need_sha else None
            if sha256:
                self.j.set_sha256(row.id, sha256)

            def send():
                body = ThrottledReader(self.limiter, data=data, on_read=None)
                try:
                    return self.s3.put_object(Bucket=self.bucket, Key=row.key, Body=body, ContentLength=row.size,
                                              ContentMD5=_md5_b64(md5), Metadata=self._metadata(row, sha256),
                                              **self._extra())
                finally:
                    body.close()

            resp = self._call(f"PUT {row.key}", send)
            self.stats.add_sent(row.size)
        finally:
            self.budget.release(row.size)
        etag = _etag(resp.get("ETag"))
        if self.cfg.check_etag and _is_plain_md5(etag) and etag != md5:
            raise TransferError(f"ETag renvoyé par S3 ({etag}) différent du MD5 envoyé ({md5})")
        return sha256, etag

    # ------------------------------------------------------------------ multipart
    def _prehash(self, row: J.FileRow, path: bytes, part_size: int) -> str:
        """Lit le fichier une fois : SHA-256 complet + MD5 de chaque part, inscrits au journal."""
        sha = hashlib.sha256()
        md5s: list[tuple[int, int, str]] = []
        fd = os.open(path, os.O_RDONLY)
        try:
            offset, number = 0, 1
            while offset < row.size:
                length = min(part_size, row.size - offset)
                m = hashlib.md5()
                done = 0
                while done < length:
                    if self.stop.is_set():
                        raise Interrupted()
                    b = os.pread(fd, min(READ_CHUNK, length - done), offset + done)
                    if not b:
                        raise SourceChanged("fichier source raccourci pendant la lecture")
                    sha.update(b)
                    m.update(b)
                    done += len(b)
                md5s.append((number, length, m.hexdigest()))
                offset += length
                number += 1
        finally:
            os.close(fd)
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

    def _put_multipart(self, row: J.FileRow, path: bytes, upload: J.UploadRow | None) -> tuple[str | None, str]:
        cfg = self.cfg
        part_size = plan_part_size(row.size, cfg)
        n_parts = -(-row.size // part_size)
        need_sha = cfg.verify in ("sha256", "download")
        done: dict[int, tuple[int, str, str]] = {}

        # 1. reprise d'un upload existant ?
        if upload is not None:
            if (upload.size, upload.mtime_ns, upload.part_size) != (row.size, row.mtime_ns, part_size) or \
                    (need_sha and not row.sha256):
                log.info("%s : upload précédent obsolète, recommencé", row.key)
                self._abort(row.key, upload.upload_id)
                self.j.drop_upload(row.id)
                upload = None
            else:
                try:
                    server = self._server_parts(row.key, upload.upload_id)
                except UploadLost:
                    log.info("%s : upload précédent introuvable côté S3, recommencé", row.key)
                    self.j.drop_upload(row.id)
                    upload = None
                else:
                    for n, (size, md5, etag) in self.j.done_parts(row.id).items():
                        if server.get(n) == (size, etag):
                            done[n] = (size, md5, etag)
                    resumed = sum(s for s, _, _ in done.values())
                    if done:
                        log.info("%s : reprise, %d/%d parts déjà envoyées", row.key, len(done), n_parts)
                    self.stats.add(bytes_resumed=resumed)
                    self.stats.file_progress(row.id, resumed)

        sha256 = row.sha256 if upload is not None else None
        planned: dict[int, tuple[int, str]] = {}
        if upload is None:
            if need_sha:
                sha256 = self._prehash(row, path, part_size)
            resp = self._call(f"CREATE {row.key}", self.s3.create_multipart_upload, Bucket=self.bucket,
                              Key=row.key, Metadata=self._metadata(row, sha256), **self._extra())
            upload = J.UploadRow(resp["UploadId"], part_size, row.size, row.mtime_ns)
            self.j.start_upload(row.id, upload.upload_id, part_size, row.size, row.mtime_ns)
        if need_sha:
            planned = self.j.planned_parts(row.id)

        # 2. envoi des parts manquantes, en parallèle
        todo = [n for n in range(1, n_parts + 1) if n not in done]
        lost = threading.Event()

        def send_part(n: int) -> None:
            if self.stop.is_set() or lost.is_set():
                raise Interrupted()
            if not self.limiter.wait_not_paused(self.stop):
                raise Interrupted()
            offset = (n - 1) * part_size
            length = min(part_size, row.size - offset)
            buffered = length <= self.budget.total
            data = None
            if buffered:
                if not self.budget.acquire(length, self.stop):
                    raise Interrupted()
            try:
                fd = os.open(path, os.O_RDONLY)
                try:
                    if buffered:
                        data = _pread_exact(fd, length, offset)
                        md5 = hashlib.md5(data).hexdigest()
                    else:  # part plus grosse que le budget mémoire : lue deux fois, en flux
                        m = hashlib.md5()
                        pos = 0
                        while pos < length:
                            b = os.pread(fd, min(READ_CHUNK, length - pos), offset + pos)
                            if not b:
                                raise SourceChanged("fichier source raccourci pendant la lecture")
                            m.update(b)
                            pos += len(b)
                        md5 = m.hexdigest()
                finally:
                    os.close(fd)
                if planned and planned.get(n, (None, None))[1] != md5:
                    raise SourceChanged(f"part {n} relue différemment pendant l'envoi : fichier modifié")

                def send():
                    if data is not None:
                        body = ThrottledReader(self.limiter, data=data, on_read=self.stats.add_sent)
                    else:
                        body = ThrottledReader(self.limiter, path=path, offset=offset, length=length,
                                               on_read=self.stats.add_sent)
                    try:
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
                raise TransferError(f"part {n} : ETag renvoyé ({etag}) différent du MD5 envoyé ({md5})")
            self.j.part_done(row.id, n, length, md5, etag)
            self.stats.file_progress(row.id, length)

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
        parts = self.j.done_parts(row.id)
        if sorted(parts) != list(range(1, n_parts + 1)):
            raise TransferError(f"parts manquantes avant assemblage : {n_parts - len(parts)}")
        md5_concat = b"".join(bytes.fromhex(parts[n][1]) for n in range(1, n_parts + 1))
        expected = f"{hashlib.md5(md5_concat).hexdigest()}-{n_parts}"
        try:
            resp = self._call(f"COMPLETE {row.key}", self.s3.complete_multipart_upload, Bucket=self.bucket,
                              Key=row.key, UploadId=upload.upload_id,
                              MultipartUpload={"Parts": [{"PartNumber": n, "ETag": f'"{parts[n][2]}"'}
                                                         for n in range(1, n_parts + 1)]})
            etag = _etag(resp.get("ETag"))
        except UploadLost:
            # La réponse d'un assemblage réussi a pu se perdre : on vérifie l'objet.
            head = self._head(row.key)
            meta = {k.lower(): v for k, v in ((head or {}).get("Metadata") or {}).items()}
            if head and head.get("ContentLength") == row.size and meta.get("mtime") == mtime_str(row.mtime_ns):
                etag = _etag(head.get("ETag"))
            else:
                raise
        self.j.drop_upload(row.id)
        if self.cfg.check_etag and "-" in etag and etag != expected:
            raise TransferError(f"ETag final ({etag}) différent de l'ETag attendu ({expected}) : objet incohérent")
        return sha256, etag

    # ------------------------------------------------------------------ vérification
    def _verify(self, row: J.FileRow, sha256: str | None) -> None:
        mode = self.cfg.verify
        if mode == "none":
            return
        head = self._head(row.key)
        if head is None:
            raise TransferError("vérification : objet introuvable après l'envoi")
        if head.get("ContentLength") != row.size:
            raise TransferError(f"vérification : taille {head.get('ContentLength')} sur S3, {row.size} attendue")
        if mode in ("sha256", "download"):
            meta = {k.lower(): v for k, v in (head.get("Metadata") or {}).items()}
            if meta.get("sha256") != sha256:
                raise TransferError("vérification : x-amz-meta-sha256 absent ou différent")
        if mode == "download":
            h = hashlib.sha256()
            resp = self._call(f"GET {row.key}", self.s3.get_object, Bucket=self.bucket, Key=row.key)
            body = resp["Body"]
            try:
                for chunk in iter(lambda: body.read(READ_CHUNK), b""):
                    if self.stop.is_set():
                        raise Interrupted()
                    h.update(chunk)
            finally:
                body.close()
            if h.hexdigest() != sha256:
                raise TransferError("vérification : le contenu relu sur S3 ne correspond pas au SHA-256 source")
