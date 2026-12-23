"""Suivi détaillé : activité en direct, historique des lancements, journal d'activité, fichiers
horodatés, export CSV, destination modifiée, dates d'origine conservées, test de connexion."""

from __future__ import annotations

import os
import sqlite3
import threading
import time

import boto3

from any2s3.core import journal as J
from any2s3.core.fsmeta import birth_time_ns
from any2s3.core.probe import Probe
from any2s3.profiles.model import Profile
from any2s3.secrets import SecretStore

from ..conftest import free_port, write_file
from .test_web import H, login, profile_body, server, wait_done  # noqa: F401  (fixture server)


def small_tree(root, n=5):
    for i in range(n):
        write_file(root / f"dossier/f{i}.bin", 1000 + i, i)
    return root


def test_live_activity_history_and_logs(server, s3_endpoint, bucket):  # noqa: F811
    c, tmp = server
    src = tmp / "src"
    write_file(src / "gros.bin", 12 * 1024 * 1024, 1)       # multipart : 3 parts de 5 Mio
    small_tree(src)
    login(c, "olivier")
    body = profile_body(src, s3_endpoint, bucket, rate="3MiB/s", workers=1, part_concurrency=1)
    body["logs"] = {"level": "files"}
    assert c.put("/api/profiles/suivi", json=body, headers=H).status_code == 200
    assert c.post("/api/jobs/suivi/start", json={}, headers=H).status_code == 200

    seen_send = seen_rate = False
    t0 = time.time()
    while True:
        st = c.get("/api/jobs/suivi").json()
        if not st["running"]:
            break
        assert st["phase_label"] and st["phase_since"] and "last_activity" in st
        for a in st.get("active") or []:
            if a["step"] == "send" and a["parts_total"] == 3:
                seen_send = True
                assert a["step_label"] == "envoi" and a["total"] == 12 * 1024 * 1024
        if st.get("throughput", 0) > 0:
            seen_rate = True
            assert st["history"] and {"t", "bps", "fps", "throttled", "limit"} <= set(st["history"][-1])
        assert time.time() - t0 < 60
        time.sleep(0.3)
    assert seen_send and seen_rate
    st = c.get("/api/jobs/suivi").json()
    res = st["result"]
    assert st["status"] == "completed" and res["files_done"] == 6
    assert res["avg_bps"] > 0 and res["copy_seconds"] > 0 and res["peak_bps"] >= res["avg_bps"] * 0.5
    assert [p["phase"] for p in res["phases"]][:3] == ["init", "connect", "scan"] and res["history"]

    # fichiers horodatés, recherche, tri, export
    files = c.get("/api/jobs/suivi/files?status=done,skipped&order=recent").json()
    assert len(files) == 6 and all(f["finished"] and f["started"] and f["duration"] is not None for f in files)
    assert files[0]["finished"] >= files[-1]["finished"]
    assert [f["path"] for f in c.get("/api/jobs/suivi/files?status=done&q=GROS").json()] == ["gros.bin"]
    big = c.get("/api/jobs/suivi/files?status=all&order=size&limit=1").json()[0]
    assert big["path"] == "gros.bin" and big["rate"] > 0 and big["mtime"]
    csv = c.get("/api/jobs/suivi/files.csv?status=done").text
    lines = csv.strip().splitlines()
    assert lines[0].startswith("statut;chemin;") and len(lines) == 7 and "copié;dossier/f0.bin" in csv

    # historique des lancements
    runs = c.get("/api/jobs/suivi/runs").json()
    assert len(runs) == 1 and runs[0]["files_done"] == 6 and runs[0]["has_log"]
    detail = c.get(f"/api/jobs/suivi/runs/{runs[0]['run_id']}").json()
    assert detail["history"] and detail["phases"]
    assert c.get("/api/jobs/suivi/runs/../../etc").status_code == 404

    # journal d'activité : une ligne par fichier au niveau « files »
    lg = c.get("/api/jobs/suivi/log").json()
    msgs = [x["msg"] for x in lg["lines"]]
    assert lg["run"] == runs[0]["run_id"]
    assert sum(1 for m in msgs if m.startswith("copié : ")) == 6 and any(m.startswith("fin : terminé") for m in msgs)
    assert any("étape : scan de la source" in m for m in msgs)
    assert c.get("/api/jobs/suivi/log?level=warning").json()["lines"] == []
    assert len(c.get("/api/jobs/suivi/log?q=gros.bin").json()["lines"]) >= 1
    dl = c.get(f"/api/jobs/suivi/log/download?run={runs[0]['run_id']}")
    assert dl.status_code == 200 and "copié : gros.bin" in dl.text
    assert c.get("/api/jobs/suivi/log/download?run=../server").status_code == 404

    # second lancement : rien à recopier, un deuxième lancement dans l'historique
    c.post("/api/jobs/suivi/start", json={}, headers=H)
    wait_done(c, "suivi")
    assert len(c.get("/api/jobs/suivi/runs").json()) == 2


