"""Sources d'une copie : ce qui est lu, et comment.

- FileSource : un répertoire de ce serveur (disque local, partage NFS ou SMB monté) ;
- S3Source : un bucket S3 (Scality, MinIO, Ceph, NetApp StorageGRID, Dell ECS, AWS…).

Le moteur ne manipule que cette interface : parcourir la source (scan), ouvrir un élément
pour le lire par morceaux (open), dire ce qui identifie une version de l'élément sur la
destination (identity_meta) et vérifier que la source répond (health). La reprise, l'intégrité,
le planning et la surveillance des coupures sont ainsi les mêmes pour toutes les sources.
"""

from __future__ import annotations

from any2s3.i18n import tr

import errno
import hashlib
import logging
import os
import random
import threading
import time
from datetime import datetime

from botocore.exceptions import ClientError

from ..profiles.model import Profile
from ..secrets import SecretStore
from . import journal as J
from .fsmeta import birth_time_ns
from .health import SourceHealth, is_suspect, s3_check
from .keys import Excluder, KeyError_, relpath_to_key
from .scanner import CONFIG_DIRS, ScanStats, SourceUnavailable, check_source_path, scan as scan_files
from .transfer import READ_CHUNK, Interrupted, Requeued, SourceChanged, describe, is_retriable, mtime_str

log = logging.getLogger(__name__)

# métadonnées posées par any2s3 sur la destination, recalculées à chaque copie (jamais recopiées
# depuis une source S3 qui serait elle-même une copie faite par any2s3)
OWN_META = ("sha256", "src-lastmodified", "src-etag")

# classes de stockage d'archive : l'objet doit être restauré avant de pouvoir être lu
ARCHIVE_CLASSES = ("GLACIER", "DEEP_ARCHIVE")


class SourceIOError(OSError):
    """Lecture impossible sur une source distante (S3). Hérite d'OSError : le moteur la traite comme
    une erreur de lecture de la source (fichier en échec, ou coupure de la source si elle ne répond plus)."""


# ====================================================================== fichiers
class FileHandle:
    """Un fichier ouvert pour la copie. Les lectures (pread) peuvent venir de plusieurs fils."""

    version: str | None = None
    content_type: str | None = None

    def __init__(self, path: bytes, row: J.FileRow):
        self.path = path
        self.row = row
        st = os.stat(path)
        if st.st_size != row.size or st.st_mtime_ns != row.mtime_ns:
            raise SourceChanged(tr('fichier modifié depuis le scan : sera recopié au prochain passage'))
        self.st = st
        self._fd: int | None = None
        self._lock = threading.Lock()

    def _fileno(self) -> int:
        with self._lock:
            if self._fd is None:
                self._fd = os.open(self.path, os.O_RDONLY)
            return self._fd

    def pread(self, size: int, offset: int) -> bytes:
        return os.pread(self._fileno(), size, offset)

    def read_exact(self, length: int, offset: int) -> bytearray:
        """Exactement `length` octets dans un seul buffer (pas de copie intermédiaire)."""
        buf = bytearray(length)
        view = memoryview(buf)
        fd = self._fileno()
        got = 0
        try:
            while got < length:
                n = os.preadv(fd, [view[got:got + READ_CHUNK]], offset + got)
                if n == 0:
                    raise SourceChanged(tr('fichier source raccourci pendant la lecture'))
                got += n
        finally:
            view.release()
        return buf

    def metadata(self, preserve: bool) -> dict:
        """Dates et droits d'origine. S3 date l'objet du jour de son envoi (Last-Modified) : la date de
        modification d'origine est gardée en x-amz-meta-mtime (secondes depuis 1970, format de rclone)."""
        row = self.row
        meta = {"mtime": mtime_str(row.mtime_ns)}
        if preserve:
            if row.uid is not None:
                meta["uid"] = str(row.uid)
            if row.gid is not None:
                meta["gid"] = str(row.gid)
            if row.mode is not None:
                meta["mode"] = oct(row.mode & 0o7777)
            meta["atime"] = mtime_str(self.st.st_atime_ns)
            meta["ctime"] = mtime_str(self.st.st_ctime_ns)
            btime = birth_time_ns(self.path)
            if btime:
                meta["btime"] = mtime_str(btime)
        return meta

    def check_unchanged(self) -> None:
        st = os.stat(self.path)
        if st.st_size != self.row.size or st.st_mtime_ns != self.row.mtime_ns:
            raise SourceChanged(tr('fichier modifié pendant la copie : sera recopié au prochain passage'))

    def close(self) -> None:
        with self._lock:
            if self._fd is not None:
                os.close(self._fd)
                self._fd = None


