"""Arrêts brutaux, interruptions et reprise, via la vraie commande nfs2s3 dans un sous-processus."""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

from ..conftest import write_file
from .test_copy import assert_identical, sha256_file

MiB = 1 << 20
pytestmark = pytest.mark.slow


def write_profile(path: Path, name: str, src: Path, endpoint: str, bucket: str, **copy) -> Path:
    data = {
        "name": name,
        "source": {"path": str(src)},
        "destination": {"endpoint": endpoint, "bucket": bucket, "prefix": "dst/", "credentials": "env"},
        "copy": {"workers": 2, "part_concurrency": 2, "part_size": "5MiB", "multipart_threshold": "8MiB",
                 "memory_budget": "64MiB", **copy},
    }
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def nfs2s3(state: Path, *args, **popen):
    cmd = [sys.executable, "-m", "nfs2s3", "--state-dir", str(state), *args]
    env = {**os.environ, "AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test"}
    return subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **popen)


def done_parts(state: Path, name: str) -> int:
    db = state / "jobs" / name / "journal.db"
    if not db.exists():
        return 0
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            return con.execute("SELECT COUNT(*) FROM parts WHERE etag IS NOT NULL").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:
        return 0


def wait_parts(state, name, n, proc, timeout=60):
    t0 = time.time()
    while done_parts(state, name) < n:
        assert proc.poll() is None, proc.communicate()
        assert time.time() - t0 < timeout, "aucune progression"
        time.sleep(0.1)


def last_summary(state: Path, name: str) -> dict:
    reports = sorted((state / "jobs" / name / "reports").glob("*-summary.json"))
    return json.loads(reports[-1].read_text())


@pytest.fixture
def big_src(tmp_path):
    src = tmp_path / "src"
    write_file(src / "gros.bin", 60 * MiB + 123, 5)
    write_file(src / "petit.txt", 1000, 6)
    return src


def test_kill9_then_resume_without_resending(big_src, tmp_path, s3_endpoint, s3, bucket):
    state = tmp_path / "state"
    prof = write_profile(tmp_path / "p.yaml", "crash", big_src, s3_endpoint, bucket, rate="8MiB/s")
    proc = nfs2s3(state, "run", str(prof), "--no-progress")
    wait_parts(state, "crash", 4, proc)
    proc.send_signal(signal.SIGKILL)
    proc.wait()
    assert proc.returncode == -signal.SIGKILL

    prof = write_profile(tmp_path / "p.yaml", "crash", big_src, s3_endpoint, bucket)  # sans limite
    proc = nfs2s3(state, "run", str(prof), "--no-progress")
    out, err = proc.communicate(timeout=120)
    assert proc.returncode == 0, (out, err)
    summary = last_summary(state, "crash")
    assert summary["bytes_resumed"] >= 4 * 5 * MiB
    assert summary["bytes_sent"] < 60 * MiB  # les parts déjà confirmées n'ont pas été renvoyées
    assert assert_identical(s3, bucket, big_src) == 2
    head = s3.head_object(Bucket=bucket, Key="dst/gros.bin")
    assert head["Metadata"]["sha256"] == sha256_file(big_src / "gros.bin")
    assert not s3.list_multipart_uploads(Bucket=bucket).get("Uploads")


def test_sigint_is_graceful_and_resumable(big_src, tmp_path, s3_endpoint, s3, bucket):
    state = tmp_path / "state"
    prof = write_profile(tmp_path / "p.yaml", "intr", big_src, s3_endpoint, bucket, rate="8MiB/s")
    proc = nfs2s3(state, "run", str(prof), "--no-progress")
    wait_parts(state, "intr", 2, proc)
    proc.send_signal(signal.SIGINT)
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 3, (out, err)
    assert "interrompu" in out

    status = nfs2s3(state, "status", str(prof), "--json")
    out, _ = status.communicate(timeout=30)
    assert json.loads(out)["in_progress"]["files"] == 1

    prof = write_profile(tmp_path / "p.yaml", "intr", big_src, s3_endpoint, bucket)
    proc = nfs2s3(state, "run", str(prof), "--no-progress")
    out, err = proc.communicate(timeout=120)
    assert proc.returncode == 0, (out, err)
    assert last_summary(state, "intr")["bytes_resumed"] > 0
    assert assert_identical(s3, bucket, big_src) == 2


def test_second_run_is_locked(big_src, tmp_path, s3_endpoint, bucket):
    state = tmp_path / "state"
    prof = write_profile(tmp_path / "p.yaml", "lock", big_src, s3_endpoint, bucket, rate="8MiB/s")
    first = nfs2s3(state, "run", str(prof), "--no-progress")
    wait_parts(state, "lock", 1, first)
    second = nfs2s3(state, "run", str(prof), "--no-progress")
    _, err = second.communicate(timeout=30)
    assert second.returncode == 75 and "tourne déjà" in err
    first.send_signal(signal.SIGTERM)
    first.communicate(timeout=60)
    assert first.returncode == 3


def test_upload_lost_on_server_restarts_cleanly(big_src, tmp_path, s3_endpoint, s3, bucket):
    state = tmp_path / "state"
    prof = write_profile(tmp_path / "p.yaml", "lost", big_src, s3_endpoint, bucket, rate="8MiB/s")
    proc = nfs2s3(state, "run", str(prof), "--no-progress")
    wait_parts(state, "lost", 3, proc)
    proc.send_signal(signal.SIGKILL)
    proc.wait()
    # l'upload est purgé côté S3 (règle de cycle de vie, nettoyage manuel...)
    for up in s3.list_multipart_uploads(Bucket=bucket).get("Uploads", []):
        s3.abort_multipart_upload(Bucket=bucket, Key=up["Key"], UploadId=up["UploadId"])

    prof = write_profile(tmp_path / "p.yaml", "lost", big_src, s3_endpoint, bucket)
    proc = nfs2s3(state, "run", str(prof), "--no-progress")
    out, err = proc.communicate(timeout=120)
    assert proc.returncode == 0, (out, err)
    assert assert_identical(s3, bucket, big_src) == 2
