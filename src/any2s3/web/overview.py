"""Vue d'ensemble de toutes les tâches sur une période : volumes, débits, lancements, comparaison."""

from __future__ import annotations

import time
from bisect import bisect_right
from datetime import datetime, timedelta

from ..core.activity import ActivityStore

# période -> (durée, largeur d'une barre) ; « day » : barres alignées sur les jours du serveur
PERIODS = {"6h": (6 * 3600, 300), "24h": (86400, 1800), "7d": (7 * 86400, 3 * 3600), "30d": (30, "day"), "90d": (90, "day")}


def edges(period: str, now: float) -> list[float]:
    """Bornes des barres, la dernière contenant l'instant présent."""
    span, step = PERIODS[period]
    if step == "day":
        today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
        # jour par jour en heure locale : un changement d'heure donne une barre de 23 ou 25 h, sans décalage
        return [(today - timedelta(days=span - 1 - i)).timestamp() for i in range(span + 1)]
    midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    end = midnight + (int((now - midnight) // step) + 1) * step
    n = span // step
    return [end - (n - i) * step for i in range(n + 1)]


def _totals(rows) -> dict:
    b = sum(r[2] for r in rows)
    busy = sum(r[5] for r in rows)
    return {"bytes": b, "files": round(sum(r[3] for r in rows)), "skipped": round(sum(r[4] for r in rows)),
            "busy_seconds": busy, "avg_bps": b / busy if busy > 0 else None, "peak_bps": max((r[6] for r in rows), default=0)}


def _runs(rows: list[dict]) -> dict:
    by = {"completed": 0, "failed": 0, "interrupted": 0}
    for r in rows:
        by[r["status"]] = by.get(r["status"], 0) + 1
    return {"count": len(rows), **by, "outages": sum(r["outages"] for r in rows),
            "outage_seconds": sum(r["outage_seconds"] for r in rows)}


def overview(store: ActivityStore, period: str, *, job: str | None = None, now: float | None = None) -> dict:
    now = now or time.time()
    e = edges(period, now)
    start, end = e[0], e[-1]
    group = 300 if period == "6h" else 1800
    rows = [r for r in store.slots(start, end, group=group) if job in (None, r[1])]
    n = len(e) - 1
    jobs: dict[str, dict] = {}
    for g, name, b, done, skipped, busy, peak in rows:
        i = min(n - 1, max(0, bisect_right(e, g) - 1))
        d = jobs.setdefault(name, {"name": name, "bytes": [0] * n, "files": [0.0] * n, "busy": [0.0] * n,
                                   "peak": [0.0] * n})
        d["bytes"][i] += b
        d["files"][i] += done
        d["busy"][i] += busy
        d["peak"][i] = max(d["peak"][i], peak)
    for d in jobs.values():
        d["files"] = [round(x) for x in d["files"]]
        d["busy"] = [round(x) for x in d["busy"]]
        d["total_bytes"], d["total_files"] = sum(d["bytes"]), sum(d["files"])
    # période précédente de même durée, arrêtée à la même heure : comparaison à durée égale
    before = start - (end - start)
    first = store.first()
    previous = None
    if first is not None and first <= before + (end - start) * 0.1:
        previous = _totals([r for r in store.slots(before, before + (now - start), group=300) if job in (None, r[1])])
    runs = store.runs(start, end, job=job)
    return {"period": period, "edges": e, "now": now, "jobs": sorted(jobs.values(), key=lambda d: d["name"]),
            "totals": _totals(rows), "previous": previous, "runs": _runs(runs), "recent": runs[:15],
            "since": first}
