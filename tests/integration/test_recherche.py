"""Recherche rapide dans une vraie tâche : filtres de l'API, index et conversion en arrière-plan, journaux effacés."""

from __future__ import annotations

import csv
import io
import os
import sqlite3
import threading
import time

import pytest

from any2s3.core import journal as J
from any2s3.core import searchindex as si

from ..conftest import write_file
from .test_logs import _run, _server
from .test_web import H, login, profile_body


def _find(c, **p):
    r = c.get("/api/jobs/p/files/search", params=p)
    assert r.status_code == 200, r.text
    return r.json()


def _old_format(path):
    """Ramène un suivi au format de la 0.11 (sans totaux ni index de tri)."""
    db = sqlite3.connect(path)
    for t in ("totals_ins", "totals_upd", "totals_del"):
        db.execute(f"DROP TRIGGER {t}")
    for x in ("TABLE totals", "INDEX files_recent", "INDEX files_size"):
        db.execute(f"DROP {x}")
    db.execute("CREATE INDEX files_finished ON files(finished)")
    db.execute("DELETE FROM meta WHERE key='journal_id'")
    db.commit()
    db.close()


def test_filters_pages_and_export(tmp_path, s3_endpoint, bucket):
    src = tmp_path / "src"
    for i in range(60):
        write_file(src / ("compta" if i % 2 else "rh/paie") / f"Fiche-{i:03d}.txt", 10 + i, i)
    write_file(src / "compta-2" / "autre.txt", 5)
    with _server(tmp_path) as c:
        login(c, "alice")
        assert c.put("/api/profiles/p", json=profile_body(src, s3_endpoint, bucket), headers=H).status_code == 200
        assert _find(c)["rows"] == []                       # jamais lancée
        _run(c, "p")
        assert _find(c, q="fiche-01")["found"] == 10
        # chemin complet collé depuis un message d'erreur ou un explorateur
        r = _find(c, q=str(src / "rh" / "paie" / "Fiche-004.txt"))
        assert [f["path"] for f in r["rows"]] == ["rh/paie/Fiche-004.txt"]
        for folder in ("compta", "/compta/", str(src / "compta"), f"{src}/compta/"):
            r = _find(c, folder=folder, status="done")
            assert r["found"] in (None, 30) and len(r["rows"]) == 30, folder
        # pages : la suite part du dernier fichier affiché
        seen, after = [], None
        while True:
            r = _find(c, order="size", limit=7, **({"after": after} if after else {}))
            seen += [f["size"] for f in r["rows"]]
            if not r["more"]:
                break
            after = r["rows"][-1]["id"]
        assert len(seen) == 61 and seen == sorted(seen, reverse=True)
        # période : « jusqu'à la minute » comprend toute la minute
        minute = time.strftime("%Y-%m-%dT%H:%M", time.localtime(max(f["finished"] for f in _find(c)["rows"])))
        first = time.strftime("%Y-%m-%dT%H:%M", time.localtime(min(f["finished"] for f in _find(c)["rows"])))
        assert len(_find(c, since=first, until=minute)["rows"]) == 61
        assert _find(c, until="2020-01-01")["rows"] == []
        assert c.get("/api/jobs/p/files/search?since=hier").status_code == 422
        rows = list(csv.reader(io.StringIO(c.get("/api/jobs/p/files.csv", params={"folder": "compta", "q": "fiche"}).text),
                               delimiter=";"))
        assert len(rows) == 31
        assert _find(c)["index"]["state"] == "small"


