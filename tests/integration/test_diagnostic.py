"""Fichier qui ne se copie pas : fiche, historique des incidents, explication et test de lecture.

En root, les droits ne refusent jamais une lecture : le refus est alors simulé ; sous un compte
ordinaire (CI GitHub, service RPM), le test utilise de vrais droits (chmod 000).
"""

from __future__ import annotations

import errno
import os

import pytest
from fastapi.testclient import TestClient

from any2s3.core import diagnose as D
from any2s3.core import sources as S
from any2s3.web.app import create_app
from any2s3.web.store import ServerConfig, ServerDB

from ..conftest import write_file
from .test_web import PWD, H, login, profile_body

ROOT = os.geteuid() == 0


def _server(tmp_path):
    state = tmp_path / "state"
    db = ServerDB(state / "server.db")
    db.add_user("alice", PWD, "admin")
    db.close()
    return TestClient(create_app(state, ServerConfig(browse_roots=[str(tmp_path)])))


def _run(c, name):
    import time

    assert c.post(f"/api/jobs/{name}/start", json={}, headers=H).status_code == 200
    for _ in range(600):
        st = c.get(f"/api/jobs/{name}").json()
        if not st["running"] and st.get("run_id"):
            return st
        time.sleep(0.1)
    raise AssertionError("copie trop longue")


def _file_id(c, name, path, status="failed"):
    rows = c.get(f"/api/jobs/{name}/files?status={status}&q={path}").json()
    assert rows, (status, path)
    return rows[0]["id"]


@pytest.fixture
def unreadable(monkeypatch):
    """Rend un fichier illisible pour le compte du service : vrais droits, ou refus simulé en root."""
    blocked: set[str] = set()

    def make(path):
        if not ROOT:
            os.chmod(path, 0)
            return
        blocked.add(str(path))

    def restore(path):
        if not ROOT:
            os.chmod(path, 0o644)
        blocked.discard(str(path))

    if ROOT:
        real_open = os.open

        def fake_open(p, flags, *a, **kw):
            if os.fsdecode(p) in blocked:
                raise PermissionError(errno.EACCES, "Permission denied", os.fsdecode(p))
            return real_open(p, flags, *a, **kw)

        monkeypatch.setattr(S.os, "open", fake_open)   # même module os : lecture par la copie et par le test
    make.restore = restore  # type: ignore[attr-defined]
    return make


def test_unreadable_file_sheet_check_and_retry(tmp_path, s3_endpoint, bucket, unreadable):
    src = tmp_path / "src"
    for i in range(30):
        write_file(src / "rep" / f"f{i:02d}.txt", 2000 + i, i)
    bad = src / "rep" / "secret.bin"
    write_file(bad, 5000, 99)
    unreadable(bad)
    with _server(tmp_path) as c:
        login(c, "alice")
        c.put("/api/profiles/p", json=profile_body(src, s3_endpoint, bucket), headers=H)
        st = _run(c, "p")
        assert st["counts"]["done"]["files"] == 30 and st["counts"]["failed"]["files"] == 1, st["counts"]

        fid = _file_id(c, "p", "secret")
        d = c.get(f"/api/jobs/p/files/{fid}").json()
        assert d["file"]["source_path"] == str(bad) and d["file"]["status"] == "failed"
        assert d["file"]["mode"].startswith("-")                         # droits relevés au scan
        failed = [e for e in d["events"] if e["kind"] == "failed"]
        assert failed and failed[-1]["code"] == "EACCES" and failed[-1]["run"] == st["run_id"]
        assert failed[-1]["step"] in ("read", "start")
        diag = d["diagnosis"]
        assert diag["title"] == "Lecture refusée au compte du service"
        me = D.service_identity()["user"]
        assert f"setfacl -m u:{me}:r" in diag["advice"] and str(bad) in diag["advice"]

        r = c.post(f"/api/jobs/p/files/{fid}/check", headers=H).json()
        assert r["ok"] is False and r["code"] == "EACCES", r
        assert [s["label"] for s in r["steps"]][-1] == "Ouverture en lecture"
        assert r["diagnosis"]["title"] == "Lecture refusée au compte du service"

        unreadable.restore(bad)                                         # l'admin corrige les droits
        r = c.post(f"/api/jobs/p/files/{fid}/check", headers=H).json()
        assert r["ok"] is True and r["steps"][-1]["label"] == "Lecture du contenu", r
        assert c.post(f"/api/jobs/p/files/{fid}/retry", headers=H).status_code == 200
        st = _run(c, "p")
        assert st["counts"]["done"]["files"] == 31 and "failed" not in st["counts"], st["counts"]
        d = c.get(f"/api/jobs/p/files/{fid}").json()
        kinds = [e["kind"] for e in d["events"]]
        # échec, nouvelle passe sur les échecs en fin de copie (échec), deux tests, puis copie réussie
        assert kinds == ["failed", "failed", "check", "check", "ok"], kinds
        assert d["events"][-1]["message"] == "copié après 2 échec(s)" and d["diagnosis"] is None
        assert c.get("/api/jobs/p/files/999999").status_code == 404


