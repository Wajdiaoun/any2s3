"""Commandes annexes : profils, secrets, test de connexion, état, échecs."""

from __future__ import annotations

import yaml

from nfs2s3.cli import main

from ..conftest import write_file


def test_profile_commands(tmp_path, capsys):
    f = tmp_path / "p.yaml"
    assert main(["profile", "init", "demo", "-o", str(f)]) == 0
    assert main(["profile", "validate", str(f)]) == 0
    out = tmp_path / "export.yaml"
    assert main(["profile", "export", str(f), "-o", str(out)]) == 0
    assert yaml.safe_load(out.read_text())["name"] == "demo"
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: x\nsource: {path: /tmp}\ndestination: {bucket: ok-bucket}\ncopy: {workers: 0, typo: 1}\n")
    try:
        main(["profile", "validate", str(bad)])
    except SystemExit as exc:
        msg = str(exc)
    assert "copy.workers" in msg and "copy.typo" in msg


def test_secret_and_connection_test(tmp_path, s3_endpoint, bucket, capsys, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("NFS2S3_SECRET_VALUE", "test")
    assert main(["--state-dir", str(state), "secret", "set", "s3-local", "--s3", "--access-key", "test"]) == 0
    assert main(["--state-dir", str(state), "secret", "list"]) == 0
    assert "s3-local" in capsys.readouterr().out

    src = tmp_path / "src"
    write_file(src / "a.txt", 10)
    prof = tmp_path / "p.yaml"
    prof.write_text(yaml.safe_dump({
        "name": "cli", "source": {"path": str(src)},
        "destination": {"endpoint": s3_endpoint, "bucket": bucket, "credentials": "ref:s3-local"}}))
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY", raising=False)
    assert main(["--state-dir", str(state), "test", str(prof)]) == 0
    out = capsys.readouterr().out
    assert "ÉCHEC" not in out and "ETag = MD5" in out

    assert main(["--state-dir", str(state), "run", str(prof), "--no-progress"]) == 0
    assert main(["--state-dir", str(state), "status", str(prof)]) == 0
    assert "copiés" in capsys.readouterr().out
    assert main(["--state-dir", str(state), "failed", str(prof)]) == 0
    assert "aucun fichier en échec" in capsys.readouterr().out


def test_missing_secret_is_a_clear_error(tmp_path, s3_endpoint, bucket, capsys):
    src = tmp_path / "src"
    src.mkdir()
    prof = tmp_path / "p.yaml"
    prof.write_text(yaml.safe_dump({
        "name": "cli2", "source": {"path": str(src)},
        "destination": {"endpoint": s3_endpoint, "bucket": bucket, "credentials": "ref:inexistant"}}))
    rc = main(["--state-dir", str(tmp_path / "state"), "run", str(prof), "--no-progress"])
    assert rc == 64
    assert "secret" in capsys.readouterr().err.lower()
