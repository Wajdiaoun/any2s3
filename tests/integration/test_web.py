"""API web : droits, sécurité, profils, secrets, cycle de vie d'une tâche contre S3."""

from __future__ import annotations

import os
import time

import pytest
import yaml
from fastapi.testclient import TestClient

from any2s3.web.app import create_app
from any2s3.web.store import ServerConfig, ServerDB

from ..conftest import free_port, write_file

MiB = 1 << 20
H = {"X-Requested-With": "any2s3"}
PWD = "motdepasse-solide"


@pytest.fixture
def server(tmp_path):
    state = tmp_path / "state"
    db = ServerDB(state / "server.db")
    for user, role in (("alice", "admin"), ("olivier", "operator"), ("victor", "viewer")):
        db.add_user(user, PWD, role)
    db.close()
    cfg = ServerConfig(browse_roots=[str(tmp_path / "racine")])
    (tmp_path / "racine" / "projets" / "2024").mkdir(parents=True)
    app = create_app(state, cfg)
    with TestClient(app) as c:
        yield c, tmp_path


def login(c, user):
    c.cookies.clear()
    r = c.post("/api/auth/login", json={"username": user, "password": PWD}, headers=H)
    assert r.status_code == 200, r.text
    return c


def profile_body(src, endpoint, bucket, **copy):
    return {"source": {"path": str(src)},
            "destination": {"endpoint": endpoint, "bucket": bucket, "prefix": "web/", "credentials": "env"},
            "copy": {"workers": 2, "part_size": "5MiB", "multipart_threshold": "8MiB", "memory_budget": "64MiB",
                     **copy}}


def wait_done(c, name, timeout=60):
    t0 = time.time()
    while True:
        st = c.get(f"/api/jobs/{name}").json()
        if not st["running"]:
            return st
        assert time.time() - t0 < timeout
        time.sleep(0.2)


def wait_copying(c, name, timeout=60):
    """Attend que l'envoi ait vraiment commencé (une machine lente met plusieurs secondes à se connecter)."""
    t0 = time.time()
    while True:
        st = c.get(f"/api/jobs/{name}").json()
        if st.get("phase") == "copy" and st.get("progress_bytes", 0) > 0:
            return st
        assert st["running"] and time.time() - t0 < timeout, st
        time.sleep(0.1)


# ------------------------------------------------------------------ sécurité
def test_auth_roles_and_csrf(server):
    c, _ = server
    assert c.get("/api/profiles").status_code == 401
    r = c.post("/api/auth/login", json={"username": "alice", "password": PWD})
    assert r.status_code == 403  # pas d'en-tête anti-CSRF
    r = c.post("/api/auth/login", json={"username": "alice", "password": "faux-mot-de-passe"}, headers=H)
    assert r.status_code == 401
    login(c, "alice")
    assert c.get("/api/auth/me").json()["role"] == "admin"
    cookie = r.headers.get("set-cookie", "") or ""
    r = c.post("/api/auth/login", json={"username": "alice", "password": PWD}, headers=H)
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "samesite=strict" in sc
    assert r.headers["x-frame-options"] == "DENY" and "default-src 'self'" in r.headers["content-security-policy"]

    login(c, "victor")
    assert c.get("/api/profiles").status_code == 200
    assert c.put("/api/profiles/x", json={}, headers=H).status_code == 403
    assert c.get("/api/secrets").status_code == 403
    login(c, "olivier")
    assert c.get("/api/secrets").status_code == 200
    assert c.put("/api/secrets/s", json={"kind": "s3", "access_key": "a", "secret_key": "b"}, headers=H).status_code == 403
    assert c.get("/api/users").status_code == 403
    c.post("/api/auth/logout", headers=H)
    assert c.get("/api/auth/me").status_code == 401


def test_login_lockout(server):
    c, _ = server
    for _ in range(5):
        assert c.post("/api/auth/login", json={"username": "victor", "password": "mauvais"}, headers=H).status_code == 401
    r = c.post("/api/auth/login", json={"username": "victor", "password": PWD}, headers=H)
    assert r.status_code == 429


