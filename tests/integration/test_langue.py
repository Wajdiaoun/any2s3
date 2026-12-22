"""Anglais de bout en bout : réponses de l'API dans la langue de l'utilisateur, journaux d'une tâche
dans la langue de son profil, français par défaut (comportement des versions précédentes)."""

from __future__ import annotations

import errno
import os
import re
import time

from fastapi.testclient import TestClient

from any2s3.core import sources as S
from any2s3.web.app import create_app
from any2s3.web.store import ServerConfig, ServerDB

from ..conftest import write_file
from .test_web import PWD, H, login, profile_body

# mots qui trahissent un message resté en français dans un texte anglais
FRENCH = re.compile(r"[àâçéèêëîïôùûœ]|\b(fichiers?|copiés?|échecs?|lancement|tâche|reprise|identiques?|"
                    r"envoyés?|exclus|reportés|étape|planning|débit|source introuvable|terminé)\b", re.I)


def _server(tmp_path):
    state = tmp_path / "state"
    db = ServerDB(state / "server.db")
    db.add_user("alice", PWD, "admin")
    db.add_user("bob", PWD, "admin")
    db.close()
    return TestClient(create_app(state, ServerConfig(browse_roots=[str(tmp_path)])))


def _run(c, name):
    assert c.post(f"/api/jobs/{name}/start", json={}, headers=H).status_code == 200
    for _ in range(600):
        st = c.get(f"/api/jobs/{name}").json()
        if not st["running"] and st.get("run_id"):
            return st
        time.sleep(0.1)
    raise AssertionError("copie trop longue")


def _broken_reads(monkeypatch, name):
    """Erreur d'entrée/sortie à chaque lecture du fichier « name »."""
    real_open, real_close, real_pread, real_preadv = os.open, os.close, os.pread, os.preadv
    broken: set[int] = set()

    def opening(p, flags, *a, **kw):
        fd = real_open(p, flags, *a, **kw)
        if os.fsdecode(p).endswith(name):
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


def test_api_answers_in_the_user_language(tmp_path, s3_endpoint, bucket):
    src = tmp_path / "src"
    write_file(src / "a.bin", 1000, 1)
    with _server(tmp_path) as c:
        # avant connexion : la langue du navigateur
        r = c.post("/api/auth/login", json={"username": "alice", "password": "faux"},
                   headers={**H, "Accept-Language": "en-US,en;q=0.9"})
        assert r.status_code == 401 and r.json()["detail"] == "wrong user name or password"
        r = c.post("/api/auth/login", json={"username": "alice", "password": "faux"}, headers=H)
        assert r.json()["detail"] == "identifiant ou mot de passe incorrect"

        login(c, "alice")
        assert c.get("/api/auth/me").json()["lang"] is None
        # choix enregistré : il l'emporte sur le navigateur, même pour un téléchargement
        r = c.put("/api/auth/me", json={"lang": "en"}, headers=H)
        assert r.status_code == 200 and r.json()["lang"] == "en"
        assert c.put("/api/auth/me", json={"lang": "de"}, headers=H).status_code == 422
        assert c.get("/api/auth/me", headers={"Accept-Language": "fr-FR"}).json()["lang"] == "en"
        r = c.get("/api/profiles/absent", headers={"Accept-Language": "fr-FR"})
        assert r.status_code == 404 and r.json()["detail"] == "unknown profile: absent"

        # validation d'un profil
        body = profile_body(src, s3_endpoint, bucket)
        body["copy"]["part_size"] = "1MiB"
        r = c.put("/api/profiles/p", json=body, headers=H)
        assert r.status_code == 422 and "part_size must be at least 5MiB" in r.text, r.text
        body = profile_body(src, s3_endpoint, bucket, rate="20")
        r = c.put("/api/profiles/p", json=body, headers=H)
        assert r.status_code == 422 and "far too slow" in r.text, r.text

        # test du profil (dans un fil à part : il garde la langue de la requête)
        body = profile_body(src, s3_endpoint, bucket)
        assert c.put("/api/profiles/p", json=body, headers=H).status_code == 200
        t = c.post("/api/profiles/p/test", json={}, headers=H).json()
        for _ in range(300):
            t = c.get(f"/api/tests/{t['id']}").json()
            if t.get("finished"):
                break
            time.sleep(0.1)
        labels = [s["label"] for s in t["steps"]]
        assert labels[0] == "Source: readable directory" and "Bucket access (read)" in labels, labels
        text = " ".join(s["label"] + " " + s["detail"] + " " + s["hint"] for s in t["steps"])
        assert not FRENCH.search(text), text

        # une autre personne garde le français ; sans choix, son navigateur décide
        login(c, "bob")
        assert c.get("/api/profiles/absent").json()["detail"] == "profil inconnu : absent"
        assert c.get("/api/profiles/absent", headers={"Accept-Language": "en"}).json()["detail"] == \
            "unknown profile: absent"
        assert c.put("/api/auth/me", json={"lang": None}, headers=H).json()["lang"] is None


