"""Journal SQLite d'une tâche : l'état de chaque fichier et de chaque part envoyée.

C'est lui qui rend la copie reprenable après un plantage, un kill -9 ou une
coupure : tout ce qui est confirmé par S3 y est inscrit avant d'être compté.
"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

SCHEMA_VERSION = 4   # 2 : heures de début et de fin de copie ; 3 : historique des incidents ; 4 : totaux et index de tri

# Statuts d'un fichier
PENDING = "pending"          # à copier
IN_PROGRESS = "in_progress"  # copie commencée (reprise possible)
DONE = "done"                # copié et vérifié
SKIPPED = "skipped"          # déjà identique sur S3
FAILED = "failed"            # échec, sera retenté au prochain lancement
DEFERRED = "deferred"        # modifié trop récemment (min_age), retenté plus tard
VANISHED = "vanished"        # disparu de la source avant d'être copié
EXCLUDED = "excluded"        # non copiable (lien, fichier spécial, nom invalide...)

ACTIVE_STATUSES = (PENDING, IN_PROGRESS, FAILED, DEFERRED)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS files (
    id         INTEGER PRIMARY KEY,
    relpath    BLOB NOT NULL UNIQUE,
    size       INTEGER NOT NULL,
    mtime_ns   INTEGER NOT NULL,
    mode       INTEGER,
    uid        INTEGER,
    gid        INTEGER,
    key        TEXT,
    status     TEXT NOT NULL,
    sha256     TEXT,
    etag       TEXT,
    attempts   INTEGER NOT NULL DEFAULT 0,
    error      TEXT,
    scan_id    INTEGER NOT NULL,
    updated    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS files_status ON files(status);
CREATE TABLE IF NOT EXISTS uploads (
    file_id    INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
    upload_id  TEXT NOT NULL,
    part_size  INTEGER NOT NULL,
    size       INTEGER NOT NULL,
    mtime_ns   INTEGER NOT NULL,
    created    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY,
    file_id  INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    at       REAL NOT NULL,
    run_id   TEXT,
    kind     TEXT NOT NULL,
    code     TEXT,
    step     TEXT,
    message  TEXT
);
CREATE INDEX IF NOT EXISTS events_file ON events(file_id, id);
CREATE TABLE IF NOT EXISTS parts (
    file_id     INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    part_number INTEGER NOT NULL,
    size        INTEGER NOT NULL,
    md5         TEXT NOT NULL,
    etag        TEXT,
    PRIMARY KEY (file_id, part_number)
);
"""

SMALL = 200_000   # jusque-là, la conversion d'un ancien suivi prend moins d'une seconde : faite à l'ouverture

# Totaux par statut, exacts quelle que soit la façon dont une ligne change (même avec une version antérieure).
_TOTALS = [
    "CREATE TABLE IF NOT EXISTS totals (status TEXT PRIMARY KEY, files INTEGER NOT NULL, bytes INTEGER NOT NULL) WITHOUT ROWID",
    "DELETE FROM totals",
    "INSERT INTO totals SELECT status, COUNT(*), COALESCE(SUM(size),0) FROM files GROUP BY status",
    """CREATE TRIGGER IF NOT EXISTS totals_ins AFTER INSERT ON files BEGIN
         INSERT INTO totals VALUES(NEW.status, 1, NEW.size)
           ON CONFLICT(status) DO UPDATE SET files=files+1, bytes=bytes+excluded.bytes;
       END""",
    """CREATE TRIGGER IF NOT EXISTS totals_del AFTER DELETE ON files BEGIN
         UPDATE totals SET files=files-1, bytes=bytes-OLD.size WHERE status=OLD.status;
       END""",
    """CREATE TRIGGER IF NOT EXISTS totals_upd AFTER UPDATE OF status, size ON files
         WHEN OLD.status<>NEW.status OR OLD.size<>NEW.size BEGIN
         UPDATE totals SET files=files-1, bytes=bytes-OLD.size WHERE status=OLD.status;
         INSERT INTO totals VALUES(NEW.status, 1, NEW.size)
           ON CONFLICT(status) DO UPDATE SET files=files+1, bytes=bytes+excluded.bytes;
       END""",
]


@dataclass
class FileRow:
    id: int
    relpath: bytes
    size: int
    mtime_ns: int
    mode: int | None
    uid: int | None
    gid: int | None
    key: str | None
    status: str
    sha256: str | None
    etag: str | None
    attempts: int
    error: str | None


@dataclass
class UploadRow:
    upload_id: str
    part_size: int
    size: int
    mtime_ns: int