def test_logs_are_separated_per_job(server, s3_endpoint, bucket):  # noqa: F811
    c, tmp = server
    login(c, "olivier")
    for name in ("alpha", "beta"):
        small_tree(tmp / name)
        write_file(tmp / name / f"{name}-propre.bin", 2000, 3)
        body = profile_body(tmp / name, s3_endpoint, bucket, rate="20KiB/s", workers=1)
        body["destination"]["prefix"] = f"{name}/"
        body["logs"] = {"level": "files"}
        c.put(f"/api/profiles/{name}", json=body, headers=H)
    for name in ("alpha", "beta"):
        c.post(f"/api/jobs/{name}/start", json={}, headers=H)
    for name in ("alpha", "beta"):
        wait_done(c, name)
    a = c.get("/api/jobs/alpha/log").json()["lines"]
    b = c.get("/api/jobs/beta/log").json()["lines"]
    assert any("alpha-propre.bin" in x["msg"] for x in a) and not any("beta-propre.bin" in x["msg"] for x in a)
    assert any("beta-propre.bin" in x["msg"] for x in b) and not any("alpha-propre.bin" in x["msg"] for x in b)


def test_target_change_from_the_interface(server, s3_endpoint, bucket):  # noqa: F811
    c, tmp = server
    src = small_tree(tmp / "src")
    login(c, "olivier")
    # 1. premier essai vers une mauvaise adresse : rien n'est copié
    closed = f"http://127.0.0.1:{free_port()}"
    body = profile_body(src, closed, bucket, retries=0)
    body["resilience"] = {"s3_unavailable": "stop"}
    c.put("/api/profiles/cible", json=body, headers=H)
    c.post("/api/jobs/cible/start", json={}, headers=H)
    st = wait_done(c, "cible")
    assert st["counts"].get("done") is None
    # 2. adresse corrigée : la tâche repart sans question (rien n'était copié)
    c.put("/api/profiles/cible", json=profile_body(src, s3_endpoint, bucket), headers=H)
    assert c.post("/api/jobs/cible/start", json={}, headers=H).status_code == 200
    assert wait_done(c, "cible")["counts"]["done"]["files"] == 5
    # 3. même stockage sous un autre nom : on demande, puis on garde le suivi
    other = s3_endpoint.replace("127.0.0.1", "localhost")
    c.put("/api/profiles/cible", json=profile_body(src, other, bucket), headers=H)
    r = c.post("/api/jobs/cible/start", json={}, headers=H)
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["code"] == "target_changed" and d["changed"] == ["endpoint"] and d["copied_files"] == 5
    assert d["old"]["endpoint"] == s3_endpoint and d["new"]["endpoint"] == other
    assert c.post("/api/jobs/cible/start", json={"on_target_change": "keep"}, headers=H).status_code == 200
    st = wait_done(c, "cible")
    assert st["result"]["files_done"] == 0 and st["counts"]["done"]["files"] == 5
    # 4. autre préfixe : on repart de zéro
    body = profile_body(src, other, bucket)
    body["destination"]["prefix"] = "nouveau/"
    c.put("/api/profiles/cible", json=body, headers=H)
    assert c.post("/api/jobs/cible/start", json={}, headers=H).status_code == 409
    assert c.post("/api/jobs/cible/start", json={"on_target_change": "reset"}, headers=H).status_code == 200
    assert wait_done(c, "cible")["result"]["files_done"] == 5
    # 5. réinitialisation manuelle du suivi
    assert c.post("/api/jobs/cible/reset", headers=H).status_code == 200
    assert c.get("/api/jobs/cible").json()["counts"] == {}
    login(c, "victor")
    assert c.post("/api/jobs/cible/reset", headers=H).status_code == 403