# ------------------------------------------------------------------ profils
def test_profiles_crud_import_export(server, s3_endpoint, bucket):
    c, tmp = server
    login(c, "olivier")
    body = profile_body(tmp / "racine", s3_endpoint, bucket)
    r = c.put("/api/profiles/projets", json=body, headers=H)
    assert r.status_code == 200, r.text
    assert c.get("/api/profiles/projets").json()["destination"]["prefix"] == "web/"
    names = [p["name"] for p in c.get("/api/profiles").json()]
    assert names == ["projets"]

    bad = {**body, "copy": {"workers": 0, "typo": 1}}
    r = c.put("/api/profiles/projets", json=bad, headers=H)
    assert r.status_code == 422
    locs = {d["loc"] for d in r.json()["detail"]}
    assert "copy.workers" in locs and "copy.typo" in locs

    exported = c.get("/api/profiles/projets/export").text
    assert yaml.safe_load(exported)["name"] == "projets"
    r = c.post("/api/profiles/import", json={"yaml": exported}, headers=H)
    assert r.status_code == 409
    r = c.post("/api/profiles/import", json={"yaml": exported.replace("name: projets", "name: copie")}, headers=H)
    assert r.status_code == 200
    assert c.post("/api/profiles/import", json={"yaml": "a: [1"}, headers=H).status_code == 422
    assert c.delete("/api/profiles/copie", headers=H).status_code == 200
    assert c.get("/api/profiles/copie").status_code == 404
    assert c.get("/api/profiles/..%2Fetc").status_code in (404, 422)

    # test de connexion en arrière-plan, suivi étape par étape
    r = c.post("/api/profiles/projets/test", headers=H)
    assert r.status_code == 200
    tid = r.json()["id"]
    assert [s["id"] for s in r.json()["steps"]][:3] == ["source", "endpoint", "proxy"]
    t0 = time.time()
    while not (res := c.get(f"/api/tests/{tid}").json())["done"]:
        assert time.time() - t0 < 30
        time.sleep(0.1)
    steps = {s["id"]: s for s in res["steps"]}
    assert res["ok"], res
    assert steps["tcp"]["status"] == "ok" and steps["bucket"]["status"] == "ok"
    assert "ETag = MD5" in steps["write"]["detail"]
    assert c.get("/api/tests/inconnu").status_code == 404

    # port fermé : échec immédiat et conseil, sans attendre les délais S3
    closed = f"http://127.0.0.1:{free_port()}"
    c.put("/api/profiles/ferme", json=profile_body(tmp / "racine", closed, bucket), headers=H)
    t0 = time.time()
    res = c.post("/api/profiles/ferme/test?wait=true", headers=H).json()
    assert time.time() - t0 < 10
    steps = {s["id"]: s for s in res["steps"]}
    assert not res["ok"] and steps["tcp"]["status"] == "fail"
    assert "fermé" in steps["tcp"]["detail"] and "any2s3 lui-même" in steps["tcp"]["hint"]
    assert steps["bucket"]["status"] == "skip"
    c.delete("/api/profiles/ferme", headers=H)


def test_secrets_are_write_only(server):
    c, _ = server
    login(c, "alice")
    r = c.put("/api/secrets/s3-prod", json={"kind": "s3", "access_key": "AK", "secret_key": "TOP-SECRET"}, headers=H)
    assert r.status_code == 200
    listing = c.get("/api/secrets")
    assert listing.json() == [{"name": "s3-prod"}] and "TOP-SECRET" not in listing.text
    assert c.put("/api/secrets/x", json={"kind": "s3", "access_key": "a"}, headers=H).status_code == 422
    assert c.delete("/api/secrets/s3-prod", headers=H).status_code == 200
    audit = c.get("/api/audit").json()
    assert {"secret_set", "secret_delete"} <= {a["action"] for a in audit}
    assert "TOP-SECRET" not in str(audit)


# ------------------------------------------------------------------ tâches
def test_job_lifecycle(server, s3_endpoint, bucket, s3):
    c, tmp = server
    src = tmp / "src"
    for i in range(20):
        write_file(src / f"f{i}.txt", 1000 + i, i)
    write_file(src / "gros.bin", 12 * MiB, 99)
    login(c, "olivier")
    assert c.put("/api/profiles/web", json=profile_body(src, s3_endpoint, bucket), headers=H).status_code == 200

    r = c.post("/api/jobs/web/start", json={}, headers=H)
    assert r.status_code == 200
    st = wait_done(c, "web")
    assert st["status"] == "completed", st
    assert st["counts"]["done"]["files"] == 21
    assert len(s3.list_objects_v2(Bucket=bucket, Prefix="web/")["Contents"]) == 21
    assert c.get("/api/jobs/web/files?status=failed").json() == []
    summary = [p for p in c.get("/api/profiles").json() if p["name"] == "web"][0]
    assert summary["job"]["status"] == "completed"