class FileSource:
    kind = "files"

    def __init__(self, path: str, *, follow_symlinks: bool = False, protected: tuple[str, ...] = ()):
        self.path = path
        self.protected = protected
        self.root = os.fsencode(os.path.abspath(path))
        self.follow_symlinks = follow_symlinks
        self.health = SourceHealth(path)
        self.label = path

    def prepare(self) -> None:
        pass

    def check_allowed(self) -> None:
        """Lève ForbiddenSource si la source est un répertoire d'any2s3 (à appeler quand elle répond)."""
        check_source_path(self.path, self.protected)

    def open(self, row: J.FileRow, path: bytes | None = None) -> FileHandle:
        return FileHandle(path or os.path.join(self.root, row.relpath), row)

    @staticmethod
    def identity_meta(row: J.FileRow) -> dict:
        """Ce qui, sur la destination, prouve qu'un objet est la copie de cette version du fichier."""
        return {"mtime": mtime_str(row.mtime_ns)}

    @staticmethod
    def is_suspect(exc: BaseException) -> bool:
        return is_suspect(exc)

    def scan(self, jrnl: J.Journal, **kw):
        return scan_files(self.path, jrnl, follow_symlinks=self.follow_symlinks, protected=self.protected, **kw)


# ====================================================================== S3
def lastmod_ns(dt: datetime) -> int:
    """Last-Modified en nanosecondes, à la seconde : la liste donne des millisecondes, HEAD des secondes."""
    return int(dt.timestamp()) * 1_000_000_000


def version_ns(dt: datetime, etag: str | None) -> int:
    """Version d'un objet source, rangée dans le champ « date » du journal : la seconde de Last-Modified,
    et une empreinte de l'ETag dans les nanosecondes (inutilisées, S3 ne datant qu'à la seconde).
    Un objet réécrit dans la même seconde avec la même taille est ainsi reconnu comme modifié."""
    tag = (etag or "").strip('"')
    frac = int(hashlib.md5(tag.encode()).hexdigest()[:8], 16) % 1_000_000_000 if tag else 0
    return lastmod_ns(dt) + frac


def seconds_ns(ns: int) -> int:
    return ns - ns % 1_000_000_000


def _code(exc: BaseException) -> str:
    if isinstance(exc, ClientError):
        return str(exc.response.get("Error", {}).get("Code", ""))
    return ""


