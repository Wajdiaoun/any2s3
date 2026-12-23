"""any2s3 s'appelait nfs2s3 : une installation faite sous l'ancien nom doit continuer de marcher.

État réel écrit par nfs2s3 0.6.0 (tests/data), anciennes variables d'environnement, ancien
en-tête d'API, ancienne commande, ancien répertoire d'état.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import any2s3
from any2s3 import getenv
from any2s3.core.engine import default_state_dir
from any2s3.secrets import SecretStore, resolve_proxy_credentials, resolve_s3_credentials
from any2s3.web.app import create_app
from any2s3.web.store import ServerConfig

ETAT_06 = Path(__file__).resolve().parents[1] / "data" / "etat-nfs2s3-0.6.0"


@pytest.fixture
def etat_06(tmp_path):
    state = tmp_path / "nfs2s3"
    shutil.copytree(ETAT_06, state)
    (state / "master.key").chmod(0o600)   # git ne garde pas les droits
    return state


def test_secrets_ecrits_par_nfs2s3_relus(etat_06):
    store = SecretStore(etat_06)
    assert sorted(store.names()) == ["proxy-corp", "s3-prod"]
    creds = resolve_s3_credentials("ref:s3-prod", store)
    assert (creds.access_key, creds.secret_key) == ("AKIAANCIEN", "cle-secrete-0.6")
    # identifiant proxy d'avant la 0.12.2 : sans adresse de proxy, il n'est plus envoyé nulle part…
    with pytest.raises(ValueError, match="aucune adresse de proxy"):
        resolve_proxy_credentials("ref:proxy-corp", store, "http://proxy:8080")
    # … jusqu'à ce qu'il soit enregistré à nouveau avec elle
    store.set("proxy-corp", {**store.get("proxy-corp"), "proxy": "http://proxy:8080"})
    assert resolve_proxy_credentials("ref:proxy-corp", store, "http://proxy:8080/") == ("wajdi", "proxy-0.6")
    # un secret ajouté par any2s3 garde le même format : nfs2s3 0.6 saurait encore le lire
    store.set("nouveau", {"kind": "s3", "access_key": "A", "secret_key": "B"})
    assert (etat_06 / "secrets.enc").read_bytes().startswith(b"NFS2S3v1")
    assert SecretStore(etat_06).get("nouveau")["secret_key"] == "B"


@pytest.mark.parametrize("entete", ["any2s3", "nfs2s3"])
def test_compte_et_secrets_dans_l_interface(etat_06, entete):
    app = create_app(etat_06, ServerConfig())
    with TestClient(app) as c:
        h = {"X-Requested-With": entete}
        r = c.post("/api/auth/login", json={"username": "admin", "password": "ancien-mot-de-passe-06"}, headers=h)
        assert r.status_code == 200, r.text
        assert c.get("/api/auth/me").json()["username"] == "admin"
        names = [s["name"] for s in c.get("/api/secrets").json()]
        assert names == sorted(["proxy-corp", "s3-prod"])
        r = c.put("/api/secrets/autre", json={"kind": "s3", "access_key": "a", "secret_key": "b"}, headers=h)
        assert r.status_code == 200, r.text
        # sans en-tête, ou avec une autre valeur : toujours refusé (protection CSRF)
        assert c.put("/api/secrets/x", json={"kind": "s3", "access_key": "a", "secret_key": "b"}).status_code == 403
        assert c.put("/api/secrets/x", json={"kind": "s3", "access_key": "a", "secret_key": "b"},
                     headers={"X-Requested-With": "XMLHttpRequest"}).status_code == 403


def test_variables_d_environnement(monkeypatch):
    for n in ("ANY2S3_X", "NFS2S3_X"):
        monkeypatch.delenv(n, raising=False)
    assert getenv("X") is None and getenv("X", "défaut") == "défaut"
    monkeypatch.setenv("NFS2S3_X", "ancien")
    assert getenv("X") == "ancien"
    monkeypatch.setenv("ANY2S3_X", "nouveau")
    assert getenv("X") == "nouveau"   # le nouveau nom l'emporte


def test_repertoire_d_etat(monkeypatch, tmp_path):
    monkeypatch.delenv("ANY2S3_STATE_DIR", raising=False)
    monkeypatch.delenv("NFS2S3_STATE_DIR", raising=False)
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert default_state_dir() == tmp_path / "any2s3"            # installation neuve
    (tmp_path / "nfs2s3").mkdir()
    assert default_state_dir() == tmp_path / "nfs2s3"            # ancienne installation : gardée
    (tmp_path / "any2s3").mkdir()
    assert default_state_dir() == tmp_path / "any2s3"            # les deux : le nouveau nom
    monkeypatch.setenv("NFS2S3_STATE_DIR", "/ailleurs")
    assert default_state_dir() == Path("/ailleurs")
    monkeypatch.setenv("ANY2S3_STATE_DIR", "/autre")
    assert default_state_dir() == Path("/autre")


def test_config_serveur_par_ancienne_variable(monkeypatch, tmp_path):
    f = tmp_path / "conf.yaml"
    f.write_text("port: 9123\nsession_hours: 3\n", encoding="utf-8")
    monkeypatch.delenv("ANY2S3_CONFIG", raising=False)
    monkeypatch.setenv("NFS2S3_CONFIG", str(f))
    cfg = ServerConfig.load(tmp_path / "etat")
    assert (cfg.port, cfg.session_hours) == (9123, 3)


def test_commandes_any2s3_et_nfs2s3(etat_06):
    env = {**os.environ, "NFS2S3_STATE_DIR": str(etat_06)}
    env.pop("ANY2S3_STATE_DIR", None)
    out = subprocess.run([sys.executable, "-m", "any2s3.cli", "--version"], capture_output=True, text=True, env=env)
    assert out.stdout.strip() == f"any2s3 {any2s3.__version__}"
    out = subprocess.run([sys.executable, "-m", "any2s3.cli", "user", "list"], capture_output=True, text=True,
                         env=env, check=True)
    assert "admin" in out.stdout   # l'ancienne variable mène à l'état écrit par nfs2s3
    out = subprocess.run([sys.executable, "-m", "any2s3.cli", "secret", "list"], capture_output=True, text=True,
                         env=env, check=True)
    assert "s3-prod" in out.stdout and "proxy-corp" in out.stdout
    alias = shutil.which("nfs2s3")
    if alias:   # installé avec pip : l'ancienne commande existe aussi
        out = subprocess.run([alias, "--version"], capture_output=True, text=True, env=env, check=True)
        assert out.stdout.startswith("any2s3 ")