_FILE_COLS = "id, relpath, size, mtime_ns, mode, uid, gid, key, status, sha256, etag, attempts, error"


class Journal:
    """Accès thread-safe (une connexion, un verrou) ; WAL pour la robustesse."""

    def __init__(self, path: str | Path, *, readonly: bool = False):
        """readonly : lecture seule, sans rien écrire (état affiché pendant qu'une copie tourne)."""
        self.path = Path(path)
        self._lock = threading.RLock()
        self.run_id: str | None = None   # lancement en cours, noté dans l'historique des fichiers
        if readonly:
            self._db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False,
                                       isolation_level=None, timeout=60)
            self.has_times = self._has_times()
            self.features = self._features()
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None, timeout=60)
        # Passer en WAL ou créer le schéma demande un verrou exclusif bref ; SQLite peut répondre
        # « locked » sans attendre si une autre connexion l'ouvre au même instant : on réessaie.
        deadline = time.monotonic() + 60
        while True:
            try:
                self._db.execute("PRAGMA journal_mode=WAL")
                self._db.execute("PRAGMA synchronous=NORMAL")
                self._db.execute("PRAGMA foreign_keys=ON")
                self._db.executescript(_SCHEMA)
                self._migrate()
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or time.monotonic() > deadline:
                    raise
                time.sleep(0.1)

    def _has_times(self) -> bool:
        try:
            cols = {r[1] for r in self._db.execute("PRAGMA table_info(files)").fetchall()}
        except sqlite3.Error:
            return False
        return "finished" in cols

    def _migrate(self) -> None:
        if not self._has_times():
            self._db.execute("ALTER TABLE files ADD COLUMN started REAL")
            self._db.execute("ALTER TABLE files ADD COLUMN finished REAL")
        self.has_times = True
        if not self.get_meta("journal_id"):   # relie l'index de recherche à ce suivi-là
            self.set_meta("journal_id", uuid.uuid4().hex)
        self.set_meta("schema_version", str(SCHEMA_VERSION))
        self.features = self._features()
        if self.needs_upgrade and self.max_id() <= SMALL:
            self.upgrade()

    # --- conversion des suivis d'avant la 0.12 --------------------------------
    def _features(self) -> set[str]:
        """Totaux et index présents dans ce suivi."""
        try:
            names = {r[0] for r in self._db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','index')")}
        except sqlite3.Error:
            return set()
        return names & {"totals", "files_recent", "files_size"}

    @property
    def needs_upgrade(self) -> bool:
        return len(self.features) < 3

    def upgrade_bytes(self) -> int:
        """Place à prévoir sur le disque pour la conversion (index et journal d'écriture)."""
        return self.max_id() * 120

    def upgrade(self, should_stop: Callable[[], bool] | None = None) -> bool:
        """Ajoute les totaux et les index de tri. Étape par étape : interrompue, elle reprend où elle en
        était. Sur des dizaines de millions de fichiers elle dure plusieurs minutes, une seule fois."""
        steps = []
        if "totals" not in self.features:
            steps.append(_TOTALS)
        if "files_recent" not in self.features:
            steps.append(["CREATE INDEX IF NOT EXISTS files_recent ON files(status, finished)"])
        if "files_size" not in self.features:
            steps.append(["CREATE INDEX IF NOT EXISTS files_size ON files(size)"])
        steps.append(["DROP INDEX IF EXISTS files_finished"])   # remplacé par files_recent
        with self._lock:
            if should_stop:
                self._db.set_progress_handler(lambda: int(should_stop()), 100_000)
            try:
                for sql in steps:
                    self._db.execute("BEGIN IMMEDIATE")
                    try:
                        for q in sql:
                            self._db.execute(q)
                        self._db.execute("COMMIT")
                    except BaseException:
                        if self._db.in_transaction:
                            self._db.execute("ROLLBACK")
                        raise
                    self.features = self._features()
            except sqlite3.OperationalError as exc:
                if "interrupt" not in str(exc):
                    raise
                return False
            finally:
                self._db.set_progress_handler(None, 0)
        return True

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # --- méta ----------------------------------------------------------------
    def get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._db.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                             (key, value))

    # --- historique des incidents par fichier ---------------------------------
    EVENTS_PER_FILE = 100   # les plus anciens au-delà sont effacés (fichier qui échoue à chaque lancement)

    def add_event(self, fid: int, kind: str, message: str = "", *, code: str | None = None,
                  step: str | None = None) -> None:
        """Note un incident sur un fichier (échec, nouvel essai, remise en file, test de lecture…).
        Seuls les incidents sont notés, pas les copies réussies : la table reste petite même sur des
        millions de fichiers, et rien ne s'efface avec la rotation des journaux d'activité."""
        with self._lock:
            try:
                self._db.execute("INSERT INTO events(file_id, at, run_id, kind, code, step, message) "
                                 "VALUES(?,?,?,?,?,?,?)", (fid, time.time(), self.run_id, kind, code, step,
                                                           (message or "")[:2000]))
                self._db.execute("DELETE FROM events WHERE file_id=? AND id <= (SELECT id FROM events WHERE "
                                 "file_id=? ORDER BY id DESC LIMIT 1 OFFSET ?)", (fid, fid, self.EVENTS_PER_FILE))
            except sqlite3.OperationalError:
                pass   # journal en lecture seule ou d'une version sans historique

    def events(self, fid: int) -> list[dict]:
        with self._lock:
            try:
                rows = self._db.execute("SELECT at, run_id, kind, code, step, message FROM events WHERE file_id=? "
                                        "ORDER BY id", (fid,)).fetchall()
            except sqlite3.OperationalError:   # journal d'avant la 0.9 ouvert en lecture seule
                return []
        return [{"at": a, "run": r, "kind": k, "code": c, "step": st, "message": m} for a, r, k, c, st, m in rows]

    def del_meta(self, key: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM meta WHERE key=?", (key,))

    # --- scan ----------------------------------------------------------------
    def new_scan_id(self) -> int:
        current = int(self.get_meta("scan_id") or 0) + 1
        self.set_meta("scan_id", str(current))
        return current

    def upsert_scanned(self, scan_id: int, entries: list[tuple]) -> list[int]:
        """entries : (relpath, size, mtime_ns, mode, uid, gid, key, status, error).

        Un fichier déjà copié et inchangé garde son statut ; un fichier modifié repart
        en « pending » (et son upload multipart en cours est oublié).
        Renvoie les id des fichiers dont un upload multipart est devenu obsolète.
        """
        stale_uploads: list[int] = []
        now = time.time()
        with self._lock:
            cur = self._db.cursor()
            cur.execute("BEGIN")
            try:
                for relpath, size, mtime_ns, mode, uid, gid, key, status, error in entries:
                    row = cur.execute("SELECT id, size, mtime_ns, status, key, error FROM files WHERE relpath=?",
                                      (relpath,)).fetchone()
                    if row is None:
                        cur.execute(
                            "INSERT INTO files(relpath, size, mtime_ns, mode, uid, gid, key, status, error, scan_id, updated)"
                            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                            (relpath, size, mtime_ns, mode, uid, gid, key, status, error, scan_id, now))
                        continue
                    fid, old_size, old_mtime, old_status, old_key, old_error = row
                    changed = old_size != size or old_mtime != mtime_ns or old_key != key
                    if status in (EXCLUDED, DEFERRED):
                        new_status, new_error = status, error
                        if old_status == IN_PROGRESS:
                            stale_uploads.append(fid)
                    elif changed:
                        new_status, new_error = PENDING, None
                        if old_status == IN_PROGRESS:
                            stale_uploads.append(fid)
                    elif old_status in (EXCLUDED, DEFERRED, VANISHED):
                        new_status, new_error = PENDING, None
                    else:  # inchangé : on garde l'état (done, skipped, failed, in_progress...)
                        new_status, new_error = old_status, old_error
                    if not changed and new_status == old_status and new_error == old_error:
                        cur.execute("UPDATE files SET mode=?, uid=?, gid=?, scan_id=?, updated=? WHERE id=?",
                                    (mode, uid, gid, scan_id, now, fid))   # aucun index à réécrire
                        continue
                    cur.execute(
                        "UPDATE files SET size=?, mtime_ns=?, mode=?, uid=?, gid=?, key=?, status=?, error=?,"
                        " sha256=CASE WHEN ? THEN NULL ELSE sha256 END, scan_id=?, updated=? WHERE id=?",
                        (size, mtime_ns, mode, uid, gid, key, new_status, new_error,
                         int(changed), scan_id, now, fid))
                cur.execute("COMMIT")
            except BaseException:
                cur.execute("ROLLBACK")
                raise
        return stale_uploads

    def mark_unseen(self, scan_id: int) -> int:
        """Fichiers absents du dernier scan et pas encore copiés -> « vanished »."""
        with self._lock:
            cur = self._db.execute(
                f"UPDATE files SET status=?, updated=? WHERE scan_id<>? AND status IN ({','.join('?' * len(ACTIVE_STATUSES))})",
                (VANISHED, time.time(), scan_id, *ACTIVE_STATUSES))
            return cur.rowcount

    # --- fichiers -------------------------------------------------------------
    def files_to_copy(self, statuses: tuple[str, ...] = (IN_PROGRESS, PENDING, FAILED),
                      batch: int = 10000) -> Iterator[FileRow]:
        """Par lots (mémoire constante même avec des centaines de millions de fichiers).

        Les fichiers en cours passent d'abord (reprise des uploads entamés).
        """
        groups = [(IN_PROGRESS,)] if IN_PROGRESS in statuses else []
        rest = tuple(s for s in statuses if s != IN_PROGRESS)
        if rest:
            groups.append(rest)
        for group in groups:
            last = 0
            marks = ",".join("?" * len(group))
            while True:
                with self._lock:
                    rows = self._db.execute(
                        f"SELECT {_FILE_COLS} FROM files WHERE status IN ({marks}) AND id>? ORDER BY id LIMIT ?",
                        (*group, last, batch)).fetchall()
                if not rows:
                    break
                for r in rows:
                    yield FileRow(*r)
                last = rows[-1][0]

    def get_file(self, fid: int) -> FileRow:
        with self._lock:
            r = self._db.execute(f"SELECT {_FILE_COLS} FROM files WHERE id=?", (fid,)).fetchone()
        return FileRow(*r)

    def file_detail(self, fid: int) -> dict | None:
        """Tout ce que le suivi sait d'un fichier (fiche de l'interface)."""
        times = "started, finished" if self.has_times else "NULL, NULL"
        with self._lock:
            r = self._db.execute(f"SELECT {_FILE_COLS}, {times}, updated FROM files WHERE id=?", (fid,)).fetchone()
        if r is None:
            return None
        row = FileRow(*r[:13])
        return {"id": row.id, "relpath": row.relpath, "size": row.size, "mtime_ns": row.mtime_ns, "mode": row.mode,
                "uid": row.uid, "gid": row.gid, "key": row.key, "status": row.status, "sha256": row.sha256,
                "etag": row.etag, "attempts": row.attempts, "error": row.error, "started": r[13],
                "finished": r[14], "updated": r[15]}

    def set_status(self, fid: int, status: str, error: str | None = None, *, sha256: str | None = None,
                   etag: str | None = None, attempt: bool = False, started: float | None = None) -> None:
        """Statut d'un fichier ; une fin (copié, identique, échec) est horodatée."""
        now = time.time()
        finished = now if status in (DONE, SKIPPED, FAILED) else None
        with self._lock:
            self._db.execute(
                "UPDATE files SET status=?, error=?, sha256=COALESCE(?, sha256), etag=COALESCE(?, etag),"
                " attempts=attempts+?, updated=?, started=COALESCE(?, started), finished=? WHERE id=?",
                (status, error, sha256, etag, int(attempt), now, started, finished, fid))

    def set_sha256(self, fid: int, sha256: str) -> None:
        with self._lock:
            self._db.execute("UPDATE files SET sha256=? WHERE id=?", (sha256, fid))

    def reset_failed(self) -> int:
        with self._lock:
            return self._db.execute("UPDATE files SET status=?, error=NULL, attempts=0 WHERE status=?",
                                    (PENDING, FAILED)).rowcount

    def counts(self) -> dict[str, tuple[int, int]]:
        """statut -> (nombre de fichiers, octets). Immédiat : totaux tenus à jour par la base elle-même
        (déclencheurs) ; un suivi d'avant la 0.12, pas encore converti, est recompté."""
        with self._lock:
            if "totals" in self.features:
                return {s: (n, b) for s, n, b in self._db.execute("SELECT status, files, bytes FROM totals WHERE files>0")}
            rows = self._db.execute("SELECT status, COUNT(*), COALESCE(SUM(size),0) FROM files GROUP BY status").fetchall()
        return {s: (n, b) for s, n, b in rows}

    def failed_files(self, limit: int | None = None) -> list[FileRow]:
        q = f"SELECT {_FILE_COLS} FROM files WHERE status=? ORDER BY id"
        if limit:
            q += f" LIMIT {int(limit)}"
        with self._lock:
            return [FileRow(*r) for r in self._db.execute(q, (FAILED,)).fetchall()]

    def iter_files(self, statuses: tuple[str, ...] | None = None, batch: int = 10000) -> Iterator[FileRow]:
        """Tous les fichiers de ces statuts, dans l'ordre du suivi, par lots (mémoire constante)."""
        cond = f"status IN ({','.join('?' * len(statuses))}) AND " if statuses else ""
        last = 0
        while True:
            with self._lock:
                rows = self._db.execute(f"SELECT {_FILE_COLS} FROM files WHERE {cond}id>? ORDER BY id LIMIT ?",
                                        (*(statuses or ()), last, batch)).fetchall()
            if not rows:
                return
            for r in rows:
                yield FileRow(*r)
            last = rows[-1][0]

    def max_id(self) -> int:
        with self._lock:
            return self._db.execute("SELECT MAX(id) FROM files").fetchone()[0] or 0

    def list_files(self, statuses: tuple[str, ...] | None = None, *, search: str = "", order: str = "recent",
                   limit: int = 100, offset: int = 0) -> list[dict]:
        """Fichiers filtrés et triés, sans limite de temps (voir filesearch pour l'interface)."""
        from . import filesearch as fs

        res = fs.search(self, fs.Query(statuses=statuses, text=search, order=order, limit=int(limit) + int(offset)),
                        budget=None)
        return res.rows[int(offset):]

    # --- multipart ----------------------------------------------------------
    def get_upload(self, fid: int) -> UploadRow | None:
        with self._lock:
            r = self._db.execute("SELECT upload_id, part_size, size, mtime_ns FROM uploads WHERE file_id=?",
                                 (fid,)).fetchone()
        return UploadRow(*r) if r else None

    def start_upload(self, fid: int, upload_id: str, part_size: int, size: int, mtime_ns: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM parts WHERE file_id=? AND etag IS NOT NULL", (fid,))
            self._db.execute(
                "INSERT INTO uploads(file_id, upload_id, part_size, size, mtime_ns, created) VALUES(?,?,?,?,?,?)"
                " ON CONFLICT(file_id) DO UPDATE SET upload_id=excluded.upload_id, part_size=excluded.part_size,"
                " size=excluded.size, mtime_ns=excluded.mtime_ns, created=excluded.created",
                (fid, upload_id, part_size, size, mtime_ns, time.time()))

    def drop_upload(self, fid: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM uploads WHERE file_id=?", (fid,))
            self._db.execute("DELETE FROM parts WHERE file_id=?", (fid,))
            # version de l'objet source (source S3) notée au début de l'upload
            self._db.execute("DELETE FROM meta WHERE key=?", (f"srcver:{fid}",))

    def all_uploads(self) -> list[tuple[int, str, str | None]]:
        """(file_id, upload_id, key) de tous les uploads multipart encore ouverts."""
        with self._lock:
            return self._db.execute(
                "SELECT u.file_id, u.upload_id, f.key FROM uploads u JOIN files f ON f.id=u.file_id").fetchall()

    def set_planned_parts(self, fid: int, md5s: list[tuple[int, int, str]]) -> None:
        """Empreintes MD5 calculées à la pré-lecture : (numéro, taille, md5 hex)."""
        with self._lock:
            cur = self._db.cursor()
            cur.execute("BEGIN")
            cur.execute("DELETE FROM parts WHERE file_id=?", (fid,))
            cur.executemany("INSERT INTO parts(file_id, part_number, size, md5, etag) VALUES(?,?,?,?,NULL)",
                            [(fid, n, s, m) for n, s, m in md5s])
            cur.execute("COMMIT")

    def planned_parts(self, fid: int) -> dict[int, tuple[int, str]]:
        with self._lock:
            rows = self._db.execute("SELECT part_number, size, md5 FROM parts WHERE file_id=?", (fid,)).fetchall()
        return {n: (s, m) for n, s, m in rows}

    def part_done(self, fid: int, part_number: int, size: int, md5: str, etag: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO parts(file_id, part_number, size, md5, etag) VALUES(?,?,?,?,?)"
                " ON CONFLICT(file_id, part_number) DO UPDATE SET size=excluded.size, md5=excluded.md5, etag=excluded.etag",
                (fid, part_number, size, md5, etag))

    def done_parts(self, fid: int) -> dict[int, tuple[int, str, str]]:
        """numéro -> (taille, md5, etag) des parts confirmées par S3."""
        with self._lock:
            rows = self._db.execute(
                "SELECT part_number, size, md5, etag FROM parts WHERE file_id=? AND etag IS NOT NULL", (fid,)).fetchall()
        return {n: (s, m, e) for n, s, m, e in rows}