def test_job_logs_follow_the_profile_language(tmp_path, s3_endpoint, bucket, monkeypatch):
    src = tmp_path / "src"
    write_file(src / "ok.bin", 3000, 1)
    write_file(src / "abime.bin", 3000, 2)
    os.symlink("ok.bin", src / "lien")
    _broken_reads(monkeypatch, "abime.bin")
    with _server(tmp_path) as c:
        login(c, "alice")
        for name, lang in (("en", "en"), ("fr", None)):
            body = profile_body(src, s3_endpoint, bucket, retries=1)
            body["destination"]["prefix"] = f"{name}/"
            body["logs"] = {"level": "files", **({"lang": lang} if lang else {})}
            body["resilience"] = {"retry_passes": 0}
            assert c.put(f"/api/profiles/{name}", json=body, headers=H).status_code == 200, name

        st = _run(c, "en")
        assert st["status"] == "failed", st
        text = c.get(f"/api/jobs/en/log/download?run={st['run_id']}").text
        assert "copied: ok.bin" in text, text
        assert "end:" in text and "run " in text
        messages = [line.split(" : ", 1)[1] for line in text.splitlines() if " : " in line]
        leftovers = [m for m in messages if FRENCH.search(m)]
        assert not leftovers, "\n".join(leftovers)

        # la fiche d'un fichier : historique enregistré en anglais, explication dans la langue de l'utilisateur
        excluded = c.get("/api/jobs/en/files?status=excluded").json()
        assert excluded[0]["error"] == "symbolic link skipped (follow_symlinks: false)"
        failed = c.get("/api/jobs/en/files?status=failed").json()
        assert [f["path"] for f in failed] == ["abime.bin"]
        sheet = c.get(f"/api/jobs/en/files/{failed[0]['id']}").json()
        assert sheet["diagnosis"]["title"] == "Erreur d'entrée/sortie en lisant le fichier"
        assert "lecture source" not in str(sheet["events"]) and "source read" in str(sheet["events"])
        c.put("/api/auth/me", json={"lang": "en"}, headers=H)
        sheet = c.get(f"/api/jobs/en/files/{failed[0]['id']}").json()
        assert sheet["diagnosis"]["title"] == "Input/output error while reading the file"
        assert sheet["file"]["status_label"] == "failed"
        st = c.get("/api/jobs/en").json()
        assert st["phase_label"] == "finished" or not FRENCH.search(st.get("phase_label") or "")
        csv = c.get("/api/jobs/en/files.csv").text
        assert csv.splitlines()[0].startswith("status;path;S3 key;size")
        c.put("/api/auth/me", json={"lang": "fr"}, headers=H)

        # sans langue dans le profil : français, comme avant
        st = _run(c, "fr")
        text = c.get(f"/api/jobs/fr/log/download?run={st['run_id']}").text
        assert "copié : ok.bin" in text and "fin : terminé avec des échecs" in text, text
        assert "copied:" not in text
        excluded = c.get("/api/jobs/fr/files?status=excluded").json()
        assert excluded[0]["error"] == "lien symbolique ignoré (follow_symlinks: false)"
