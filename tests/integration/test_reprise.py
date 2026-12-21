"""Coupures de la source et du S3, reprise rapide, reprise après redémarrage du serveur."""

from __future__ import annotations

import errno
import os
import socket
import threading
import time

import pytest
from fastapi.testclient import TestClient

from nfs2s3.core import health as H_
from nfs2s3.core import journal as J
from nfs2s3.core.engine import Job
from nfs2s3.core.scanner import SourceUnavailable, scan
from nfs2s3.profiles.model import Profile
from nfs2s3.web.app import create_app
from nfs2s3.web.store import ServerConfig, ServerDB

from ..conftest import _Base, write_file
from .test_web import PWD, H, login, profile_body, wait_done

KiB = 1024


def tree(root, n=24, size=120 * KiB):
    for i in range(n):
        write_file(root / f"d{i % 3}" / f"f{i:02d}.bin", size, i)
    return root


def profile(make_profile, src, endpoint=None, **res):
    data = make_profile(src, endpoint=endpoint, workers=2, part_concurrency=1, rate="1MiB/s", retries=1)
    data = data.model_dump(by_alias=True)
    data["resilience"] = {"check_every": "1s", **res}
    return Profile.model_validate(data)


def run_bg(job: Job, **kw):
    box: dict = {}
    t = threading.Thread(target=lambda: box.setdefault("res", job.run(**kw)), daemon=True)
    t.start()
    return t, box


def wait_for(cond, timeout=20.0):
    t0 = time.time()
    while not cond():
        assert time.time() - t0 < timeout, "délai dépassé"
        time.sleep(0.1)


def keys(s3, bucket, prefix="dst/"):
    out = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        out += [o["Key"] for o in page.get("Contents", [])]
    return out


# ------------------------------------------------------------------ source
def test_source_outage_waits_then_resumes(tmp_path, s3, bucket, make_profile):
    """Source qui disparaît en pleine copie (partage démonté, serveur NFS arrêté) puis revient :
    la copie attend, reprend seule, et rien n'est compté en échec."""
    src = tree(tmp_path / "src")
    job = Job(profile(make_profile, src), tmp_path / "state")
    t, box = run_bg(job)
    wait_for(lambda: job.stats.files_done >= 3)
    os.rename(src, tmp_path / "ailleurs")
    wait_for(lambda: job.outage is not None)
    view = job.outage_view()
    assert view["kind"] == "source" and "introuvable" in view["reason"]
    time.sleep(2.5)
    done_during = job.stats.files_done
    time.sleep(1)
    assert job.stats.files_done == done_during                     # plus rien ne part pendant la coupure
    os.rename(tmp_path / "ailleurs", src)
    t.join(90)
    res = box["res"]
    assert res.status == "completed" and res.files_failed == 0, res
    # un fichier envoyé juste avant la coupure, mais pas encore relu, est reconnu ensuite comme identique
    assert res.counts[J.DONE][0] + res.counts.get(J.SKIPPED, [0])[0] == 24 and len(keys(s3, bucket)) == 24
    assert len(res.outages) == 1 and res.outages[0]["end"] - res.outages[0]["since"] >= 2


def test_source_outage_stop_then_quick_resume(tmp_path, s3, bucket, make_profile):
    """Réglage « arrêter » : arrêt sans échec ; la relance reprend sans re-parcourir la source."""
    src = tree(tmp_path / "src")
    p = profile(make_profile, src, source_unavailable="stop")
    job = Job(p, tmp_path / "state")
    t, box = run_bg(job)
    wait_for(lambda: job.stats.files_done >= 3)
    os.rename(src, tmp_path / "ailleurs")
    t.join(30)
    res = box["res"]
    assert res.status == "interrupted" and "ne répond plus" in res.error and res.files_failed == 0
    assert J.FAILED not in res.counts and res.counts[J.PENDING][0] > 0
    os.rename(tmp_path / "ailleurs", src)
    write_file(src / "nouveau.bin", 1000, 99)                      # apparu entre-temps
    res = Job(p, tmp_path / "state").run()
    assert res.status == "completed" and res.quick_resume and res.scan_seconds == 0
    assert len(keys(s3, bucket)) == 24                              # « nouveau.bin » attend un scan complet
    res = Job(p, tmp_path / "state").run()                         # lancement complet : scan
    assert not res.quick_resume and res.files_done == 1 and len(keys(s3, bucket)) == 25


def test_source_missing_at_start(tmp_path, s3, bucket, make_profile):
    """Serveur redémarré avant que le partage NFS soit monté : la tâche attend la source."""
    src = tmp_path / "src"
    p = profile(make_profile, src)
    job = Job(p, tmp_path / "state")
    t, box = run_bg(job)
    wait_for(lambda: job.outage is not None)
    time.sleep(1.5)
    tree(tmp_path / "pret")
    os.rename(tmp_path / "pret", src)
    t.join(90)
    assert box["res"].status == "completed" and box["res"].files_done == 24
    # jamais de retour : abandon après max_wait, sans échec compté
    p2 = profile(make_profile, tmp_path / "absent", max_wait="2s")
    res = Job(p2, tmp_path / "state2").run()
    assert res.status == "interrupted" and "toujours indisponible" in res.error


def test_unmounted_share_is_detected(tmp_path, monkeypatch):
    """Partage NFS non remonté : le répertoire vide du disque local n'est pas pris pour la source."""
    (tmp_path / "mnt").mkdir()
    h = H_.SourceHealth(tmp_path / "mnt", expected=("nfs4", "srv:/export"))
    monkeypatch.setattr(H_, "mount_of", lambda p: ("/", "ext4", "/dev/vda1"))
    ok, reason = h.check(max_age=0)
    assert not ok and "srv:/export n'est plus monté" in reason
    monkeypatch.setattr(H_, "mount_of", lambda p: (str(tmp_path / "mnt"), "nfs4", "srv:/export"))
    assert h.check(max_age=0) == (True, "")


