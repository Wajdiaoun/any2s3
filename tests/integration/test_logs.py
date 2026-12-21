"""Journaux d'activité de très grosses copies : découpés, compressés, relus et cherchés dans tous les
lancements (ici à petite échelle : fichiers de 64 Kio pour provoquer beaucoup de rotations)."""

from __future__ import annotations

import gzip
import time

from fastapi.testclient import TestClient

from any2s3.web.app import create_app
from any2s3.web.store import ServerConfig, ServerDB

from ..conftest import write_file
from .test_web import PWD, H, login, profile_body

N = 3000


def _server(tmp_path):
    state = tmp_path / "state"
    db = ServerDB(state / "server.db")
    db.add_user("alice", PWD, "admin")
    db.close()
    return TestClient(create_app(state, ServerConfig(browse_roots=[str(tmp_path)])))


def _run(c, name, **start):
    assert c.post(f"/api/jobs/{name}/start", json=start, headers=H).status_code == 200
    for _ in range(1200):
        st = c.get(f"/api/jobs/{name}").json()
        if not st["running"] and st.get("run_id"):
            return st
        time.sleep(0.1)
    raise AssertionError("copie trop longue")


def _source(tmp_path):
    src = tmp_path / "src"
    for i in range(N):
        write_file(src / f"d{i % 20:02d}" / f"f{i:05d}.txt", 200, i)
    return src


def test_big_run_logs_rotate_compress_and_stay_searchable(tmp_path, s3_endpoint, bucket):
    src = _source(tmp_path)
    logs_dir = tmp_path / "state" / "jobs" / "p" / "logs"
    with _server(tmp_path) as c:
        login(c, "alice")
        body = profile_body(src, s3_endpoint, bucket, workers=8)
        body["logs"] = {"level": "files", "max_size": "64KiB", "max_files": 100}
        assert c.put("/api/profiles/p", json=body, headers=H).status_code == 200
        first = _run(c, "p")["run_id"]
        gz = sorted(logs_dir.glob(f"{first}.log.*.gz"))
        assert len(gz) >= 4, [p.name for p in logs_dir.iterdir()]
        assert not list(logs_dir.glob(f"{first}.log.[0-9]")), "rotation non compressée"
        raw = sum(len(gzip.decompress(p.read_bytes())) for p in gz)
        assert sum(p.stat().st_size for p in gz) * 3 < raw          # vraiment compressé

        # le lancement se télécharge en un seul journal, décompressé, dans l'ordre
        text = c.get(f"/api/jobs/p/log/download?run={first}").text
        copied = [line for line in text.splitlines() if " : copié : " in line]
        assert len(copied) == N, len(copied)
        stamps = [line[:19] for line in text.splitlines() if line[:4].isdigit()]
        assert stamps == sorted(stamps)

        # un fichier copié au tout début (dans un fichier compressé) se retrouve
        r = c.get(f"/api/jobs/p/log?run={first}&q=f00003.txt").json()
        assert any("f00003.txt" in line["msg"] for line in r["lines"]), r["lines"][:3]
        r = c.get(f"/api/jobs/p/log?run={first}&limit=1000").json()
        assert len(r["lines"]) == 1000 and r["truncated"]

        # second lancement : rien à recopier, une ligne « identique » ou rien selon le niveau
        time.sleep(1.1)
        mid = time.strftime("%Y-%m-%dT%H:%M:%S")
        time.sleep(1.1)
        c.post("/api/jobs/p/reset", json={}, headers=H)
        second = _run(c, "p")["run_id"]
        assert second != first

        # recherche dans tous les lancements
        r = c.get("/api/jobs/p/log/search?q=f00007.txt").json()
        runs = {line["run"] for line in r["lines"] if "f00007.txt" in line["msg"]}
        assert runs == {first, second}, r
        assert r["runs_searched"] == 2
        r = c.get(f"/api/jobs/p/log/search?q=f00007.txt&since={mid}").json()
        assert {line["run"] for line in r["lines"]} == {second}, r
        r = c.get(f"/api/jobs/p/log/search?q=f00007.txt&until={mid}").json()
        assert {line["run"] for line in r["lines"]} == {first}, r
        r = c.get("/api/jobs/p/log/search?level=error").json()
        assert r["lines"] == []

        # export : toutes les lignes trouvées, du plus ancien au plus récent, avec le lancement
        exp = c.get("/api/jobs/p/log/search.txt?q=.txt").text.splitlines()
        assert len(exp) >= 2 * N - 5, len(exp)
        assert exp[0].startswith(first) and exp[-1].startswith(second)


def test_log_size_limits(tmp_path, s3_endpoint, bucket):
    src = _source(tmp_path)
    logs_dir = tmp_path / "state" / "jobs" / "p" / "logs"
    with _server(tmp_path) as c:
        login(c, "alice")
        body = profile_body(src, s3_endpoint, bucket, workers=8)
        body["logs"] = {"level": "files", "max_size": "64KiB", "max_files": 3, "compress": False}
        assert c.put("/api/profiles/p", json=body, headers=H).status_code == 200
        run = _run(c, "p")["run_id"]
        files = sorted(p.name for p in logs_dir.glob(f"{run}.log*"))
        assert files == [f"{run}.log", f"{run}.log.1", f"{run}.log.2"], files
        assert all(p.stat().st_size <= 70 * 1024 for p in logs_dir.glob(f"{run}.log*"))
        r = c.get(f"/api/jobs/p/log?run={run}&q=copié").json()
        assert r["lines"]
        body["logs"]["max_size"] = "10KiB"
        r = c.put("/api/profiles/p", json=body, headers=H)
        assert r.status_code == 422 and "64KiB" in r.text


def test_cli_run_uses_the_same_rotation(tmp_path, s3_endpoint, bucket):
    import subprocess
    import sys

    import yaml

    src = tmp_path / "src"
    for i in range(800):
        write_file(src / f"f{i:04d}.txt", 100, i)
    prof = {"name": "cli", "source": {"path": str(src)},
            "destination": {"endpoint": s3_endpoint, "bucket": bucket, "prefix": "cli/", "credentials": "env"},
            "logs": {"level": "files", "max_size": "64KiB", "max_files": 50}}
    f = tmp_path / "cli.yaml"
    f.write_text(yaml.safe_dump(prof), encoding="utf-8")
    out = subprocess.run([sys.executable, "-m", "any2s3.cli", "--state-dir", str(tmp_path / "st"), "run", str(f),
                          "--no-progress"], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    logs = list((tmp_path / "st" / "jobs" / "cli" / "logs").glob("*.log*"))
    assert any(p.name.endswith(".gz") for p in logs), [p.name for p in logs]