def test_background_conversion_and_index(tmp_path, s3_endpoint, bucket, monkeypatch):
    if not si.supported():
        pytest.skip("SQLite sans trigram")
    monkeypatch.setattr(si, "MIN_FILES", 50)
    monkeypatch.setattr(si, "BATCH", 40)
    src = tmp_path / "src"
    for i in range(200):
        write_file(src / f"d{i % 5}" / f"nom-{i:04d}.txt", 20, i)
    with _server(tmp_path) as c:
        keeper, jobs = c.app.state.keeper, c.app.state.jobs
        keeper.stop()                     # le test fait lui-même les passages
        keeper._stop = threading.Event()
        login(c, "alice")
        body = profile_body(src, s3_endpoint, bucket)
        c.put("/api/profiles/p", json=body, headers=H)
        _run(c, "p")
        jp = jobs.journal_path("p")
        monkeypatch.setattr(J, "SMALL", -1)          # se comporte comme un très gros suivi
        _old_format(jp)
        r = _find(c, q="nom-0012")                    # pas encore converti : même réponse
        assert len(r["rows"]) == 1 and r["index"]["state"] == "waiting"
        before = c.get("/api/jobs/p").json()["counts"]
        # une commande any2s3 tient la tâche : le suivi n'est pas touché
        import fcntl
        with open(jp.parent / ".lock", "a+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            keeper.tick()
        ro = J.Journal(jp, readonly=True)
        assert ro.needs_upgrade
        ro.close()
        keeper.tick()
        ro = J.Journal(jp, readonly=True)
        assert not ro.needs_upgrade
        ro.close()
        assert c.get("/api/jobs/p").json()["counts"] == before
        r = _find(c, q="nom-0012")
        assert r["index"]["state"] == "ready" and r["index"]["size"] > 0 and r["found"] == 1
        # de nouveaux fichiers : trouvés avant même d'être indexés, puis indexés
        for i in range(200, 230):
            write_file(src / "d9" / f"nom-{i:04d}.txt", 20, i)
        _run(c, "p")
        assert _find(c, q="nom-0225")["found"] == 1
        keeper.tick()
        assert _find(c)["index"] ["percent"] == 100.0
        # suivi réinitialisé : l'index part avec lui, puis se reconstruit
        c.post("/api/jobs/p/reset", json={}, headers=H)
        assert not si.index_path(jp).exists()
        os.remove(src / "d0" / "nom-0000.txt")
        _run(c, "p")
        keeper.tick()
        assert _find(c, q="nom-0000")["found"] == 0 and _find(c, q="nom-0001")["found"] == 1
        # index désactivé dans le profil : effacé, la recherche marche toujours
        body["tracking"] = {"search_index": False}
        assert c.put("/api/profiles/p", json=body, headers=H).status_code == 200
        keeper._seen.clear()
        keeper.tick()
        r = _find(c, q="nom-0001")
        assert r["found"] == 1 and r["index"]["state"] == "off" and not si.index_path(jp).exists()


def test_start_converts_a_big_old_journal(tmp_path, s3_endpoint, bucket, monkeypatch):
    """Gros suivi d'une version antérieure lancé avant la conversion en arrière-plan : la tâche la fait, sans
    rien renvoyer ; et un lancement pendant une conversion attend sa fin."""
    src = tmp_path / "src"
    for i in range(20):
        write_file(src / f"f{i}.txt", 50, i)
    with _server(tmp_path) as c:
        jobs = c.app.state.jobs
        login(c, "alice")
        c.put("/api/profiles/p", json=profile_body(src, s3_endpoint, bucket), headers=H)
        _run(c, "p")
        monkeypatch.setattr(J, "SMALL", -1)
        _old_format(jobs.journal_path("p"))
        st = _run(c, "p")
        assert "upgrade" in [x["phase"] for x in st["phases"]] and st["result"]["files_done"] == 0
        ro = J.Journal(jobs.journal_path("p"), readonly=True)
        assert not ro.needs_upgrade and ro.counts()["done"][0] == 20
        ro.close()

        lock = jobs.tracking_lock("p")
        lock.acquire()                    # conversion en cours
        assert c.post("/api/jobs/p/reset", json={}, headers=H).status_code == 409
        assert c.post("/api/jobs/p/start", json={}, headers=H).status_code == 200
        time.sleep(1)
        assert c.get("/api/jobs/p").json()["phase"] == "upgrade"
        lock.release()
        t0 = time.time()
        while c.get("/api/jobs/p").json()["running"]:
            assert time.time() - t0 < 30
            time.sleep(0.1)
        assert c.get("/api/jobs/p").json()["status"] == "completed"


def test_erased_log_lines_are_announced_and_search_comes_in_steps(tmp_path, s3_endpoint, bucket):
    src = tmp_path / "src"
    for i in range(2500):
        write_file(src / f"f{i:05d}.txt", 20, i)
    with _server(tmp_path) as c:
        login(c, "alice")
        body = profile_body(src, s3_endpoint, bucket, workers=8)
        body["logs"] = {"level": "files", "max_size": "64KiB", "max_files": 3}
        c.put("/api/profiles/p", json=body, headers=H)
        first = _run(c, "p")["run_id"]
        r = c.get(f"/api/jobs/p/log?run={first}").json()
        assert r["erased"] and r["erased"]["files"] >= 1 and r["erased"]["before"].startswith(time.strftime("%Y-"))
        time.sleep(1.1)
        c.post("/api/jobs/p/reset", json={}, headers=H)
        body["logs"]["max_files"] = 100
        c.put("/api/profiles/p", json=body, headers=H)
        second = _run(c, "p")["run_id"]
        assert c.get(f"/api/jobs/p/log?run={second}").json()["erased"] is None

        # morceau par morceau (temps accordé nul : un fichier de journal à la fois) = réponse d'un seul coup
        jobs = c.app.state.jobs
        whole = jobs.search_logs("p", search=".txt", limit=5000)
        assert [e["run"] for e in whole["erased"]] == [first]
        lines, cursor, steps = [], "", 0
        while cursor is not None:
            part = jobs.search_logs("p", search=".txt", limit=5000 - len(lines), cursor=cursor, budget=0.0)
            lines, cursor, steps = lines + part["lines"], part["next"], steps + 1
        assert lines == whole["lines"] and len(lines) > 2500 and steps > 5
        r = c.get("/api/jobs/p/log/search?step=true&q=f00001.txt").json()
        assert r["next"] is None and any("f00001.txt" in x["msg"] for x in r["lines"])

        # hors période : les fichiers ne sont pas lus
        opened = []
        real = jobs._covers

        def spy(since, until):
            f = real(since, until)
            return lambda p: opened.append(f(p)) or opened[-1]
        jobs._covers = spy
        assert jobs.search_logs("p", search="f0", until="2020-01-01 00:00")["lines"] == [] and not any(opened)