def test_io_error_and_blocked_directory(tmp_path, s3_endpoint, bucket, monkeypatch):
    src = tmp_path / "src"
    write_file(src / "a" / "b" / "abime.bin", 3000, 1)
    write_file(src / "ok.bin", 3000, 2)
    # erreur d'entrée/sortie sur les descripteurs ouverts sur abime.bin, tant qu'ils sont ouverts
    # (un numéro libéré est réutilisé par un autre fichier : il ne doit pas hériter de l'erreur)
    real_pread, real_preadv, real_open, real_close = os.pread, os.preadv, os.open, os.close
    broken: set[int] = set()

    def opening(p, flags, *a, **kw):
        fd = real_open(p, flags, *a, **kw)
        if os.fsdecode(p).endswith("abime.bin"):
            broken.add(fd)
        return fd

    def closing(fd):
        broken.discard(fd)
        return real_close(fd)

    def pread(fd, n, off):
        if fd in broken:
            raise OSError(errno.EIO, "Input/output error")
        return real_pread(fd, n, off)

    def preadv(fd, bufs, off):
        if fd in broken:
            raise OSError(errno.EIO, "Input/output error")
        return real_preadv(fd, bufs, off)

    monkeypatch.setattr(S.os, "open", opening)
    monkeypatch.setattr(S.os, "close", closing)
    monkeypatch.setattr(S.os, "pread", pread)
    monkeypatch.setattr(S.os, "preadv", preadv)
    with _server(tmp_path) as c:
        login(c, "alice")
        c.put("/api/profiles/p", json=profile_body(src, s3_endpoint, bucket), headers=H)
        st = _run(c, "p")
        assert st["counts"]["failed"]["files"] == 1, st["counts"]
        fid = _file_id(c, "p", "abime")
        d = c.get(f"/api/jobs/p/files/{fid}").json()
        assert d["events"][-1]["code"] == "EIO" and "dd if=" in d["diagnosis"]["advice"]
        r = c.post(f"/api/jobs/p/files/{fid}/check", headers=H).json()
        assert r["ok"] is False and r["code"] == "EIO" and r["steps"][-1]["label"] == "Lecture du contenu"

        # répertoire parent non traversable : le test de lecture le nomme
        monkeypatch.setattr(D.os, "access", lambda p, m: not os.fsdecode(p).endswith("/a/b"))
        r = c.post(f"/api/jobs/p/files/{fid}/check", headers=H).json()
        assert r["code"] == "EACCES" and r["steps"][0]["label"] == "Répertoires parents"
        assert r["steps"][0]["detail"].startswith(str(src / "a" / "b")), r["steps"][0]


def test_vanished_and_excluded_files_are_explained(tmp_path, s3_endpoint, bucket):
    src = tmp_path / "src"
    write_file(src / "garde.bin", 100, 1)
    write_file(src / "part.bin", 100, 2)
    (src / "fifo").parent.mkdir(exist_ok=True)
    os.mkfifo(src / "tube")
    with _server(tmp_path) as c:
        login(c, "alice")
        body = profile_body(src, s3_endpoint, bucket)
        c.put("/api/profiles/p", json=body, headers=H)
        _run(c, "p")
        fid = _file_id(c, "p", "tube", status="excluded")
        d = c.get(f"/api/jobs/p/files/{fid}").json()
        assert d["diagnosis"]["title"].startswith("Fichier spécial")


def test_s3_source_object_check(tmp_path, s3_endpoint, s3, bucket):
    s3.put_object(Bucket=bucket, Key="ancien/a.bin", Body=b"x" * 3000)
    s3.put_object(Bucket=bucket, Key="ancien/b.bin", Body=b"y" * 2500)
    with _server(tmp_path) as c:
        login(c, "alice")
        body = profile_body(tmp_path, s3_endpoint, bucket)
        body["source"] = {"type": "s3", "s3": {"endpoint": s3_endpoint, "bucket": bucket, "prefix": "ancien/",
                                               "credentials": "env"}}
        c.put("/api/profiles/s", json=body, headers=H)
        st = _run(c, "s")
        assert st["counts"]["done"]["files"] == 2, st["counts"]
        fid = _file_id(c, "s", "a.bin", status="done")
        r = c.post(f"/api/jobs/s/files/{fid}/check", headers=H).json()
        assert r["ok"] is True and r["path"] == f"s3://{bucket}/ancien/a.bin", r
        s3.delete_object(Bucket=bucket, Key="ancien/a.bin")
        r = c.post(f"/api/jobs/s/files/{fid}/check", headers=H).json()
        assert r["ok"] is False and r["code"] == "ENOENT" and r["diagnosis"]["title"] == "Fichier disparu depuis le scan"
