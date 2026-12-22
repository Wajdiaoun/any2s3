"""Analyse du suivi d'une tâche : répartition par taille, type, répertoire, âge, et causes d'échec.

Tout est calculé par SQLite (pas de fonction Python par ligne) : le verrou de l'interpréteur est libre
pendant le calcul et une copie en cours n'est pas ralentie, même avec des millions de fichiers.
"""

from __future__ import annotations

import sqlite3
import time

from . import journal as J

KIB, MIB, GIB = 1024, 1024 ** 2, 1024 ** 3
# bornes hautes (exclues) des classes de taille ; la dernière classe est ouverte
SIZE_EDGES = (64 * KIB, MIB, 16 * MIB, 128 * MIB, GIB, 10 * GIB, 100 * GIB)

COPIED = f"('{J.DONE}','{J.SKIPPED}')"
TODO = f"('{J.PENDING}','{J.IN_PROGRESS}')"
# les éléments non copiables ou disparus ne font pas partie du volume à migrer
SCOPE = f"status NOT IN ('{J.EXCLUDED}','{J.VANISHED}')"

_AGG = (f"COUNT(*), COALESCE(SUM(size),0),"
        f" COALESCE(SUM(status IN {COPIED}),0), COALESCE(SUM(CASE WHEN status IN {COPIED} THEN size END),0),"
        f" COALESCE(SUM(status='{J.FAILED}'),0), COALESCE(SUM(CASE WHEN status='{J.FAILED}' THEN size END),0)")


def _agg(r) -> dict:
    return {"files": r[0], "bytes": r[1], "copied_files": r[2], "copied_bytes": r[3],
            "failed_files": r[4], "failed_bytes": r[5]}


# premier niveau de l'arborescence (vide : fichier à la racine)
_TOP = "CASE WHEN instr(relpath, x'2F') > 0 THEN substr(relpath, 1, instr(relpath, x'2F') - 1) END"
# extension en minuscules : ce qui suit le dernier point du nom, sinon vide
_TXT = "CAST(relpath AS TEXT)"
_AFTER_DOT = f"replace({_TXT}, rtrim({_TXT}, replace({_TXT}, '.', '')), '')"
_EXT = (f"CASE WHEN instr({_TXT}, '.') = 0 OR instr({_AFTER_DOT}, '/') > 0 OR length({_AFTER_DOT}) NOT BETWEEN 1 AND 12"
        f" THEN '' ELSE lower({_AFTER_DOT}) END")


def compute(db_path, *, top: int = 12) -> dict:
    t0 = time.monotonic()
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30, isolation_level=None)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")   # toutes les répartitions portent sur le même instant : les totaux concordent
        cols = {r[1] for r in db.execute("PRAGMA table_info(files)")}
        times = "finished" in cols
        case = "CASE " + " ".join(f"WHEN size < {e} THEN {i}" for i, e in enumerate(SIZE_EDGES)) + \
               f" ELSE {len(SIZE_EDGES)} END"
        timed = (f"status='{J.DONE}' AND started IS NOT NULL AND finished > started" if times else "0")
        dur = "finished - started" if times else "0"
        out: dict = {"total": _agg(db.execute(f"SELECT {_AGG} FROM files WHERE {SCOPE}").fetchone())}

        sizes = {r[0]: r for r in db.execute(
            f"SELECT {case} AS c, {_AGG}, COALESCE(SUM(CASE WHEN {timed} THEN size END),0),"
            f" COALESCE(SUM(CASE WHEN {timed} THEN {dur} END),0), COALESCE(SUM({timed}),0) FROM files WHERE {SCOPE} GROUP BY c")}
        out["sizes"] = []
        for i in range(len(SIZE_EDGES) + 1):
            r = sizes.get(i)
            d = _agg(r[1:7]) if r else _agg((0,) * 6)
            d.update(low=SIZE_EDGES[i - 1] if i else 0, high=SIZE_EDGES[i] if i < len(SIZE_EDGES) else None,
                     avg_seconds=(r[8] / r[9]) if r and r[9] else None,
                     rate=(r[7] / r[8]) if r and r[8] > 0 else None)
            out["sizes"].append(d)

        for name, expr in (("dirs", _TOP), ("types", _EXT)):
            rows = db.execute(f"SELECT {expr} AS k, {_AGG}, COUNT(*) OVER () FROM files WHERE {SCOPE} GROUP BY k"
                              f" ORDER BY SUM(size) DESC, COUNT(*) DESC, k LIMIT ?", (top,)).fetchall()
            n = rows[0][7] if rows else 0
            items = [{"name": _name(r[0]), **_agg(r[1:7])} for r in rows]
            other = {k: out["total"][k] - sum(x[k] for x in items) for k in out["total"]}
            out[name] = {"items": items, "count": n, "other": other if n > len(items) else None}

        out["years"] = [{"year": r[0], **_agg(r[1:])} for r in db.execute(
            f"SELECT CAST(strftime('%Y', mtime_ns/1000000000, 'unixepoch', 'localtime') AS INTEGER) AS y, {_AGG}"
            f" FROM files WHERE {SCOPE} GROUP BY y ORDER BY y").fetchall() if r[0] is not None]
        out["failures"] = _failures(db)
        out["slowest"] = [{"id": r[0], "relpath": r[1], "size": r[2], "seconds": r[3]} for r in db.execute(
            f"SELECT id, relpath, size, {dur} FROM files WHERE {timed} ORDER BY {dur} DESC, id LIMIT 10")] if times else []
        db.execute("COMMIT")
        out["computed_at"] = time.time()
        out["seconds"] = round(time.monotonic() - t0, 3)
        return out
    finally:
        db.close()


def bottleneck(io: dict | None) -> dict | None:
    """Ce qui a limité la copie, d'après le temps passé par les fils : {cause, shares}. None si trop peu mesuré."""
    io = {k: max(0.0, float((io or {}).get(k) or 0)) for k in ("read", "send", "throttle", "memory", "control")}
    total = sum(io.values())
    if total < 1.0:
        return None
    shares = {k: v / total for k, v in io.items()}
    if shares["throttle"] >= 0.4:
        cause = "throttle"
    elif shares["memory"] >= 0.4:
        cause = "memory"
    else:
        cause = max(("read", "send", "control"), key=lambda k: shares[k])
        if shares[cause] < 0.4:
            cause = "balanced"
    return {"cause": cause, "shares": shares, "seconds": total}


def _name(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, bytes):
        from .keys import display_path
        return display_path(v)
    return v


def _failures(db) -> list[dict]:
    """Fichiers en échec groupés par code d'erreur (celui de leur dernier échec), avec un exemple."""
    try:
        rows = db.execute(
            f"SELECT (SELECT e.code FROM events e WHERE e.file_id=f.id AND e.kind='failed' ORDER BY e.id DESC LIMIT 1) AS c,"
            f" COUNT(*), COALESCE(SUM(f.size),0), MIN(f.id), f.error FROM files f WHERE f.status='{J.FAILED}'"
            f" GROUP BY c ORDER BY COUNT(*) DESC LIMIT 20").fetchall()
    except sqlite3.OperationalError:   # suivi d'avant la 0.9 : pas d'historique d'incidents
        rows = db.execute(f"SELECT NULL, COUNT(*), COALESCE(SUM(size),0), MIN(id), error FROM files"
                          f" WHERE status='{J.FAILED}' GROUP BY error ORDER BY COUNT(*) DESC LIMIT 20").fetchall()
    return [{"code": c, "files": n, "bytes": b, "example_id": i, "message": m} for c, n, b, i, m in rows if n]