def test_job_pause_resume_stop(server, s3_endpoint, bucket):
    c, tmp = server
    src = tmp / "src"
    write_file(src / "gros.bin", 40 * MiB, 1)
    login(c, "olivier")
    c.put("/api/profiles/lent", json=profile_body(src, s3_endpoint, bucket, rate="4MiB/s", workers=1, part_concurrency=1), headers=H)
    c.post("/api/jobs/lent/start", json={}, headers=H)
    assert c.post("/api/jobs/lent/start", json={}, headers=H).status_code == 409
    wait_copying(c, "lent")
    r = c.post("/api/jobs/lent/pause", headers=H)
    assert r.status_code == 200, (r.text, c.get("/api/jobs/lent").json())
    st = r.json()
    assert st["status"] == "paused" and st["rate_limit"] == 0
    # les parts en cours se terminent (au débit fixé), puis plus rien ne part, bien avant la fin du fichier
    p1, t0 = -1, time.time()
    while (now := c.get("/api/jobs/lent").json())["progress_bytes"] != p1:
        assert time.time() - t0 < 30
        p1 = now["progress_bytes"]
        time.sleep(2)
    assert p1 < now["total_bytes"]
    st = c.post("/api/jobs/lent/resume", headers=H).json()
    assert st["status"] in ("throttled", "running") and not st["paused"]
    c.post("/api/jobs/lent/stop", headers=H)
    st = wait_done(c, "lent")
    assert st["status"] == "interrupted"
    assert c.put("/api/profiles/lent", json=profile_body(src, s3_endpoint, bucket), headers=H).status_code == 200
    assert c.post("/api/jobs/lent/pause", headers=H).status_code == 409
    actions = [a["action"] for a in (login(c, "alice").get("/api/audit").json())]
    assert {"job_start", "job_pause", "job_resume", "job_stop"} <= set(actions)