def test_original_dates_are_kept(tmp_path, s3_endpoint, bucket, make_profile):
    from any2s3.core.engine import Job

    src = tmp_path / "src"
    f = write_file(src / "rapport.pdf", 3000, 1)
    os.utime(f, ns=(1_600_000_000_123_456_789, 1_500_000_000_987_654_321))
    small = write_file(src / "gros.bin", 9 * 1024 * 1024, 2)           # multipart
    os.utime(small, ns=(1_600_000_000_000_000_000, 1_400_000_000_000_000_000))
    res = Job(make_profile(src), tmp_path / "state").run()
    assert res.files_done == 2
    s3 = boto3.client("s3", endpoint_url=s3_endpoint, region_name="us-east-1")
    for name, mtime, atime in (("rapport.pdf", "1500000000.987654321", "1600000000.123456789"),
                               ("gros.bin", "1400000000.000000000", "1600000000.000000000")):
        meta = s3.head_object(Bucket=bucket, Key=f"dst/{name}")["Metadata"]
        assert meta["mtime"] == mtime and meta["atime"] == atime and "ctime" in meta
        if birth_time_ns(src / name):
            assert abs(float(meta["btime"]) - time.time()) < 600


def test_journal_upgrade_from_previous_version(tmp_path):
    path = tmp_path / "journal.db"
    db = sqlite3.connect(path)
    db.executescript(J._SCHEMA)
    db.execute("INSERT INTO meta VALUES('schema_version', '1')")
    db.execute("INSERT INTO files(relpath, size, mtime_ns, status, scan_id, updated) VALUES(?,?,?,?,?,?)",
               (b"ancien.txt", 1, 1, J.DONE, 1, 0))
    db.commit()
    db.close()
    ro = J.Journal(path, readonly=True)
    assert not ro.has_times and ro.list_files()[0]["finished"] is None
    ro.close()
    j = J.Journal(path)
    assert j.has_times and j.get_meta("schema_version") == str(J.SCHEMA_VERSION)
    j.set_status(1, J.DONE, started=10.0)
    assert j.list_files(("done",))[0]["started"] == 10.0
    j.close()


def test_probe_never_hangs_on_a_stuck_source(tmp_path, monkeypatch):
    import any2s3.core.probe as P

    monkeypatch.setattr(P, "SOURCE_TIMEOUT", 0.5)
    real = os.scandir
    stuck = threading.Event()

    def blocked(path):
        if str(path).startswith(str(tmp_path / "src")):
            stuck.wait(5)
        return real(path)

    monkeypatch.setattr(os, "scandir", blocked)
    (tmp_path / "src").mkdir()
    p = Profile.model_validate({"name": "x", "source": {"path": str(tmp_path / "src")},
                                "destination": {"endpoint": f"http://127.0.0.1:{free_port()}", "bucket": "abc"}})
    t0 = time.time()
    res = Probe(p, SecretStore(tmp_path / "state")).run()
    stuck.set()
    steps = {s["id"]: s for s in res["steps"]}
    assert time.time() - t0 < 5
    assert steps["source"]["status"] == "fail" and "ne répond pas" in steps["source"]["detail"]
    assert "NFS" in steps["source"]["hint"] and steps["tcp"]["status"] == "fail"