def test_stuck_mount_never_blocks(tmp_path, monkeypatch):
    """Montage « hard » figé : la vérification répond en temps borné, sans empiler les fils."""
    (tmp_path / "src").mkdir()
    gate = threading.Event()
    real = os.stat

    def stuck(path, *a, **kw):
        if str(path) == str(tmp_path / "src"):
            gate.wait(10)
        return real(path, *a, **kw)

    monkeypatch.setattr(os, "stat", stuck)
    h = H_.SourceHealth(tmp_path / "src", timeout=0.5)
    t0 = time.time()
    ok, reason = h.check(max_age=0)
    assert not ok and "ne répond pas" in reason and time.time() - t0 < 2
    before = threading.active_count()
    ok, reason = h.check(max_age=0)
    assert not ok and "ne répond plus depuis" in reason and threading.active_count() == before
    gate.set()
    time.sleep(0.2)
    assert h.check(max_age=0) == (True, "")


def test_scan_stops_cleanly_when_source_fails(tmp_path):
    root = tmp_path / "src"
    tree(root, n=12, size=10)
    j = J.Journal(tmp_path / "j.db")
    stats, _ = scan(str(root), j, prefix="", exclude=[], follow_symlinks=False, min_age=0)
    assert stats.files == 12
    real = os.scandir

    def failing(path):
        if os.fsdecode(path).endswith("d1"):
            raise OSError(errno.EIO, "Input/output error")
        return real(path)

    import nfs2s3.core.scanner as S

    old = S.os.scandir
    S.os.scandir = failing
    try:
        with pytest.raises(SourceUnavailable):
            scan(str(root), j, prefix="", exclude=[], follow_symlinks=False, min_age=0,
                 on_error=lambda exc: exc.errno == errno.EIO)
    finally:
        S.os.scandir = old
    assert J.VANISHED not in j.counts()                              # rien de marqué « disparu »
    # source vide alors que des fichiers étaient connus : pas de « disparu » non plus
    empty = tmp_path / "vide"
    empty.mkdir()
    scan(str(empty), j, prefix="", exclude=[], follow_symlinks=False, min_age=0)
    assert J.VANISHED not in j.counts()
    j.close()


# ------------------------------------------------------------------ S3
class SwitchProxy(_Base):
    """Relais TCP vers le S3, que l'on coupe et rétablit (maintenance, réseau coupé)."""

    def __init__(self, target_port: int):
        self.target = target_port
        self.up = True
        self.open: list[socket.socket] = []
        super().__init__()

    def handle(self, client):
        if not self.up:
            client.close()
            return
        try:
            upstream = socket.create_connection(("127.0.0.1", self.target))
        except OSError:
            client.close()
            return
        self.open += [client, upstream]
        self.pump(client, upstream)

    def cut(self):
        self.up = False
        for sock in self.open:
            try:
                sock.shutdown(socket.SHUT_RDWR)
                sock.close()
            except OSError:
                pass
        self.open.clear()


def test_s3_outage_waits_then_resumes(tmp_path, s3_endpoint, s3, bucket, make_profile):
    src = tree(tmp_path / "src")
    proxy = SwitchProxy(int(s3_endpoint.rsplit(":", 1)[1]))
    try:
        p = profile(make_profile, src, endpoint=f"http://127.0.0.1:{proxy.port}")
        job = Job(p, tmp_path / "state")
        t, box = run_bg(job)
        wait_for(lambda: job.stats.files_done >= 3)
        proxy.cut()
        wait_for(lambda: job.outage is not None)
        assert job.outage_view()["kind"] == "s3"
        time.sleep(2)
        proxy.up = True
        t.join(120)
        res = box["res"]
        assert res.status == "completed" and res.files_failed == 0, res
        assert len(keys(s3, bucket)) == 24 and res.outages[0]["kind"] == "s3"
    finally:
        proxy.close()


# ------------------------------------------------------------------ redémarrage du serveur
def test_manual_resume_after_restart(tmp_path, s3_endpoint, bucket):
    state = tmp_path / "state"
    db = ServerDB(state / "server.db")
    db.add_user("alice", PWD, "admin")
    db.close()
    src = tree(tmp_path / "src")
    cfg = ServerConfig(browse_roots=[str(tmp_path)])
    body = profile_body(src, s3_endpoint, bucket, rate="1MiB/s", workers=1, part_concurrency=1)
    body["resilience"] = {"after_restart": "manual"}
    with TestClient(create_app(state, cfg)) as c:
        login(c, "alice")
        c.put("/api/profiles/manuel", json=body, headers=H)
        c.post("/api/jobs/manuel/start", json={}, headers=H)
        time.sleep(2)
    with TestClient(create_app(state, cfg)) as c:   # « redémarrage du serveur »
        login(c, "alice")
        st = c.get("/api/jobs/manuel").json()
        assert not st["running"] and st["status"] == "interrupted" and st["interrupted_by_restart"]
        assert st["resume"]["quick"] and st["resume"]["left"] > 0
        assert c.post("/api/jobs/manuel/start", json={}, headers=H).status_code == 200
        st = wait_done(c, "manuel", timeout=120)
        assert st["status"] == "completed" and st["result"]["quick_resume"] and not st["interrupted_by_restart"]
        # « Nouveau scan complet » : pas de reprise rapide
        assert c.post("/api/jobs/manuel/start", json={"full_scan": True}, headers=H).status_code == 200
        assert wait_done(c, "manuel")["result"]["quick_resume"] is False
