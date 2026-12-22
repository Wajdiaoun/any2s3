"""Tableaux de bord : chaque chiffre affiché est comparé à une référence calculée autrement
(système de fichiers, contenu réel du bucket, bilan du lancement)."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections import Counter, defaultdict
from datetime import datetime

import pytest

from any2s3.core import activity as A
from any2s3.core import insights as I
from any2s3.core import journal as J
from any2s3.core.engine import Job
from any2s3.web.overview import PERIODS, edges, overview

from ..conftest import write_file
from .test_langue import _broken_reads, _run, _server
from .test_web import H, login, profile_body


def _tree(src):
    sizes = {"compta/2023/a.PDF": 70_000, "compta/2023/b.pdf": 10, "compta/c.tar.gz": 2_000_000, "rh/sans_extension": 500,
             "rh/dossier.v2/fichier": 5_000, "racine.txt": 64 * 1024, "vide.txt": 0, "média/été.mov": 17 * 1024 * 1024,
             ".cache": 33}
    for i, (p, n) in enumerate(sizes.items()):
        write_file(src / p, n, i)
    return sizes


def test_insights_match_the_file_system(tmp_path, make_profile, s3, bucket):
    src = tmp_path / "src"
    sizes = _tree(src)
    os.symlink("racine.txt", src / "lien")          # non copiable : hors du volume à migrer
    os.utime(src / "compta/2023/a.PDF", (1_000_000_000, 1_000_000_000))   # 2001
    job = Job(make_profile(src), tmp_path / "state")
    assert job.run().status == "completed"
    d = I.compute(job.journal_path)

    assert d["total"]["files"] == d["total"]["copied_files"] == len(sizes)
    assert d["total"]["bytes"] == d["total"]["copied_bytes"] == sum(sizes.values())
    objs = s3.list_objects_v2(Bucket=bucket, Prefix="dst/")["Contents"]
    assert d["total"]["copied_bytes"] == sum(o["Size"] for o in objs)

    top = defaultdict(int)
    for p, n in sizes.items():
        top[p.split("/")[0] if "/" in p else None] += n
    assert {x["name"]: x["bytes"] for x in d["dirs"]["items"]} == dict(top)
    types = Counter()
    for p in sizes:
        base = p.rsplit("/", 1)[-1]
        types[base.rsplit(".", 1)[1].lower() if "." in base else ""] += 1
    assert {x["name"]: x["files"] for x in d["types"]["items"]} == dict(types)   # .PDF = .pdf, dossier.v2/fichier sans type
    for c in d["sizes"]:
        want = [n for n in sizes.values() if n >= c["low"] and (c["high"] is None or n < c["high"])]
        assert (c["files"], c["bytes"]) == (len(want), sum(want)), c
    assert d["years"][0]["year"] == 2001 and sum(y["files"] for y in d["years"]) == len(sizes)
    assert d["failures"] == [] and d["slowest"][0]["seconds"] >= d["slowest"][-1]["seconds"]


def test_top_lists_keep_the_total(tmp_path):
    """Au-delà des premiers, « autres » complète : la somme est toujours celle de la tâche."""
    j = J.Journal(tmp_path / "journal.db")
    j.upsert_scanned(1, [(f"d{i:03d}/f.e{i}".encode(), i + 1, 1, 0, 0, 0, "k", J.PENDING, None) for i in range(50)])
    j.close()
    d = I.compute(tmp_path / "journal.db", top=12)
    for k in ("dirs", "types"):
        g = d[k]
        assert g["count"] == 50 and len(g["items"]) == 12 and g["items"][0]["bytes"] == 50
        assert sum(x["bytes"] for x in g["items"]) + g["other"]["bytes"] == sum(range(1, 51))
        assert g["other"]["files"] == 38


def test_empty_and_old_journals(tmp_path):
    J.Journal(tmp_path / "a.db").close()
    d = I.compute(tmp_path / "a.db")
    assert d["total"]["files"] == 0 and d["dirs"] == {"items": [], "count": 0, "other": None}
    # suivi d'avant la 0.5 : ni heures de copie, ni historique d'incidents
    db = sqlite3.connect(tmp_path / "b.db")
    db.execute("CREATE TABLE files(id INTEGER PRIMARY KEY, relpath BLOB, size INTEGER, mtime_ns INTEGER, status TEXT, error TEXT)")
    db.execute("INSERT INTO files VALUES(1, x'61', 5, 1, 'failed', 'boum')")
    db.commit()
    db.close()
    d = I.compute(tmp_path / "b.db")
    assert d["failures"][0]["message"] == "boum" and d["slowest"] == []


def test_activity_totals_are_exact(tmp_path, make_profile, s3_endpoint):
    """Volume et fichiers de l'historique = bilan du lancement, à l'octet près, et relance sans rien ajouter."""
    src = tmp_path / "src"
    for i in range(40):
        write_file(src / f"f{i}.bin", 30_000 + i, i)
    write_file(src / "gros.bin", 9 * 1024 * 1024, 99)
    # peu de fils et un débit bas : l'attente due à la limite domine même si le S3 de test répond lentement
    p = make_profile(src, rate="1536KiB/s", workers=2)
    r = Job(p, tmp_path / "state").run()
    st = A.ActivityStore(tmp_path / "state")
    rows = st.slots(0, time.time() + 600)
    assert sum(x[2] for x in rows) == r.bytes_sent and sum(x[3] for x in rows) == r.files_done == 41
    assert 0.5 * r.copy_seconds <= sum(x[5] for x in rows) <= r.copy_seconds + 1.5
    run = st.runs()[0]
    assert (run["status"], run["bytes_sent"], run["files_done"]) == ("completed", r.bytes_sent, 41)
    # débit limité : c'est bien la limite qui est désignée
    assert I.bottleneck(r.io)["cause"] == "throttle", r.io
    assert r.io["throttle"] > r.io["read"] and abs(sum(I.bottleneck(r.io)["shares"].values()) - 1) < 1e-9

    r2 = Job(p, tmp_path / "state").run()     # rien de neuf : aucune donnée envoyée
    assert r2.files_done == 0 and sum(x[2] for x in st.slots(0, time.time() + 600)) == r.bytes_sent
    st.close()


def test_activity_never_blocks_a_copy(tmp_path, make_profile):
    """Base d'activité illisible : la copie se termine normalement."""
    src = tmp_path / "src"
    write_file(src / "a.bin", 1000, 1)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "activity.db").write_bytes(b"ceci n'est pas une base sqlite" * 100)
    assert Job(make_profile(src), tmp_path / "state").run().status == "completed"