def test_schedule_changed_while_running(server, s3_endpoint, bucket):
    """Le planning se modifie pendant la copie et s'applique immédiatement (sans arrêter la tâche)."""
    c, tmp = server
    src = tmp / "src"
    write_file(src / "gros.bin", 40 * MiB, 2)
    login(c, "olivier")
    c.put("/api/profiles/plan", json=profile_body(src, s3_endpoint, bucket, rate="4MiB/s", workers=1, part_concurrency=1), headers=H)
    c.post("/api/jobs/plan/start", json={}, headers=H)
    wait_copying(c, "plan")
    assert c.put("/api/profiles/plan", json=profile_body(src, s3_endpoint, bucket), headers=H).status_code == 409
    pause = {"timezone": "UTC", "windows": [{"days": ["all"], "from": "00:00", "to": "00:00", "rate": "pause"}]}
    r = c.put("/api/profiles/plan/schedule", json=pause, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["applied_to_running_job"] is True
    st = c.get("/api/jobs/plan").json()
    assert st["status"] == "scheduled_pause" and st["rate_limit"] == 0
    assert c.get("/api/profiles/plan").json()["schedule"]["windows"][0]["rate"] == "pause"
    summary = [p for p in c.get("/api/profiles").json() if p["name"] == "plan"][0]
    assert summary["schedule"]["windows"][0]["from"] == "00:00" and summary["rate"] == "4MiB/s"
    # plage invalide refusée, planning inchangé
    bad = {"windows": [{"days": ["lundi"], "from": "25:00", "to": "08:00", "rate": "pause"}]}
    assert c.put("/api/profiles/plan/schedule", json=bad, headers=H).status_code == 422
    assert c.get("/api/jobs/plan").json()["rate_limit"] == 0
    # lecture seule : refusé
    login(c, "victor")
    assert c.put("/api/profiles/plan/schedule", json={"windows": []}, headers=H).status_code == 403
    login(c, "olivier")
    r = c.put("/api/profiles/plan/schedule", json={"timezone": "UTC", "windows": []}, headers=H)
    assert r.json()["applied_to_running_job"] is True
    st = c.get("/api/jobs/plan").json()
    assert st["rate_limit"] == 4 * MiB and st["status"] == "throttled"
    c.post("/api/jobs/plan/stop", headers=H)
    wait_done(c, "plan")
    r = c.put("/api/profiles/plan/schedule", json=pause, headers=H)
    assert r.status_code == 200 and r.json()["applied_to_running_job"] is False
    actions = [a["action"] for a in (login(c, "alice").get("/api/audit").json())]
    assert "schedule_update" in actions


def test_simulate_schedule(server):
    c, tmp = server
    login(c, "victor")
    prof = {"source": {"path": "/tmp"}, "destination": {"bucket": "abc-bucket"},
            "schedule": {"timezone": "UTC", "windows": []}}
    r = c.post("/api/schedule/simulate", json={"profile": prof, "remaining_bytes": 3600, "capacity_bps": 1}, headers=H)
    assert r.status_code == 200 and r.json()["eta"]


# ------------------------------------------------------------------ explorateur, utilisateurs
def test_browse_is_confined(server):
    c, tmp = server
    login(c, "olivier")
    roots = c.get("/api/browse").json()["dirs"]
    assert [d["name"] for d in roots] == [str(tmp / "racine")]
    listing = c.get("/api/browse", params={"path": str(tmp / "racine")}).json()
    assert [d["name"] for d in listing["dirs"]] == ["projets"]
    assert c.get("/api/browse", params={"path": "/etc"}).status_code == 403
    assert c.get("/api/browse", params={"path": str(tmp / "racine" / "..")}).status_code == 403
    os.symlink("/etc", tmp / "racine" / "fuite")
    assert c.get("/api/browse", params={"path": str(tmp / "racine" / "fuite")}).status_code == 403


def test_user_management(server):
    c, _ = server
    login(c, "alice")
    assert c.post("/api/users", json={"username": "nina", "password": "court", "role": "viewer"}, headers=H).status_code == 422
    assert c.post("/api/users", json={"username": "nina", "password": PWD, "role": "operator"}, headers=H).status_code == 200
    assert c.put("/api/users/alice", json={"role": "viewer"}, headers=H).status_code == 409  # dernier admin
    assert c.delete("/api/users/alice", headers=H).status_code == 409
    login(c, "nina")
    c2_cookie = dict(c.cookies)
    login(c, "alice")
    assert c.put("/api/users/nina", json={"password": "nouveau-mot-de-passe"}, headers=H).status_code == 200
    c.cookies.clear()
    c.cookies.update(c2_cookie)
    assert c.get("/api/auth/me").status_code == 401  # sessions de nina révoquées
    login(c, "alice")
    assert c.delete("/api/users/nina", headers=H).status_code == 200


def test_jobs_resume_after_service_restart(tmp_path, s3_endpoint, bucket, s3):
    """Un arrêt du service (ou un reboot) en pleine copie : la tâche repart seule au démarrage."""
    state = tmp_path / "state"
    db = ServerDB(state / "server.db")
    db.add_user("alice", PWD, "admin")
    db.close()
    src = tmp_path / "src"
    write_file(src / "gros.bin", 30 * MiB, 3)
    cfg = ServerConfig(browse_roots=[str(tmp_path)])
    body = profile_body(src, s3_endpoint, bucket, rate="6MiB/s", workers=1, part_concurrency=1)
    with TestClient(create_app(state, cfg)) as c:
        login(c, "alice")
        c.put("/api/profiles/reboot", json=body, headers=H)
        c.post("/api/jobs/reboot/start", json={}, headers=H)
        wait_copying(c, "reboot")
        time.sleep(1.5)
    # sortie du bloc = arrêt du service : la tâche s'arrête proprement, le marqueur reste
    assert (state / "jobs" / "reboot" / ".running").exists()
    with TestClient(create_app(state, cfg)) as c:
        login(c, "alice")
        assert c.get("/api/jobs/reboot").json()["running"]
        c.put("/api/profiles/reboot", json=profile_body(src, s3_endpoint, bucket), headers=H)  # refusé : tourne
        st = wait_done(c, "reboot", timeout=90)
        assert st["status"] == "completed", st
    assert not (state / "jobs" / "reboot" / ".running").exists()
    head = s3.head_object(Bucket=bucket, Key="web/gros.bin")
    assert head["ContentLength"] == 30 * MiB


# ------------------------------------------------------------------ audit de sécurité (0.12.2)
def test_internal_directories_are_never_copied(server, s3_endpoint, s3, bucket):
    """Un opérateur ne peut pas envoyer la clé maître et les secrets vers son S3."""
    c, tmp = server
    state = tmp / "state"
    login(c, "alice")
    assert c.put("/api/secrets/s", json={"kind": "s3", "access_key": "a", "secret_key": "b"}, headers=H).status_code == 200
    login(c, "olivier")
    for bad in (state, state / "jobs", tmp / "x" / ".." / "state", "/etc/any2s3"):
        r = c.put("/api/profiles/vol", json=profile_body(bad, s3_endpoint, bucket), headers=H)
        assert r.status_code == 422 and r.json()["detail"][0]["loc"] == "source.path", bad
    data = {"name": "vol", **profile_body(state, s3_endpoint, bucket)}
    assert c.post("/api/profiles/import", json={"yaml": yaml.safe_dump(data)}, headers=H).status_code == 422

    # par un lien : le profil s'enregistre (aucune lecture du disque), le lancement est refusé
    (tmp / "lien").symlink_to(state)
    assert c.put("/api/profiles/vol", json=profile_body(tmp / "lien", s3_endpoint, bucket), headers=H).status_code == 200
    r = c.post("/api/profiles/vol/test?wait=true", headers=H).json()
    assert r["steps"][0]["status"] == "fail" and "interne" in r["steps"][0]["detail"]
    c.post("/api/jobs/vol/start", json={}, headers=H)
    st = wait_done(c, "vol")
    assert st["status"] == "error" and "interne" in st["error"]

    # depuis le répertoire parent, avec des liens suivis : tout sauf l'état
    (tmp / "racine" / "a.txt").write_text("bonjour")
    (tmp / "racine" / "vers-etat").symlink_to(state)
    (tmp / "racine" / "cle").symlink_to(state / "master.key")
    body = profile_body(tmp, s3_endpoint, bucket)
    body["source"]["follow_symlinks"] = True
    assert c.put("/api/profiles/tout", json=body, headers=H).status_code == 200
    assert c.post("/api/jobs/tout/start", json={}, headers=H).status_code == 200
    assert wait_done(c, "tout")["status"] == "completed"
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket).get("Contents", [])]
    assert "web/racine/a.txt" in keys
    assert not [k for k in keys if "state" in k or "etat" in k or "lien" in k or "cle" in k], keys


