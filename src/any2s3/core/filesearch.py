"""Liste et recherche des fichiers d'une tâche, rapides même avec des dizaines de millions de fichiers.

Trois façons de répondre, selon la rareté de ce qui est cherché :
- parcours : lire les fichiers dans l'ordre demandé (index de tri) jusqu'à remplir la page ; immédiat sans
  filtre, ou quand beaucoup de fichiers correspondent ;
- sélection : trouver d'abord tous les fichiers qui correspondent (index de recherche, répertoire, statut
  peu nombreux), puis les trier ; immédiat quand il y en a peu ;
- tri partiel : beaucoup de fichiers, mais groupés loin du début de la liste (un répertoire copié il y a
  longtemps) : même recherche, où SQLite ne garde que les premiers.
Au-delà du temps accordé, la réponse est rendue telle quelle et marquée incomplète (`partial`), jamais fausse
en silence.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field

from . import searchindex

SELECT_MAX = 50_000        # au-delà : parcours ou tri partiel
QUICK, SECOND = 0.1, 1.0   # secondes laissées au parcours, avant puis après la sélection (None : sauté)
FINISHED = ("done", "skipped", "failed")
ORDERS = ("recent", "path", "size", "id")
_KEY = {"recent": lambda r: (r[2] is not None, r[2] or 0.0, r[0]), "size": lambda r: (r[1], r[0]),
        "path": lambda r: r[3], "id": lambda r: r[0]}


@dataclass
class Query:
    statuses: tuple[str, ...] | None = None
    text: str = ""
    folder: bytes = b""            # répertoire, sans « / » final
    since: float | None = None     # heure de fin de copie
    until: float | None = None
    order: str = "recent"
    limit: int = 100
    after: int | None = None       # id du dernier fichier déjà affiché


@dataclass
class Result:
    rows: list[dict] = field(default_factory=list)
    more: bool = False
    partial: bool = False          # temps écoulé avant d'avoir tout vu
    found: int | None = None       # nombre exact de fichiers trouvés, s'il est connu


class _Clock:
    """Arrête une requête SQLite au bout du temps accordé."""

    def __init__(self, db: sqlite3.Connection, budget: float | None):
        self.db = db
        self.end = None if budget is None else time.monotonic() + budget

    def limit(self, seconds: float | None = None) -> None:
        end = self.end
        if seconds is not None:
            end = min(end or float("inf"), time.monotonic() + seconds)
        self.db.set_progress_handler(None if end is None else (lambda: int(time.monotonic() > end)), 5000)

    def off(self) -> None:
        self.db.set_progress_handler(None, 0)


def _interrupted(exc: sqlite3.OperationalError) -> bool:
    return "interrupt" in str(exc)


def _filters(q: Query, *, statuses: bool = True) -> tuple[str, list]:
    where, params = [], []
    if statuses and q.statuses:
        where.append(f"+f.status IN ({','.join('?' * len(q.statuses))})")
        params += q.statuses
    if q.folder:
        where.append("f.relpath>=? AND f.relpath<?")
        params += [q.folder + b"/", q.folder + b"0"]     # « 0 » suit « / »
    if q.since is not None:
        where.append("f.finished>=?")
        params.append(q.since)
    if q.until is not None:
        where.append("f.finished<=?")
        params.append(q.until)
    if q.text:
        esc = q.text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        where.append("CAST(f.relpath AS TEXT) LIKE ? ESCAPE '\\'")
        params.append(f"%{esc}%")
    return "".join(" AND " + w for w in where), params


def search(journal, q: Query, *, budget: float | None = 10.0, index: bool = True) -> Result:
    """`journal` : suivi ouvert (lecture seule pour l'interface). budget=None : sans limite de temps."""
    with journal._lock:
        db = journal._db
        clock = _Clock(db, budget)
        try:
            return _search(journal, db, q, clock, index)
        finally:
            clock.off()


def batches(journal, q: Query, size: int = 5000):
    """Tous les fichiers qui correspondent, dans l'ordre du suivi, par lots (export)."""
    q = Query(**{**q.__dict__, "order": "id", "after": None, "limit": SELECT_MAX})
    first = search(journal, q, budget=20.0)
    if not first.more and not first.partial:      # peu de fichiers : trouvés par l'index
        for i in range(0, len(first.rows), size):
            yield first.rows[i:i + size]
        return
    if (q.since is not None or q.until is not None) and not journal.has_times:
        return
    cond, params = _filters(q)
    last = 0
    while True:
        with journal._lock:
            got = [r[0] for r in journal._db.execute(
                f"SELECT f.id FROM files f NOT INDEXED WHERE f.id>?{cond} ORDER BY f.id LIMIT ?", (last, *params, size))]
            if not got:
                return
            res = _with_rows(journal, journal._db, _Clock(journal._db, None), Result(rows=got))
        yield res.rows
        last = got[-1]


def _search(journal, db, q: Query, clock: _Clock, index: bool) -> Result:
    after = None
    if q.after is not None:
        fin = "finished" if journal.has_times else "NULL"
        after = db.execute(f"SELECT id, size, {fin}, relpath FROM files WHERE id=?", (q.after,)).fetchone()
    if (q.since is not None or q.until is not None) and not journal.has_times:
        return Result(found=0)
    walkable = not journal.needs_upgrade
    if not walkable:
        return _legacy(journal, db, q, after, clock)
    counts = journal.counts()
    few = sum(counts.get(s, (0, 0))[0] for s in (q.statuses or counts)) <= SELECT_MAX
    dated = q.since is not None or q.until is not None
    filtered = bool(q.text or q.folder or (dated and q.order != "recent"))
    asked = sum(counts.get(s, (0, 0))[0] for s in (q.statuses or counts))
    # sans filtre l'index de tri donne la page directement, sauf pour un statut minoritaire trié autrement
    direct = not filtered and (q.order == "recent" or 2 * asked >= sum(n for n, _ in counts.values()))
    try:
        if direct:
            clock.limit()
            return _with_rows(journal, db, clock, _walk(db, q, after, counts))
        if not few and QUICK is not None:       # un essai bref suffit si beaucoup de fichiers correspondent
            clock.limit(QUICK)
            res = _walk(db, q, after, counts)
            if not res.partial or len(res.rows) >= q.limit:
                return _with_rows(journal, db, clock, res)
        with _Sources(journal, db, q, few, index) as src:
            clock.limit(None if clock.end is None else 0.4 * (clock.end - time.monotonic()))
            picked, complete, timeout = _pick(db, src)
            if complete:
                return _with_rows(journal, db, clock, _page(picked, q, after, False))
            if SECOND is not None:
                clock.limit(SECOND)
                res = _walk(db, q, after, counts)
                if not res.partial or len(res.rows) >= q.limit:
                    return _with_rows(journal, db, clock, res)
            clock.limit()
            res = _top(db, src, q, after)
        if res.partial:
            res = _page(picked, q, after, True)   # bien trié, mais parmi les seuls fichiers déjà trouvés
        return _with_rows(journal, db, clock, res)
    except sqlite3.OperationalError as exc:
        if not _interrupted(exc):
            raise
        return Result(partial=True)


def _order(q: Query, after, fin: str = "f.finished") -> tuple[str, str, list]:
    """Tri demandé en SQL, et condition pour ne garder que ce qui suit le dernier fichier affiché."""
    order = {"recent": f"{fin} IS NULL, {fin} DESC, f.id DESC", "size": "f.size DESC, f.id DESC", "path": "f.relpath",
             "id": "f.id"}[q.order]
    if after is None:
        return order, "", []
    fid, size, done, path = after
    cond, params = {"recent": ((f"({fin}<? OR ({fin}=? AND f.id<?) OR {fin} IS NULL)", [done, done, fid]) if done is not None
                               else (f"({fin} IS NULL AND f.id<?)", [fid])),
                    "size": ("(f.size<? OR (f.size=? AND f.id<?))", [size, size, fid]),
                    "path": ("+f.relpath>?", [path]), "id": ("f.id>?", [fid])}[q.order]
    return order, f" AND {cond}", params


def _legacy(journal, db, q: Query, after, clock: _Clock) -> Result:
    """Suivi d'avant la 0.12, pas encore converti : tri complet, comme avant (90 s au plus)."""
    order, page, more = _order(q, after, "f.finished" if journal.has_times else "NULL")
    cond, params = _filters(q)
    cond, params = cond + page, [*params, *more]
    if clock.end is not None:
        clock.end = time.monotonic() + 90
    clock.limit()
    got: list[tuple] = []
    late = _fill(db, f"SELECT f.id FROM files f WHERE 1{cond} ORDER BY {order} LIMIT ?", [*params, q.limit + 1], got)
    return _with_rows(journal, db, clock, Result(rows=[r[0] for r in got[:q.limit]], more=len(got) > q.limit, partial=late))


def _page(picked: list[tuple], q: Query, after, timeout: bool) -> Result:
    key = _KEY[q.order]
    down = q.order in ("recent", "size")
    picked.sort(key=key, reverse=down)
    rows = picked
    if after is not None:
        a = key(after)
        rows = [r for r in picked if (key(r) < a if down else key(r) > a)]
    return Result(rows=[r[0] for r in rows[:q.limit]], more=len(rows) > q.limit, partial=timeout,
                  found=None if timeout else len(picked))


def _with_rows(journal, db, clock: _Clock, res: Result) -> Result:
    """Remplace les numéros par les lignes complètes, dans le même ordre."""
    clock.off()
    times = "started, finished" if journal.has_times else "NULL, NULL"
    byid = {}
    for i in range(0, len(res.rows), 500):
        part = res.rows[i:i + 500]
        for r in db.execute("SELECT id, relpath, size, mtime_ns, key, status, sha256, attempts, error, "
                            f"{times} FROM files WHERE id IN ({','.join('?' * len(part))})", part):
            byid[r[0]] = {"id": r[0], "relpath": r[1], "size": r[2], "mtime_ns": r[3], "key": r[4], "status": r[5],
                          "sha256": r[6], "attempts": r[7], "error": r[8], "started": r[9], "finished": r[10]}
    res.rows = [byid[i] for i in res.rows if i in byid]
    return res


# ------------------------------------------------------------------ sélection
class _Sources:
    """Requêtes qui énumèrent les fichiers correspondants par le chemin le plus court."""

    def __init__(self, journal, db, q: Query, few: bool, index: bool):
        self.db = db
        self.attached = False
        cond, params = _filters(q)
        by_status = "files f INDEXED BY files_status WHERE f.status=?"
        self.parts: list[tuple[str, list]] = []      # (« table WHERE conditions », paramètres)
        if q.statuses and (few or not (q.text or q.folder or q.since is not None or q.until is not None)):
            self.parts = [(by_status + cond, [s, *params]) for s in q.statuses]
            return
        known = _attach(journal, db) if index and len(q.text) >= 3 and searchindex.supported() else 0
        if known:
            self.attached = True
            match = " AND ".join('"' + g.replace('"', '""') + '"' for g in _rarest(db, q.text))
            self.parts = [("idx.paths p CROSS JOIN files f ON f.id=p.rowid WHERE p.paths MATCH ?" + cond, [match, *params]),
                          ("files f WHERE f.id>?" + cond, [known, *params])]      # pas encore indexés
        elif q.since is not None or q.until is not None:
            self.parts = [("files f INDEXED BY files_recent WHERE f.status=?" + cond, [s, *params])
                          for s in (q.statuses or FINISHED)]
        elif q.folder:
            self.parts = [("files f INDEXED BY sqlite_autoindex_files_1 WHERE 1" + cond, params)]
        elif q.text:
            # tous les chemins, lus dans leur index (bien plus petit que la table)
            like, val = _filters(Query(text=q.text))
            self.parts = [("(SELECT id FROM files f INDEXED BY sqlite_autoindex_files_1 WHERE f.relpath>=x''" + like
                           + ") i CROSS JOIN files f ON f.id=i.id WHERE 1" + cond, [*val, *params])]
        else:
            self.parts = [("files f WHERE 1" + cond, params)]

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        if self.attached:
            self.db.set_progress_handler(None, 0)
            self.db.execute("DETACH idx")


def _pick(db, src: _Sources) -> tuple[list[tuple], bool, bool]:
    """(id, taille, fin, chemin) des fichiers qui correspondent : liste, complète ?, temps écoulé ?"""
    out: list[tuple] = []
    for sql, params in src.parts:
        if len(out) > SELECT_MAX:
            break
        if _fill(db, f"SELECT f.id, f.size, f.finished, f.relpath FROM {sql} LIMIT ?",
                 [*params, SELECT_MAX + 1 - len(out)], out):
            return out, False, True
    return out, len(out) <= SELECT_MAX, False


def _top(db, src: _Sources, q: Query, after) -> Result:
    """Les premiers dans l'ordre demandé, sans garder les autres en mémoire."""
    order, page, more = _order(q, after)
    got: list[tuple] = []
    for sql, params in src.parts:
        if _fill(db, f"SELECT f.id, f.size, f.finished, f.relpath FROM {sql}{page} ORDER BY {order} LIMIT ?",
                 [*params, *more, q.limit + 1], got):
            return Result(partial=True)
    got.sort(key=_KEY[q.order], reverse=q.order in ("recent", "size"))
    return Result(rows=[r[0] for r in got[:q.limit]], more=len(got) > q.limit)


def _attach(journal, db) -> int:
    """Branche l'index de recherche ; renvoie le dernier fichier indexé, 0 s'il n'y en a pas d'utilisable."""
    ident, known = searchindex.progress(journal.path)
    if not known or ident != journal.get_meta("journal_id") or known > journal.max_id():
        return 0
    try:
        db.execute("ATTACH ? AS idx", (f"file:{searchindex.index_path(journal.path)}?mode=ro",))
    except sqlite3.OperationalError:
        return 0
    return known


def _rarest(db, text: str, keep: int = 6) -> list[str]:
    g = searchindex.grams(text)
    if len(g) <= 2:
        return g
    low = [x.lower() for x in g]
    freq = dict(db.execute(f"SELECT gram, n FROM idx.freq WHERE gram IN ({','.join('?' * len(low))})", low))
    return [x for _, x in sorted(zip((freq.get(x, 0) for x in low), g), key=lambda t: t[0])][:keep]


# ------------------------------------------------------------------ parcours
def _walk(db, q: Query, after, counts: dict) -> Result:
    """Lit dans l'ordre demandé jusqu'à remplir la page (un fichier de plus dit s'il y a une suite)."""
    want = q.limit + 1
    got: list[tuple] = []
    try:
        if q.order == "recent":
            partial = _walk_recent(db, q, after, counts, want, got)
        else:
            col, idx, down = {"path": ("relpath", "sqlite_autoindex_files_1", False), "size": ("size", "files_size", True),
                              "id": ("id", None, False)}[q.order]
            cond, params = _filters(q)
            if after is not None:
                val = {"path": after[3], "size": after[1], "id": after[0]}[q.order]
                if q.order == "size":
                    cond, params = cond + " AND f.size<=? AND (f.size<? OR f.id<?)", [*params, val, val, after[0]]
                else:
                    cond, params = cond + f" AND f.{col}>?", [*params, val]
            if q.order == "path" and q.folder and after is not None:   # une seule borne basse, la plus utile
                cond, params = cond.replace("f.relpath>=? AND ", "", 1), params
                params.remove(q.folder + b"/")
            by = f"INDEXED BY {idx}" if idx else "NOT INDEXED"
            d = " DESC" if down else ""
            tie = ", f.id DESC" if q.order == "size" else ""
            partial = _fill(db, f"SELECT f.id FROM files f {by} WHERE 1{cond} "
                                f"ORDER BY f.{col}{d}{tie} LIMIT ?", [*params, want], got)
    except sqlite3.OperationalError as exc:
        if not _interrupted(exc):
            raise
        partial = True
    return Result(rows=[r[0] for r in got[:q.limit]], more=len(got) > q.limit, partial=partial and len(got) < want)


def _fill(db, sql: str, params: list, got: list) -> bool:
    """Ajoute les lignes au fur et à mesure ; True si le temps s'est écoulé avant la fin."""
    try:
        for row in db.execute(sql, params):
            got.append(row)
    except sqlite3.OperationalError as exc:
        if not _interrupted(exc):
            raise
        return True
    return False


def _walk_recent(db, q: Query, after, counts: dict, want: int, got: list) -> bool:
    """Dernières copies d'abord, puis les fichiers jamais traités (derniers inscrits d'abord). Statut par
    statut, du plus courant au plus rare : un statut n'est lu que jusqu'au plus ancien fichier déjà retenu."""
    cond, params = _filters(q, statuses=False)
    present = [s for s in (q.statuses or counts) if counts.get(s, (0, 0))[0]]
    present.sort(key=lambda s: -counts[s][0])
    partial = False
    if after is None or after[2] is not None:
        for s in present:
            c, p = cond, [s, *params]
            if after is not None:
                c += " AND f.finished<=? AND (f.finished<? OR f.id<?)"
                p += [after[2], after[2], after[0]]
            if len(got) >= want:
                c += " AND f.finished>=?"
                p.append(got[want - 1][1])
            part: list[tuple] = []
            late = _fill(db, "SELECT f.id, f.finished FROM files f INDEXED BY files_recent WHERE f.status=? AND "
                             f"f.finished IS NOT NULL{c} ORDER BY f.finished DESC, f.id DESC LIMIT ?", [*p, want], part)
            got[:] = sorted(got + part, key=lambda r: (r[1], r[0]), reverse=True)[:want]
            if late:
                return True
    if len(got) >= want or q.since is not None or q.until is not None:
        return partial
    never: list[tuple] = []
    for s in present:
        c, p = cond, [s, *params]
        if after is not None and after[2] is None:
            c += " AND f.id<?"
            p.append(after[0])
        late = _fill(db, "SELECT f.id, NULL FROM files f INDEXED BY files_recent WHERE f.status=? AND "
                         f"f.finished IS NULL{c} ORDER BY f.id DESC LIMIT ?", [*p, want - len(got)], never)
        if late:
            partial = True
            break
    got += sorted(never, key=lambda r: -r[0])[:want - len(got)]
    return partial