def test_backfill_from_previous_versions(tmp_path):
    """Bilans écrits par une version précédente : totaux exacts, une seule reprise, copie longue répartie."""
    rdir = tmp_path / "jobs" / "ancien" / "reports"
    rdir.mkdir(parents=True)
    t0 = datetime(2026, 12, 1, 8, 0).timestamp()
    s = {"status": "completed", "run_id": "20261201-080000", "started_at": "2026-12-01T08:00:00",
         "finished_at": "2026-12-01T10:00:00", "files_done": 100, "files_skipped": 7, "bytes_sent": 1_000_003,
         "copy_seconds": 7200, "peak_bps": 500,
         "history": [{"t": t0, "dt": 3600, "bps": 100, "fps": 0.02}, {"t": t0 + 3600, "dt": 3600, "bps": 200, "fps": -3}],
         "outages": [{"kind": "s3", "since": t0, "end": t0 + 60}]}
    (rdir / "20261201-080000-summary.json").write_text(json.dumps(s))
    (rdir / "20261202-080000-summary.json").write_text("{abîmé")
    st = A.ActivityStore(tmp_path)
    assert A.backfill(st, tmp_path) == 1 and A.backfill(st, tmp_path) == 0
    rows = st.slots(0, 9e12)
    assert len(rows) == 24 and sum(r[2] for r in rows) == 1_000_003
    assert sum(r[3] for r in rows) == pytest.approx(100) and sum(r[4] for r in rows) == pytest.approx(7)
    assert sum(r[5] for r in rows) == pytest.approx(7200)
    assert st.runs()[0]["outage_seconds"] == 60
    st.close()


