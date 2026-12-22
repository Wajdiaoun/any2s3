"""Historique d'activité de toutes les tâches : volumes par tranche de 5 minutes et bilan de chaque
lancement, gardés bien après la rotation des journaux (tableaux de bord, rapports).

Base séparée (activity.db) : remettre une tâche à zéro ou effacer ses vieux journaux n'y touche pas.
Aucune erreur d'écriture ici ne doit gêner une copie : tout est protégé, au pire un point manque.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

SLOT = 300                 # largeur d'une tranche, en secondes
KEEP_DAYS = 400            # tranches gardées un peu plus d'un an ; les bilans, sans limite de durée

_SCHEMA = """
CREATE TABLE IF NOT EXISTS activity (
    t       INTEGER NOT NULL,
    job     TEXT NOT NULL,
    bytes   INTEGER NOT NULL DEFAULT 0,
    done    REAL NOT NULL DEFAULT 0,
    skipped REAL NOT NULL DEFAULT 0,
    busy    REAL NOT NULL DEFAULT 0,
    peak    REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (t, job)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS runs (
    job          TEXT NOT NULL,
    run_id       TEXT NOT NULL,
    started      REAL NOT NULL,
    finished     REAL NOT NULL,
    status       TEXT NOT NULL,
    files_done   INTEGER NOT NULL DEFAULT 0,
    files_skipped INTEGER NOT NULL DEFAULT 0,
    files_failed INTEGER NOT NULL DEFAULT 0,
    bytes_sent   INTEGER NOT NULL DEFAULT 0,
    copy_seconds REAL NOT NULL DEFAULT 0,
    scan_seconds REAL NOT NULL DEFAULT 0,
    avg_bps      REAL NOT NULL DEFAULT 0,
    peak_bps     REAL NOT NULL DEFAULT 0,
    outages      INTEGER NOT NULL DEFAULT 0,
    outage_seconds REAL NOT NULL DEFAULT 0,
    error        TEXT,
    PRIMARY KEY (job, run_id)
);
CREATE INDEX IF NOT EXISTS runs_finished ON runs(finished);
"""

_RUN_COLS = ("job", "run_id", "started", "finished", "status", "files_done", "files_skipped", "files_failed",
             "bytes_sent", "copy_seconds", "scan_seconds", "avg_bps", "peak_bps", "outages", "outage_seconds", "error")


def db_path(state_dir: str | Path) -> Path:
    return Path(state_dir) / "activity.db"


class ActivityStore:
    def __init__(self, state_dir: str | Path, *, timeout: float = 5.0):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(db_path(state_dir)), timeout=timeout, check_same_thread=False,
                                   isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def add(self, job: str, slots: dict[int, dict]) -> None:
        """Ajoute des quantités aux tranches (début de tranche -> bytes, done, skipped, busy, peak)."""
        rows = [(t, job, int(s["bytes"]), s["done"], s["skipped"], s["busy"], s["peak"]) for t, s in slots.items()]
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.executemany(
                    "INSERT INTO activity(t, job, bytes, done, skipped, busy, peak) VALUES(?,?,?,?,?,?,?)"
                    " ON CONFLICT(t, job) DO UPDATE SET bytes=bytes+excluded.bytes, done=done+excluded.done,"
                    " skipped=skipped+excluded.skipped, busy=busy+excluded.busy, peak=MAX(peak, excluded.peak)", rows)
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def add_run(self, job: str, summary: dict) -> None:
        r = run_row(job, summary)
        with self._lock:
            self._db.execute(f"INSERT OR REPLACE INTO runs({', '.join(_RUN_COLS)}) "
                             f"VALUES({','.join('?' * len(_RUN_COLS))})", [r[c] for c in _RUN_COLS])

    def prune(self, now: float | None = None) -> int:
        limit = (now or time.time()) - KEEP_DAYS * 86400
        with self._lock:
            return self._db.execute("DELETE FROM activity WHERE t < ?", (int(limit),)).rowcount

    def runs(self, since: float = 0, until: float | None = None, *, job: str | None = None,
             limit: int = 100000) -> list[dict]:
        q, params = "SELECT " + ", ".join(_RUN_COLS) + " FROM runs WHERE finished >= ? AND finished < ?", \
            [since, until if until is not None else 9e12]
        if job:
            q += " AND job=?"
            params.append(job)
        with self._lock:
            rows = self._db.execute(q + " ORDER BY finished DESC LIMIT ?", (*params, limit)).fetchall()
        return [dict(zip(_RUN_COLS, r)) for r in rows]

    def slots(self, since: float, until: float, *, group: int = SLOT) -> list[tuple]:
        """(tranche, tâche, octets, copiés, identiques, secondes de copie, pic), regroupées par `group` secondes."""
        with self._lock:
            return self._db.execute(
                "SELECT (t/?)*? AS g, job, SUM(bytes), SUM(done), SUM(skipped), SUM(busy), MAX(peak) FROM activity"
                " WHERE t >= ? AND t < ? GROUP BY g, job ORDER BY g", (group, group, int(since), int(until))).fetchall()

    def first(self) -> float | None:
        with self._lock:
            r = self._db.execute("SELECT MIN(t) FROM activity").fetchone()
        return r[0] if r else None

    def known_runs(self) -> set[tuple[str, str]]:
        with self._lock:
            return set(self._db.execute("SELECT job, run_id FROM runs").fetchall())


def _ts(iso: str | None) -> float:
    try:
        return datetime.fromisoformat(iso).timestamp() if iso else 0.0
    except ValueError:
        return 0.0


def run_row(job: str, s: dict) -> dict:
    outs = s.get("outages") or []
    started = _ts(s.get("started_at"))
    finished = _ts(s.get("finished_at")) or started + (s.get("seconds") or 0)
    return {"job": job, "run_id": s.get("run_id") or "", "started": started, "finished": finished,
            "status": s.get("status") or "completed", "files_done": s.get("files_done") or 0,
            "files_skipped": s.get("files_skipped") or 0, "files_failed": s.get("files_failed") or 0,
            "bytes_sent": s.get("bytes_sent") or 0, "copy_seconds": s.get("copy_seconds") or 0,
            "scan_seconds": s.get("scan_seconds") or 0, "avg_bps": s.get("avg_bps") or 0,
            "peak_bps": s.get("peak_bps") or 0, "outages": len(outs),
            "outage_seconds": sum(max(0.0, (o.get("end") or o["since"]) - o["since"]) for o in outs if o.get("since")),
            "error": s.get("error")}


def _slot(slots: dict[int, dict], t: float) -> dict:
    return slots.setdefault(int(t // SLOT) * SLOT, {"bytes": 0, "done": 0, "skipped": 0, "busy": 0.0, "peak": 0.0})


def slots_from_summary(s: dict) -> dict[int, dict]:
    """Tranches reconstruites depuis la courbe d'un lancement d'une version précédente. Les totaux sont
    calés sur ceux du bilan (la courbe est une moyenne, le bilan est exact)."""
    slots: dict[int, dict] = {}
    points = [p for p in s.get("history") or [] if p.get("dt")]
    sent, done, skipped = s.get("bytes_sent") or 0, s.get("files_done") or 0, s.get("files_skipped") or 0
    copying = [p for p in points if p.get("bps") or p.get("fps")]
    if not copying:
        if sent or done or skipped:
            d = _slot(slots, _ts(s.get("finished_at")))
            d.update(bytes=sent, done=done, skipped=skipped, busy=s.get("copy_seconds") or 0,
                     peak=s.get("peak_bps") or 0)
        return slots
    tot_b = sum(p["bps"] * p["dt"] for p in copying)
    tot_f = sum(max(0.0, p.get("fps") or 0) * p["dt"] for p in copying)
    span = sum(p["dt"] for p in copying)
    for p in copying:
        # un point large (copie de plusieurs jours) est réparti sur les tranches qu'il couvre
        t, left = p["t"], p["dt"]
        while left > 1e-6:
            part = min(left, SLOT - (t % SLOT))
            d = _slot(slots, t)
            fb = p["bps"] * part / tot_b if tot_b else part / span
            ff = max(0.0, p.get("fps") or 0) * part / tot_f if tot_f else part / span
            d["bytes"] += sent * fb
            d["done"] += done * ff
            d["skipped"] += skipped * ff
            d["busy"] += part
            d["peak"] = max(d["peak"], p["bps"])
            t += part
            left -= part
    # arrondi des octets sans perte : le reste va à la dernière tranche
    keys = sorted(slots)
    for k in keys:
        slots[k]["bytes"] = int(slots[k]["bytes"])
    slots[keys[-1]]["bytes"] += sent - sum(slots[k]["bytes"] for k in keys)
    return slots


def backfill(store: ActivityStore, state_dir: str | Path) -> int:
    """Reprend les lancements déjà faits (versions précédentes) : l'historique n'est pas vide après la mise à jour."""
    known = store.known_runs()
    n = 0
    for f in sorted((Path(state_dir) / "jobs").glob("*/reports/*-summary.json")):
        job, run_id = f.parent.parent.name, f.name[: -len("-summary.json")]
        if (job, run_id) in known or not re.fullmatch(r"\d{8}-\d{6}", run_id):
            continue
        try:
            s = json.loads(f.read_text(encoding="utf-8"))
            s["run_id"] = run_id
            slots = slots_from_summary(s)
            if slots:
                store.add(job, slots)
            store.add_run(job, s)
            n += 1
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
            log.debug("activity %s : %s", f, exc)
    return n


class Recorder:
    """Enregistre l'activité d'une tâche au fil de l'eau (toutes les 10 s, et à la fin)."""

    EVERY = 10.0

    def __init__(self, state_dir: str | Path, job: str):
        self.state_dir, self.job = state_dir, job
        self._slots: dict[int, dict] = {}
        self._lock = threading.Lock()
        self._last = time.monotonic()
        self._store: ActivityStore | None = None

    def sample(self, t: float, dt: float, nbytes: int, done: int, skipped: int, copying: bool, bps: float) -> None:
        with self._lock:
            if nbytes > 0 or done > 0 or skipped > 0 or copying:
                d = _slot(self._slots, t)
                d["bytes"] += max(0, nbytes)
                d["done"] += max(0, done)
                d["skipped"] += max(0, skipped)
                d["busy"] += dt if copying else 0
                d["peak"] = max(d["peak"], bps)
        if time.monotonic() - self._last >= self.EVERY:
            self.flush()

    def _open(self) -> ActivityStore:
        if self._store is None:
            self._store = ActivityStore(self.state_dir)
        return self._store

    def flush(self) -> None:
        self._last = time.monotonic()
        with self._lock:
            slots, self._slots = self._slots, {}
        if not slots:
            return
        try:
            self._open().add(self.job, slots)
        except (sqlite3.Error, OSError) as exc:
            log.debug("activity : %s", exc)
            with self._lock:   # base occupée ou disque plein : on garde les quantités pour le prochain essai
                for k, s in slots.items():
                    d = _slot(self._slots, k)
                    for f in ("bytes", "done", "skipped", "busy"):
                        d[f] += s[f]
                    d["peak"] = max(d["peak"], s["peak"])

    def finish(self, summary: dict | None) -> None:
        self.flush()
        try:
            if summary is not None:
                self._open().add_run(self.job, summary)
            if self._store is not None:
                self._store.prune()
        except (sqlite3.Error, OSError) as exc:
            log.debug("activity : %s", exc)

    def close(self) -> None:
        self.flush()
        if self._store is not None:
            self._store.close()
            self._store = None