def test_proxy_credentials_stay_with_their_proxy(server, s3_endpoint, bucket):
    c, tmp = server
    login(c, "alice")
    sec = {"kind": "proxy", "username": "svc", "password": "p"}
    assert c.put("/api/secrets/px", json=sec, headers=H).status_code == 422                   # adresse obligatoire
    assert c.put("/api/secrets/px", json={**sec, "proxy": "http://u:p@h:1"}, headers=H).status_code == 422
    assert c.put("/api/secrets/px", json={**sec, "proxy": "http://127.0.0.1:9"}, headers=H).status_code == 200
    login(c, "olivier")
    body = profile_body(tmp / "racine", s3_endpoint, bucket)
    body["network"] = {"proxy": "http://127.0.0.1:10", "proxy_credentials": "ref:px"}
    assert c.put("/api/profiles/p", json=body, headers=H).status_code == 200
    steps = {s["id"]: s for s in c.post("/api/profiles/p/test?wait=true", headers=H).json()["steps"]}
    assert steps["proxy"]["status"] == "fail" and "réservé au proxy http://127.0.0.1:9" in steps["proxy"]["detail"]

    # mot de passe écrit dans l'adresse : refusé ; un ancien profil est masqué à l'affichage et à l'export
    body["network"] = {"proxy": "http://bob:tres-secret@proxy:3128"}
    r = c.put("/api/profiles/p", json=body, headers=H)
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == "network.proxy"
    f = tmp / "state" / "profiles" / "p.yaml"
    f.write_text(yaml.safe_dump({"name": "p", **body}))
    login(c, "victor")
    for url in ("/api/profiles/p", "/api/profiles/p/export", "/api/profiles"):
        r = c.get(url)
        assert r.status_code == 200 and "tres-secret" not in r.text, url
    assert "***@proxy:3128" in c.get("/api/profiles/p").text


def test_lockout_holds_under_parallel_attempts(server):
    from concurrent.futures import ThreadPoolExecutor

    c, _ = server

    def attempt(i):
        return c.post("/api/auth/login", json={"username": "victor", "password": f"faux{i}"}, headers=H).status_code

    with ThreadPoolExecutor(20) as ex:
        codes = list(ex.map(attempt, range(40)))
    assert codes.count(401) == 5 and codes.count(429) == 35
    assert login(c, "olivier")           # les autres comptes ne sont pas touchés
    # une connexion réussie efface les échecs précédents
    for _ in range(3):
        for _ in range(4):
            assert c.post("/api/auth/login", json={"username": "alice", "password": "faux"}, headers=H).status_code == 401
        login(c, "alice")


