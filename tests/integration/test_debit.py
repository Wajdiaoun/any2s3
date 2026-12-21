"""Débit et planning pendant une copie : l'interface doit toujours répondre.

Cas réel (nfs2s3 0.6.0, VM 1 vCPU) : « 20 » saisi sans unité dans le débit (20 octets/s), puis
planning ou pause pendant la copie → interface figée, 504 derrière nginx. Les fils d'envoi tournaient
en boucle dans le limiteur en gardant son verrou.
"""

from __future__ import annotations

import os
import time

from any2s3.web.app import create_app
from any2s3.web.store import ServerConfig, ServerDB
from fastapi.testclient import TestClient

from ..conftest import write_file
from .test_web import PWD, H, login, profile_body


def _server(tmp_path):
    state = tmp_path / "state"
    db = ServerDB(state / "server.db")
    db.add_user("alice", PWD, "admin")
    db.close()
    return TestClient(create_app(state, ServerConfig(browse_roots=[str(tmp_path)])))


def _timed(fn, *a, **kw):
    t0 = time.monotonic()
    r = fn(*a, **kw)
    return r, time.monotonic() - t0


def test_very_low_rate_keeps_interface_responsive(tmp_path, s3_endpoint, bucket):
    src = tmp_path / "src"
    for i in range(200):
        write_file(src / f"f{i:03d}.txt", 15_000, i)
    with _server(tmp_path) as c:
        login(c, "alice")
        body = profile_body(src, s3_endpoint, bucket, workers=8)
        assert c.put("/api/profiles/dd", json=body, headers=H).status_code == 200
        # profil écrit avant cette version : « 20 » sans unité, soit 20 octets/s (accepté au chargement)
        prof = tmp_path / "state" / "profiles" / "dd.yaml"
        prof.write_text(prof.read_text(encoding="utf-8").replace("copy:\n", "copy:\n  rate: '20'\n", 1), encoding="utf-8")
        assert c.post("/api/jobs/dd/start", json={}, headers=H).status_code == 200
        deadline = time.time() + 30
        while c.get("/api/jobs/dd").json().get("phase") != "copy":
            assert time.time() < deadline
            time.sleep(0.2)
        time.sleep(1.5)                                    # les envois attendent leurs jetons
        cpu0, t0 = os.times(), time.monotonic()
        time.sleep(2)
        cpu = (os.times().user + os.times().system) - (cpu0.user + cpu0.system)
        assert cpu / (time.monotonic() - t0) < 0.5, f"processeur occupé à {cpu / 2:.0%} par des envois en attente"

        for method, path, payload in (
            ("put", "/api/profiles/dd/schedule", {"windows": [{"days": ["mon-sun"], "from": "00:00", "to": "24:00",
                                                                "rate": "pause"}]}),
            ("post", "/api/jobs/dd/resume", {}),
            ("post", "/api/jobs/dd/pause", {}),
            ("post", "/api/jobs/dd/resume", {}),
            ("put", "/api/profiles/dd/schedule", {"windows": []}),
        ):
            r, secs = _timed(getattr(c, method), path, json=payload, headers=H)
            assert r.status_code == 200, (path, r.text)
            assert secs < 1.0, f"{path} : {secs:.1f} s"

        # débit hors plages corrigé pendant la copie, depuis la page du profil : appliqué tout de suite
        body["copy"]["rate"] = "50MB/s"
        r, secs = _timed(c.put, "/api/profiles/dd", json=body, headers=H)
        assert r.status_code == 200 and r.json()["applied_to_running_job"] is True and secs < 1.0, r.text
        deadline = time.time() + 60
        while c.get("/api/jobs/dd").json()["running"]:
            assert time.time() < deadline, "la copie ne repart pas au nouveau débit"
            time.sleep(0.3)
        st = c.get("/api/jobs/dd").json()
        assert st["counts"]["done"]["files"] == 200, st["counts"]


def test_rate_without_unit_is_refused_with_advice(tmp_path, s3_endpoint, bucket):
    src = tmp_path / "src"
    write_file(src / "a.txt", 10, 1)
    with _server(tmp_path) as c:
        login(c, "alice")
        body = profile_body(src, s3_endpoint, bucket, rate="20")
        r = c.put("/api/profiles/p", json=body, headers=H)
        assert r.status_code == 422, r.text
        d = r.json()["detail"][0]
        assert d["loc"] == "copy.rate" and "unité oubliée" in d["msg"] and "20Mo/s" in d["msg"]
        body["copy"]["rate"] = "20Mo/s"                     # unités françaises acceptées
        assert c.put("/api/profiles/p", json=body, headers=H).status_code == 200
        r = c.put("/api/profiles/p/schedule", json={"windows": [{"days": ["mon"], "from": "08:00", "to": "19:00",
                                                                 "rate": "5"}]}, headers=H)
        assert r.status_code == 422 and r.json()["detail"][0]["loc"] == "schedule.windows.0.rate", r.text
        r = c.put("/api/profiles/p/schedule", json={"windows": [{"days": ["mon"], "from": "08:00", "to": "19:00",
                                                                 "rate": "500Ko/s"}]}, headers=H)
        assert r.status_code == 200, r.text


def test_only_rate_and_schedule_change_while_running(tmp_path, s3_endpoint, bucket):
    src = tmp_path / "src"
    for i in range(20):
        write_file(src / f"f{i}.bin", 200_000, i)
    with _server(tmp_path) as c:
        login(c, "alice")
        body = profile_body(src, s3_endpoint, bucket, rate="100KB/s", workers=1, part_concurrency=1)
        c.put("/api/profiles/p", json=body, headers=H)
        c.post("/api/jobs/p/start", json={}, headers=H)
        other = {**body, "destination": {**body["destination"], "prefix": "ailleurs/"}}
        r = c.put("/api/profiles/p", json=other, headers=H)
        assert r.status_code == 409 and "seuls le débit et le planning" in r.json()["detail"], r.text
        body["copy"]["rate"] = ""
        body["copy"].pop("rate")
        r = c.put("/api/profiles/p", json=body, headers=H)
        assert r.status_code == 200 and r.json()["applied_to_running_job"] is True, r.text
        c.post("/api/jobs/p/stop", headers=H)