def test_overview_edges_and_comparison(tmp_path):
    now = datetime(2026, 12, 22, 11, 47).timestamp()
    for p, (span, step) in PERIODS.items():
        e = edges(p, now)
        assert e == sorted(e) and e[-2] <= now < e[-1], p
        assert len(e) - 1 == (span if step == "day" else span // step)
    assert all(datetime.fromtimestamp(x).hour == 0 for x in edges("90d", now))    # jours du serveur, heure d'été comprise
    st = A.ActivityStore(tmp_path)

    def slot(t, b, f=1):
        return {int(t // 300) * 300: {"bytes": b, "done": f, "skipped": 0, "busy": 10, "peak": b / 10}}

    st.add("a", slot(now - 60, 1000)); st.add("a", slot(now - 60, 500)); st.add("b", slot(now - 3 * 3600, 200))
    o = overview(st, "24h", now=now)
    assert o["totals"]["bytes"] == 1700 and o["previous"] is None      # pas de période précédente : pas de comparaison
    st.add("b", slot(now - 26 * 3600, 850)); st.add("b", slot(now - 47.9 * 3600, 0))
    st.add("vieux", slot(now - 400 * 3600, 9_999))
    o = overview(st, "24h", now=now)
    assert o["totals"] == {**o["totals"], "bytes": 1700, "files": 3} and o["previous"]["bytes"] == 850
    a = next(j for j in o["jobs"] if j["name"] == "a")
    assert a["bytes"][-1] == 1500 and a["total_bytes"] == 1500 and a["peak"][-1] == 100
    assert sum(sum(j["bytes"]) for j in o["jobs"]) == o["totals"]["bytes"]
    assert overview(st, "24h", job="b", now=now)["totals"]["bytes"] == 200
    # la même donnée se retrouve à toutes les échelles
    assert overview(st, "6h", now=now)["totals"]["bytes"] == 1700 and overview(st, "30d", now=now)["totals"]["bytes"] == 12549
    st.close()


def test_api_overview_insights_system(tmp_path, s3_endpoint, bucket, monkeypatch):
    src = tmp_path / "src"
    for i in range(12):
        write_file(src / "docs" / f"f{i}.txt", 5000, i)
    write_file(src / "abime.bin", 3000, 2)
    _broken_reads(monkeypatch, "abime.bin")
    with _server(tmp_path) as c:
        for u in ("/api/overview", "/api/system", "/api/jobs/p/insights"):
            assert c.get(u).status_code == 401
        login(c, "alice")
        assert c.put("/api/profiles/p", json={**profile_body(src, s3_endpoint, bucket, retries=1)}, headers=H).status_code == 200
        assert c.get("/api/jobs/p/insights").json()["data"] is None       # jamais lancée
        assert c.get("/api/overview").json()["totals"]["bytes"] == 0
        st = _run(c, "p")
        o = c.get("/api/overview?period=6h").json()
        assert o["totals"]["bytes"] == st["result"]["bytes_sent"] and o["totals"]["files"] == 12
        assert o["runs"]["failed"] == 1 and o["recent"][0]["run_id"] == st["run_id"]
        assert c.get("/api/overview?period=1an").status_code == 422
        d = c.get("/api/jobs/p/insights").json()["data"]
        assert d["total"]["failed_files"] == 1 and d["failures"][0]["code"] == "EIO"
        assert d["failures"][0]["diagnosis"]["title"].startswith("Erreur d'entrée/sortie")
        assert d["dirs"]["items"][0]["name"] == "docs" and d["slowest"][0]["path"].startswith("docs/")
        en = c.get("/api/jobs/p/insights", headers={"Accept-Language": "en"}).json()["data"]
        assert en["failures"][0]["diagnosis"]["title"] == "Input/output error while reading the file"
        # une nouvelle analyse reflète un nouveau lancement (le cache ne garde pas l'ancien résultat)
        write_file(src / "neuf" / "n.txt", 100, 3)
        _run(c, "p")
        for _ in range(100):
            d = c.get("/api/jobs/p/insights").json()["data"]
            if any(x["name"] == "neuf" for x in d["dirs"]["items"]):
                break
            time.sleep(0.2)
        assert any(x["name"] == "neuf" for x in d["dirs"]["items"])
        # sur des millions de fichiers l'analyse est gardée plusieurs minutes : jamais au-delà de la fin d'une copie
        jobs = c.app.state.jobs
        jobs._insights["p"]["seconds"] = 600.0
        write_file(src / "tard" / "t.txt", 100, 4)
        _run(c, "p")
        c.get("/api/jobs/p/insights")
        t0 = time.monotonic()
        while not any(x["name"] == "tard" for x in c.get("/api/jobs/p/insights").json()["data"]["dirs"]["items"]):
            assert time.monotonic() - t0 < 10, "analyse périmée après la fin de la copie"
            time.sleep(0.1)
        for _ in range(60):
            s = c.get("/api/system").json()
            if s["points"]:
                break
            time.sleep(0.1)
        p = s["points"][-1]
        assert 0 <= p["cpu"] <= 100 and 0 < p["mem"] < s["mem_total"] and p["app_mem"] > 10_000_000
        assert s["disk"]["free"] <= s["disk"]["total"] and s["cpus"] >= 1


def test_network_counts_physical_cards_once(tmp_path, monkeypatch):
    """Serveur avec un bond et un VLAN au-dessus de deux cartes : le trafic n'est compté qu'une fois."""
    from any2s3.web import system
    net = tmp_path / "net"
    for n, rx, phys, lower in (("lo", 5, 0, 0), ("ens1f0", 100, 1, 0), ("ens1f1", 50, 1, 0), ("bond0", 150, 0, 1), ("bond0.12", 150, 0, 1)):
        (net / n / "statistics").mkdir(parents=True)
        (net / n / "statistics" / "rx_bytes").write_text(str(rx))
        (net / n / "statistics" / "tx_bytes").write_text("1")
        if phys:
            (net / n / "device").mkdir()
        if lower:
            (net / n / "lower_x").mkdir()
    monkeypatch.setattr(system, "NET", net)
    assert system.interfaces() == ["ens1f0", "ens1f1"] and system.net_bytes() == (150, 2)


def test_bottleneck_is_live_and_bounded(tmp_path, make_profile):
    """Une longue part bridée compte dès maintenant, et le temps mesuré ne dépasse pas celui des fils."""
    import threading
    src = tmp_path / "src"
    write_file(src / "gros.bin", 10 * 1024 * 1024, 1)
    job = Job(make_profile(src, rate="1MiB/s", workers=2, part_concurrency=2), tmp_path / "state")
    t = threading.Thread(target=job.run)
    t.start()
    time.sleep(5)
    b, parts = I.bottleneck(job.stats.io_view()), job.stats.activity()
    assert parts and parts[0]["parts_done"] == 0, "la première part devait être encore en cours"
    assert b and b["cause"] == "throttle", b
    job.stop.set()
    job.limiter.stop()
    t.join(30)
    # 2 parts en parallèle + le fil du fichier, sur la durée du lancement
    assert sum(job.result.io.values()) <= 3 * job.result.seconds + 1 and not job.stats._timing