def test_probe_through_a_proxy(tmp_path, s3_endpoint, bucket):
    from ..conftest import HttpForwardProxy

    src = small_tree(tmp_path / "src")
    proxy = HttpForwardProxy(require_auth="alice:s3cr3t")
    store = SecretStore(tmp_path / "state")
    store.set("px", {"username": "alice", "password": "s3cr3t", "proxy": f"http://127.0.0.1:{proxy.port}"})
    data = {"name": "px", "source": {"path": str(src)},
            "destination": {"endpoint": s3_endpoint, "bucket": bucket, "credentials": "env"},
            "network": {"proxy": f"http://127.0.0.1:{proxy.port}"}}
    try:
        res = Probe(Profile.model_validate(data), store).run()     # sans identifiant : 407
        steps = {s["id"]: s for s in res["steps"]}
        assert not res["ok"] and steps["http"]["status"] == "fail" and "407" in steps["http"]["detail"]
        assert "Identifiant proxy" in steps["http"]["hint"] and steps["bucket"]["status"] == "skip"

        data["network"]["proxy_credentials"] = "ref:px"
        res = Probe(Profile.model_validate(data), store).run()
        steps = {s["id"]: s for s in res["steps"]}
        assert res["ok"], res
        assert steps["proxy"]["status"] == "ok" and "avec identifiant" in steps["proxy"]["detail"]
        assert steps["dns"]["status"] == "skip" and steps["http"]["status"] == "ok"
        assert steps["write"]["status"] == "ok" and proxy.requests > 3
    finally:
        proxy.close()


def test_journal_from_0_8_gets_file_history(tmp_path):
    """Suivi écrit par la 0.8 (sans table d'historique) : relu tel quel, l'historique s'ajoute ensuite."""
    import re

    # schéma de la 0.8 : le même, sans la table d'historique
    ns = {"_SCHEMA": re.sub(r"CREATE TABLE IF NOT EXISTS events \(.*?\);\nCREATE INDEX IF NOT EXISTS events_file[^;]*;\n",
                            "", J._SCHEMA, flags=re.S)}
    assert "events" not in ns["_SCHEMA"] and "CREATE TABLE IF NOT EXISTS parts" in ns["_SCHEMA"]
    path = tmp_path / "journal.db"
    db = sqlite3.connect(path)
    db.executescript(ns["_SCHEMA"])
    db.execute("ALTER TABLE files ADD COLUMN started REAL")
    db.execute("ALTER TABLE files ADD COLUMN finished REAL")
    db.execute("INSERT INTO meta VALUES('schema_version', '2')")
    db.execute("INSERT INTO files(relpath, size, mtime_ns, status, error, scan_id, updated) VALUES(?,?,?,?,?,?,?)",
               (b"illisible.bin", 5, 1, J.FAILED, "lecture source : Permission denied", 1, 0))
    db.commit()
    db.close()
    ro = J.Journal(path, readonly=True)
    assert ro.events(1) == [] and ro.file_detail(1)["error"].endswith("Permission denied")
    ro.close()
    j = J.Journal(path)
    j.run_id = "20261222-010000"
    j.add_event(1, "failed", "lecture source : Permission denied", code="EACCES", step="read")
    assert j.get_meta("schema_version") == str(J.SCHEMA_VERSION)
    ev = j.events(1)
    assert ev[0]["code"] == "EACCES" and ev[0]["run"] == "20261222-010000" and ev[0]["step"] == "read"
    for i in range(J.Journal.EVENTS_PER_FILE + 30):
        j.add_event(1, "retry", f"essai {i}")
    assert len(j.events(1)) == J.Journal.EVENTS_PER_FILE      # borné : les plus anciens s'effacent
    j.close()