def _status(exc: BaseException) -> int:
    if isinstance(exc, ClientError):
        return int(exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") or 0)
    return 0


def _excluded(excl: Excluder, rel_txt: str) -> bool:
    """Comme pour des fichiers : un motif qui vise un « dossier » (.snapshot) exclut tout son contenu."""
    parts = rel_txt.split("/")
    for i in range(len(parts)):
        if excl.excluded("/".join(parts[:i + 1]), parts[i]):
            return True
    return False


class S3Handle:
    """Un objet de la source S3 ouvert pour la copie.

    Chaque lecture est un GET par plage d'octets avec If-Match sur l'ETag relevé à l'ouverture :
    un objet remplacé pendant la copie est détecté (412) et n'est jamais marqué comme copié.
    """

    ATTEMPTS = 4

    def __init__(self, src: "S3Source", row: J.FileRow):
        self.src = src
        self.row = row
        self.key = src.prefix + row.relpath.decode("utf-8")
        head = self._head()
        if not self._same(head):
            raise SourceChanged(tr('objet source modifié depuis le scan : sera recopié au prochain passage'))
        self.version = (head.get("ETag") or "").strip('"')
        self.meta = {k.lower(): v for k, v in (head.get("Metadata") or {}).items()}
        self.content_type = head.get("ContentType")

    def _same(self, head: dict) -> bool:
        lm = head.get("LastModified")
        return head.get("ContentLength") == self.row.size and \
            (lm is None or version_ns(lm, head.get("ETag")) == self.row.mtime_ns)

    # erreurs : une seule fonction pour les traduire, utilisée partout
    def _fail(self, exc: BaseException, what: str):
        code, status = _code(exc), _status(exc)
        if code in ("PreconditionFailed", "InvalidRange") or status in (412, 416):
            raise SourceChanged(tr('objet source remplacé pendant la copie : sera recopié au prochain passage')) from exc
        if code in ("NoSuchKey", "NotFound", "404") or status == 404:
            raise SourceIOError(errno.ENOENT, tr('objet source introuvable (supprimé depuis le scan ?) : {self_key}', self_key=self.key)) from exc
        if code in ("AccessDenied", "403") or status == 403:
            raise SourceIOError(errno.EACCES, tr('source S3, {what} refusé : {describe}', what=what, describe=describe(exc))) from exc
        if code == "InvalidObjectState":
            raise SourceIOError(errno.EIO, tr('objet archivé (GLACIER) : à restaurer avant de pouvoir le copier')) from exc
        raise SourceIOError(errno.EIO, f"source S3, {what} : {describe(exc)}") from exc

    def _retrying(self, what: str, fn):
        for attempt in range(self.ATTEMPTS):
            try:
                return fn()
            except SourceChanged:
                raise
            except Exception as exc:  # noqa: BLE001
                if is_retriable(exc) and self.src.in_outage():
                    # coupure déjà constatée : l'objet retourne dans la file, sans épuiser ses essais
                    raise Requeued() from exc
                if not is_retriable(exc) or attempt == self.ATTEMPTS - 1:
                    self._fail(exc, what)
                if self.src.stop.wait(min(8.0, 0.5 * 2 ** attempt) * (0.5 + random.random() / 2)):
                    raise Interrupted() from exc
        raise AssertionError("inaccessible")

    def _head(self) -> dict:
        return self._retrying(tr('lecture des informations'), lambda: self.src.client().head_object(
            Bucket=self.src.bucket, Key=self.key))

    def pread(self, size: int, offset: int) -> bytes:
        if size <= 0:
            return b""

        def get():
            resp = self.src.client().get_object(Bucket=self.src.bucket, Key=self.key, IfMatch=f'"{self.version}"',
                                                Range=f"bytes={offset}-{offset + size - 1}")
            body = resp["Body"]
            try:
                data = body.read()
            finally:
                body.close()
            if len(data) != size:
                # flux coupé en route (le serveur a fermé la connexion) : relu au prochain essai
                raise ConnectionError(tr('lecture incomplète ({len}/{size} octets)', len=len(data), size=size))
            return data

        return self._retrying("lecture", get)

    def read_exact(self, length: int, offset: int) -> bytearray:
        out = bytearray()
        pos = 0
        while pos < length:
            n = min(4 * READ_CHUNK, length - pos)
            out += self.pread(n, offset + pos)
            pos += n
        return out

    def metadata(self, preserve: bool) -> dict:
        """Métadonnées de la copie : celles de l'objet source (avec preserve_metadata), sa date d'origine,
        et sa version (Last-Modified, ETag) pour reconnaître une copie à jour au lancement suivant."""
        meta: dict = {}
        if preserve:
            meta.update({k: v for k, v in self.meta.items() if k not in OWN_META})
        # date d'origine : celle que l'objet source porte déjà (copié par rclone ou any2s3 depuis un
        # disque), sinon sa date sur le S3 source
        meta["mtime"] = self.meta.get("mtime") or mtime_str(seconds_ns(self.row.mtime_ns))
        meta["src-lastmodified"] = mtime_str(self.row.mtime_ns)   # date et empreinte de l'ETag (version_ns)
        if self.version:
            meta["src-etag"] = self.version
        return meta

    def check_unchanged(self) -> None:
        head = self._head()
        if not self._same(head) or (head.get("ETag") or "").strip('"') != self.version:
            raise SourceChanged(tr('objet source modifié pendant la copie : sera recopié au prochain passage'))

    def close(self) -> None:
        pass


class S3Health:
    """Même interface que SourceHealth : le bucket source répond-il ?"""

    def __init__(self, src: "S3Source"):
        self.src = src
        self.expected = None
        self._cache: tuple[float, bool, str] | None = None
        self._lock = threading.Lock()

    def current_fs(self):
        return None

    def check(self, max_age: float = 3.0) -> tuple[bool, str]:
        with self._lock:
            now = time.monotonic()
            if self._cache and now - self._cache[0] < max_age:
                return self._cache[1], self._cache[2]
            try:
                ok, reason = s3_check(self.src.health_client(), self.src.bucket, self.src.prefix)
            except Exception as exc:  # noqa: BLE001  (identifiants illisibles…)
                ok, reason = False, describe(exc)
            if not ok:
                reason = tr('le S3 source ({self_src_where}) ne répond pas : {reason}', self_src_where=self.src.where, reason=reason)
            self._cache = (time.monotonic(), ok, reason)
            return ok, reason


class S3Source:
    kind = "s3"

    def __init__(self, profile: Profile, store: SecretStore, *, max_connections: int = 32):
        from .s3client import make_client

        self._make_client = make_client
        self.profile, self.store = profile, store
        self.loc = profile.source.s3
        assert self.loc is not None
        self.bucket, self.prefix = self.loc.bucket, self.loc.prefix
        self.where = self.loc.endpoint or f"AWS {self.loc.region}"
        self.label = self.loc.url
        self.max_connections = max_connections
        self._client = None
        self._health_client = None
        self._lock = threading.Lock()
        self.health = S3Health(self)
        # renseignés par la tâche : coupure en cours, arrêt demandé
        self.in_outage = lambda: False
        self.stop = threading.Event()

    def client(self):
        with self._lock:
            if self._client is None:
                self._client = self._make_client(self.profile, self.store, location=self.loc,
                                                 max_connections=self.max_connections)
            return self._client

    def health_client(self):
        with self._lock:
            if self._health_client is None:
                self._health_client = self._make_client(self.profile, self.store, location=self.loc, max_connections=2,
                                                        connect_timeout=5, read_timeout=15, max_attempts=1)
            return self._health_client

    def check_allowed(self) -> None:
        pass

    def prepare(self) -> None:
        self.client()   # identifiants et proxy de la source validés avant le scan

    def open(self, row: J.FileRow, path: bytes | None = None) -> S3Handle:
        return S3Handle(self, row)

    @staticmethod
    def identity_meta(row: J.FileRow) -> dict:
        return {"src-lastmodified": mtime_str(row.mtime_ns)}

    @staticmethod
    def is_suspect(exc: BaseException) -> bool:
        return isinstance(exc, SourceIOError) and exc.errno != errno.EACCES

    # ------------------------------------------------------------------ scan
    def _list_page(self, token: str | None, stop: threading.Event) -> dict:
        kwargs = {"Bucket": self.bucket, "Prefix": self.prefix, "MaxKeys": 1000}
        if token:
            kwargs["ContinuationToken"] = token
        for attempt in range(4):
            try:
                return self.client().list_objects_v2(**kwargs)
            except Exception as exc:  # noqa: BLE001
                code = _code(exc)
                if code == "NoSuchBucket":
                    raise FileNotFoundError(tr('bucket source introuvable : {self_bucket} ({self_where})', self_bucket=self.bucket, self_where=self.where)) from exc
                if code in ("AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch") or _status(exc) == 403:
                    raise PermissionError(tr('source S3 : liste du bucket {self_bucket} refusée ({describe}) ; vérifier les identifiants de la source et leurs droits (s3:ListBucket)', self_bucket=self.bucket, describe=describe(exc))) from exc
                if not is_retriable(exc):
                    raise RuntimeError(f"source S3 : {describe(exc)}") from exc
                if attempt == 3 or stop.wait(min(8.0, 2 ** attempt)):
                    raise SourceUnavailable(tr('le S3 source ({self_where}) ne répond pas : {describe}', self_where=self.where, describe=describe(exc))) from exc
        raise AssertionError("inaccessible")

    def scan(self, jrnl: J.Journal, *, prefix: str, exclude: list[str], min_age: float,
             stop: threading.Event | None = None, progress=None, thread_prefix: str = "", on_error=None,
             abort: threading.Event | None = None) -> tuple[ScanStats, list[int]]:
        """Liste le bucket source (ListObjectsV2, par pages de 1000) et met le journal à jour.
        Mêmes règles que pour des fichiers : exclusions, délai min_age, clés invalides signalées,
        rien n'est marqué disparu si la source paraît vide."""
        t0 = time.time()
        stop = stop or threading.Event()
        abort = abort or threading.Event()
        excl = Excluder(exclude)
        scan_id = jrnl.new_scan_id()
        stats = ScanStats()
        now = time.time()
        folders: set[str] = set()
        stale: list[int] = []
        token: str | None = None
        while True:
            if stop.is_set():
                raise InterruptedError(tr('scan interrompu'))
            if abort.is_set():
                raise SourceUnavailable(tr('le S3 source ({self_where}) ne répond plus', self_where=self.where))
            page = self._list_page(token, stop)
            batch: list[tuple] = []
            for o in page.get("Contents", []) or []:
                rel_txt = o["Key"][len(self.prefix):]
                size = int(o.get("Size") or 0)
                if not rel_txt or (rel_txt.endswith("/") and size == 0):
                    continue   # « dossier » créé par une console S3 : rien à copier
                parent, _, name = rel_txt.rpartition("/")
                if _excluded(excl, rel_txt):
                    continue
                folders.add(parent)
                rel = rel_txt.encode("utf-8")
                mtime_ns = version_ns(o["LastModified"], o.get("ETag"))
                if rel_txt.endswith("/"):
                    batch.append((rel, size, mtime_ns, None, None, None, None, J.EXCLUDED,
                                  tr('clé terminée par « / » avec un contenu : copie impossible sous ce nom')))
                    continue
                if o.get("StorageClass") in ARCHIVE_CLASSES:
                    batch.append((rel, size, mtime_ns, None, None, None, None, J.EXCLUDED,
                                  tr('objet archivé ({v}) : à restaurer avant de pouvoir le copier', v=o['StorageClass'])))
                    continue
                try:
                    key = relpath_to_key(rel, prefix)
                except KeyError_ as exc:
                    batch.append((rel, size, mtime_ns, None, None, None, None, J.EXCLUDED, str(exc)))
                    continue
                if min_age and (now - o["LastModified"].timestamp()) < min_age:
                    batch.append((rel, size, mtime_ns, None, None, None, key, J.DEFERRED, tr('modifié récemment (min_age)')))
                else:
                    batch.append((rel, size, mtime_ns, None, None, None, key, J.PENDING, None))
            if batch:
                stale += jrnl.upsert_scanned(scan_id, batch)
                for e in batch:
                    if e[7] == J.EXCLUDED:
                        stats.excluded += 1
                    elif e[7] == J.DEFERRED:
                        stats.deferred += 1
                    else:
                        stats.files += 1
                        stats.bytes += e[1]
                stats.current = self.prefix + (batch[-1][0].decode("utf-8").rpartition("/")[0])
            stats.dirs = len(folders)
            stats.seconds = time.time() - t0
            if progress:
                progress(stats)
            if not page.get("IsTruncated"):
                break
            token = page.get("NextContinuationToken")
            if not token:
                break
        found = stats.files + stats.excluded + stats.deferred
        if found == 0 and sum(n for n, _ in jrnl.counts().values()) > 0:
            log.warning(tr("bucket source vide alors que %d objet(s) étaient connus : rien n'est marqué comme disparu"),
                        sum(n for n, _ in jrnl.counts().values()))
        else:
            jrnl.mark_unseen(scan_id)
        stats.seconds = time.time() - t0
        return stats, stale


def internal_dirs(store: SecretStore) -> tuple[str, ...]:
    """Répertoires d'any2s3 (état, secrets, réglages) : jamais une source de copie."""
    return (str(store.dir), *CONFIG_DIRS)


def make_source(profile: Profile, store: SecretStore, *, max_connections: int = 32):
    src = profile.source
    if src.type == "s3":
        return S3Source(profile, store, max_connections=max_connections)
    return FileSource(src.path, follow_symlinks=src.follow_symlinks, protected=internal_dirs(store))  # type: ignore[arg-type]