def test_login_input_is_bounded_and_docs_need_a_session(server):
    c, tmp = server
    for body in ({"username": "Z" * 100000, "password": "x"}, {"username": "z", "password": "x" * 100000}):
        assert c.post("/api/auth/login", json=body, headers=H).status_code == 422
    for url in ("/api/docs", "/api/openapi.json"):
        assert c.get(url).status_code == 401
    login(c, "victor")
    assert "/api/profiles" in c.get("/api/openapi.json").json()["paths"]
    r = c.get("/api/docs")
    assert r.status_code == 200 and "cdn.jsdelivr.net" in r.headers["content-security-policy"]
    assert "jsdelivr" not in c.get("/api/health").headers["content-security-policy"]


def test_cookie_is_secure_behind_https(server):
    c, _ = server
    body = {"username": "alice", "password": PWD}
    assert "secure" not in c.post("/api/auth/login", json=body, headers=H).headers["set-cookie"].lower()
    r = c.post("https://testserver/api/auth/login", json=body, headers=H)
    assert "secure" in r.headers["set-cookie"].lower()


def test_names_with_a_newline_are_refused(server):
    c, tmp = server
    login(c, "alice")
    assert c.post("/api/users", json={"username": "bob\n", "password": PWD}, headers=H).status_code == 422
    assert c.put("/api/profiles/p%0A", json=profile_body(tmp, "http://x", "bucket"), headers=H).status_code == 422


def test_csv_exports_are_not_formulas(server, s3_endpoint, bucket):
    c, tmp = server
    (tmp / "racine" / "=cmd|calc!A1").write_text("a")
    (tmp / "racine" / "normal.txt").write_text("a")
    login(c, "olivier")
    c.put("/api/profiles/csv", json=profile_body(tmp / "racine", s3_endpoint, bucket), headers=H)
    c.post("/api/jobs/csv/start", json={}, headers=H)
    wait_done(c, "csv")
    text = c.get("/api/jobs/csv/files.csv").text
    assert ";'=cmd|calc!A1;" in text and ";normal.txt;" in text


def test_unknown_names_and_extreme_values(server, s3_endpoint, bucket):
    c, tmp = server
    (tmp / "racine" / "a.txt").write_text("a")
    login(c, "olivier")
    c.put("/api/profiles/p", json=profile_body(tmp / "racine", s3_endpoint, bucket), headers=H)
    assert c.post("/api/jobs/p/files/1/retry", headers=H).status_code == 404          # jamais lancée
    c.post("/api/jobs/p/start", json={}, headers=H)
    wait_done(c, "p")
    assert c.post("/api/jobs/inconnu/files/1/retry", headers=H).status_code == 404
    assert c.post("/api/jobs/%2e%2e/files/1/retry", headers=H).status_code == 422
    assert c.post("/api/jobs/p/files/999/retry", headers=H).status_code == 404
    assert c.post("/api/jobs/p/files/1/retry", headers=H).status_code == 200
    assert not (tmp / "state" / "jobs" / "inconnu").exists() and not (tmp / "state" / "journal.db").exists()

    for url, code in (("files?status=done&limit=-1", 200), (f"files?offset={10 ** 30}", 200), (f"files/{10 ** 30}", 422),
                      (f"files/search?after={10 ** 30}", 422), ("files/search?since=0001-01-01", 422),
                      ("files.csv?until=9999-12-31", 200)):
        r = c.get(f"/api/jobs/p/{url}")
        assert r.status_code == code, (url, r.status_code)
    login(c, "alice")
    assert len(c.get("/api/audit?limit=-1").json()) == 1


def test_audit_is_purged_only_on_request(tmp_path):
    db = ServerDB(tmp_path / "server.db")
    db.audit("a", "vieux")
    db._db.execute("UPDATE audit SET at=at-40*86400")
    db.audit("a", "neuf")
    assert db.purge_audit(0) == 0 and len(db.audit_log()) == 2
    assert db.purge_audit(30) == 1 and [e["action"] for e in db.audit_log()] == ["neuf"]
    db.close()
