"""Index de recherche des chemins : retrouver un morceau de nom parmi des millions de fichiers sans tout relire.

Un fichier à part (search.db, à côté du suivi) : le construire ne bloque jamais la copie, qui écrit dans le
suivi, et il peut être effacé sans rien perdre. Il contient les suites de trois caractères de chaque chemin
(SQLite FTS5, « trigram », sans le texte) ; un résultat est toujours vérifié dans le suivi. Le chemin d'un
fichier du suivi ne change jamais et les numéros ne font que croître : il suffit d'ajouter les nouveaux.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
import time
from functools import lru_cache
from pathlib import Path

from any2s3.i18n import tr

log = logging.getLogger(__name__)

MIN_FILES = 100_000        # en dessous, lire tous les chemins est déjà immédiat
BATCH = 20_000
BYTES_PER_FILE = 200       # avant toute mesure ; large : de 60 à 150 octets selon la longueur des chemins
MARGIN = 1 << 30           # place toujours laissée libre : un disque plein arrêterait la copie
VERSION = "1"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS info (key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS freq (gram TEXT PRIMARY KEY, n INTEGER NOT NULL) WITHOUT ROWID;
CREATE VIRTUAL TABLE IF NOT EXISTS paths USING fts5(p, content='', columnsize=0, detail=none, tokenize='trigram');
"""


@lru_cache(maxsize=1)
def supported() -> bool:
    """SQLite 3.34 ou plus récent, avec FTS5 (c'est le cas de RHEL 9)."""
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE VIRTUAL TABLE t USING fts5(p, content='', columnsize=0, detail=none, tokenize='trigram')")
        return True
    except sqlite3.Error:
        return False
    finally:
        db.close()


def index_path(journal_path: Path) -> Path:
    return Path(journal_path).with_name("search.db")


def remove(journal_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        Path(str(index_path(journal_path)) + suffix).unlink(missing_ok=True)


def size(journal_path: Path) -> int:
    total = 0
    for suffix in ("", "-wal"):
        try:
            total += Path(str(index_path(journal_path)) + suffix).stat().st_size
        except OSError:
            pass
    return total


def grams(text: str) -> list[str]:
    return list(dict.fromkeys(text[i:i + 3] for i in range(len(text) - 2)))


def _journal_state(db: sqlite3.Connection, schema: str) -> tuple[str | None, int]:
    row = db.execute(f"SELECT value FROM {schema}.meta WHERE key='journal_id'").fetchone()
    return (row[0] if row else None), db.execute(f"SELECT MAX(id) FROM {schema}.files").fetchone()[0] or 0


def progress(journal_path: Path) -> tuple[str | None, int]:
    """(suivi indexé, dernier fichier indexé) ; (None, 0) sans index utilisable."""
    p = index_path(journal_path)
    if not p.exists():
        return None, 0
    try:
        db = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
        try:
            info = dict(db.execute("SELECT key, value FROM info"))
        finally:
            db.close()
    except sqlite3.Error:
        return None, 0
    return (info.get("journal_id"), int(info.get("max_id") or 0)) if info.get("version") == VERSION else (None, 0)


def check(journal_path: Path) -> None:
    """Avant un lancement : efface l'index s'il ne correspond plus au suivi (suivi réinitialisé, restauré, ou
    dernières écritures perdues dans une coupure de courant)."""
    if not index_path(journal_path).exists():
        return
    try:
        db = sqlite3.connect(f"file:{journal_path}?mode=ro", uri=True, timeout=10)
        try:
            jid, last = _journal_state(db, "main")
        finally:
            db.close()
    except sqlite3.Error:
        remove(journal_path)
        return
    ident, done = progress(journal_path)
    if ident != jid or done > last:
        remove(journal_path)


def enough_space(journal_path: Path, files: int, done: int) -> bool:
    used = size(journal_path)
    each = max(60.0, 1.5 * used / done) if done > MIN_FILES else BYTES_PER_FILE
    return shutil.disk_usage(Path(journal_path).parent).free > (files - done) * each + MARGIN


class Builder:
    """Construction par petits lots ; interrompue, elle reprend au dernier lot écrit."""

    def __init__(self, journal_path: Path):
        self.journal_path = Path(journal_path)
        self.db = sqlite3.connect(str(index_path(journal_path)), isolation_level=None, timeout=30, uri=True)
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            self.db.execute("PRAGMA cache_size=-32768")
            self.db.executescript(_SCHEMA)
            self.db.execute("ATTACH ? AS j", (f"file:{self.journal_path}?mode=ro",))
            info = dict(self.db.execute("SELECT key, value FROM info"))
            self.journal_id, self.last = _journal_state(self.db, "j")
            self.done = int(info.get("max_id") or 0)
            if not info:
                self.db.executemany("INSERT INTO info VALUES(?,?)",
                                    [("version", VERSION), ("journal_id", self.journal_id), ("max_id", "0")])
            elif info.get("version") != VERSION or info.get("journal_id") != self.journal_id or self.done > self.last:
                raise ValueError("index périmé")
        except BaseException:
            self.db.close()
            raise

    def step(self) -> bool:
        """Indexe un lot ; False quand tout est à jour."""
        self.last = _journal_state(self.db, "j")[1]
        if self.done >= self.last:
            return False
        end = min(self.done + BATCH, self.last)
        db = self.db
        db.execute("BEGIN")
        try:
            db.execute("INSERT INTO paths(rowid, p) SELECT id, CAST(relpath AS TEXT) FROM j.files WHERE id>? AND id<=?",
                       (self.done, end))
            # fréquence des suites de trois caractères, sur un échantillon : une recherche part des plus rares
            sample = db.execute("SELECT relpath FROM j.files WHERE id>? AND id<=? AND id%500=0", (self.done, end)).fetchall()
            counts: dict[str, int] = {}
            for (raw,) in sample:
                for g in grams(raw.decode("utf-8", "replace").lower()):
                    counts[g] = counts.get(g, 0) + 1
            db.executemany("INSERT INTO freq VALUES(?,?) ON CONFLICT(gram) DO UPDATE SET n=n+excluded.n", counts.items())
            db.execute("UPDATE info SET value=? WHERE key='max_id'", (str(end),))
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        self.done = end
        return end < self.last

    def close(self) -> None:
        try:
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        self.db.close()


def build(journal_path: Path, *, pause=lambda seconds: False) -> str:
    """Met l'index à jour. `pause(durée du lot)` attend entre deux lots et renvoie True pour s'arrêter là.
    Renvoie « ready », « stopped » ou « disk » (pas assez de place)."""
    try:
        b = Builder(journal_path)
    except (ValueError, sqlite3.DatabaseError) as exc:
        if isinstance(exc, sqlite3.OperationalError):
            raise
        log.info(tr("index de recherche reconstruit : il ne correspond plus au suivi (%s)"), exc)
        remove(journal_path)
        b = Builder(journal_path)
    try:
        while True:
            if not enough_space(journal_path, b.last, b.done):
                return "disk"
            t0 = time.monotonic()
            if not b.step():
                return "ready"
            if pause(time.monotonic() - t0):
                return "stopped"
    finally:
        b.close()
