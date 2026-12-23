"""Copie de bout en bout contre un serveur S3 local (moto)."""

from __future__ import annotations

import hashlib
import os
import threading
import time

import pytest

from any2s3.core import journal as J
from any2s3.core.engine import Job, TargetMismatch
from any2s3.profiles.model import Profile
from any2s3.secrets import SecretStore

from ..conftest import FlakyProxy, HttpForwardProxy, write_file

MiB = 1 << 20


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def objects(s3, bucket) -> dict[str, int]:
    out = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for o in page.get("Contents", []):
            out[o["Key"]] = o["Size"]
    return out


def assert_identical(s3, bucket, src, prefix="dst/", exclude=()):
    """Chaque fichier local existe sur S3, même taille, même SHA-256 (relu intégralement)."""
    n = 0
    for dirpath, _, files in os.walk(src):
        for f in files:
            p = os.path.join(dirpath, f)
            rel = os.path.relpath(p, src)
            if rel in exclude or os.path.islink(p):
                continue
            body = s3.get_object(Bucket=bucket, Key=prefix + rel)["Body"].read()
            assert hashlib.sha256(body).hexdigest() == sha256_file(p), rel
            n += 1
    return n


@pytest.fixture
def tree(tmp_path):
    src = tmp_path / "src"
    write_file(src / "petit.txt", 1234, 1)
    write_file(src / "vide.bin", 0)
    write_file(src / "a" / "b" / "c" / "profond.dat", 300_000, 2)
    write_file(src / "gros.bin", 23 * MiB + 17, 3)            # multipart, dernière part courte
    write_file(src / "pile.bin", 10 * MiB, 4)                 # multiple exact de la taille de part
    (src / "accents été ü ñ.txt").write_text("unicode ✓", encoding="utf-8")
    (src / "espace et +plus&.txt").write_text("caractères spéciaux")
    for i in range(150):
        write_file(src / "beaucoup" / f"f{i:03d}.txt", i * 7, 100 + i)
    return src


def test_full_copy_and_idempotence(tree, s3, bucket, make_profile, tmp_path):
    p = make_profile(tree)
    res = Job(p, tmp_path / "state").run()
    assert res.status == "completed", res
    assert res.files_done == 157 and res.files_failed == 0
    assert assert_identical(s3, bucket, tree) == 157
    head = s3.head_object(Bucket=bucket, Key="dst/gros.bin")
    assert head["Metadata"]["sha256"] == sha256_file(tree / "gros.bin")
    assert head["ETag"].strip('"').endswith("-5")
    assert head["Metadata"]["mtime"].count(".") == 1 and head["Metadata"]["mode"] == "0o644"

    res2 = Job(p, tmp_path / "state").run()
    assert res2.status == "completed" and res2.files_done == 0 and res2.bytes_sent == 0


def test_changed_and_new_files_recopied(tree, s3, bucket, make_profile, tmp_path):
    p = make_profile(tree)
    Job(p, tmp_path / "state").run()
    time.sleep(0.01)
    write_file(tree / "petit.txt", 999, 42)
    write_file(tree / "nouveau.txt", 50, 43)
    res = Job(p, tmp_path / "state").run()
    assert res.files_done == 2, res
    assert assert_identical(s3, bucket, tree) == 158


def test_existing_identical_objects_are_skipped(tree, s3, bucket, make_profile, tmp_path):
    p = make_profile(tree)
    Job(p, tmp_path / "state").run()
    res = Job(p, tmp_path / "state").run(reset=True)  # journal oublié : comparaison avec S3
    assert res.files_skipped == 157 and res.files_done == 0 and res.bytes_sent == 0


def test_overwrite_never_protects_existing(tree, s3, bucket, make_profile, tmp_path):
    s3.put_object(Bucket=bucket, Key="dst/petit.txt", Body=b"autre contenu")
    p = make_profile(tree, overwrite="never")
    res = Job(p, tmp_path / "state").run()
    assert res.status == "failed" and res.files_failed == 1
    assert s3.get_object(Bucket=bucket, Key="dst/petit.txt")["Body"].read() == b"autre contenu"
    j = J.Journal(Job(p, tmp_path / "state").journal_path)
    assert "overwrite: never" in j.failed_files()[0].error


def test_links_special_files_and_bad_names(tmp_path, s3, bucket, make_profile):
    src = tmp_path / "src"
    write_file(src / "cible.txt", 100, 1)
    os.symlink("cible.txt", src / "lien.txt")
    os.symlink("/nulle/part", src / "casse")
    os.mkfifo(src / "tube")
    with open(os.path.join(os.fsencode(src), b"caf\xe9-latin1.txt"), "wb") as fh:
        fh.write(b"x")
    p = make_profile(src)
    res = Job(p, tmp_path / "state").run()
    assert res.status == "completed"
    assert set(objects(s3, bucket)) == {"dst/cible.txt"}
    j = J.Journal(Job(p, tmp_path / "state").journal_path)
    errors = {r.relpath: r.error for r in j.iter_files((J.EXCLUDED,))}
    assert "lien symbolique" in errors[b"lien.txt"]
    assert "spécial" in errors[b"tube"]
    assert "UTF-8" in errors[b"caf\xe9-latin1.txt"]

    p2 = make_profile(src, name=None) if False else Profile.model_validate(
        {**p.model_dump(by_alias=True), "name": p.name + "-follow",
         "source": {"path": str(src), "follow_symlinks": True}})
    Job(p2, tmp_path / "state").run()
    assert "dst/lien.txt" in objects(s3, bucket)


def test_exclude_and_min_age(tmp_path, s3, bucket, make_profile):
    src = tmp_path / "src"
    write_file(src / "garde.txt", 10)
    write_file(src / "jeter.tmp", 10)
    write_file(src / ".snapshot" / "x", 10)
    write_file(src / "recent.txt", 10)
    old = time.time() - 3600
    for f in ("garde.txt", "jeter.tmp"):
        os.utime(src / f, (old, old))
    data = make_profile(src).model_dump(by_alias=True)
    data["source"].update(exclude=["*.tmp", ".snapshot"], min_age="10m")
    p = Profile.model_validate(data)
    res = Job(p, tmp_path / "state").run()
    assert set(objects(s3, bucket)) == {"dst/garde.txt"}
    assert res.counts[J.DEFERRED][0] == 1


def test_download_verification_and_part_growth(tmp_path, s3, bucket, make_profile):
    src = tmp_path / "src"
    write_file(src / "f.bin", 30 * MiB, 9)
    p = make_profile(src, verify="download", max_parts=4)  # 30 Mio / 4 parts -> parts de 8 Mio
    res = Job(p, tmp_path / "state").run()
    assert res.status == "completed"
    assert s3.head_object(Bucket=bucket, Key="dst/f.bin")["ETag"].strip('"').endswith("-4")


def test_part_bigger_than_memory_budget_is_streamed(tmp_path, s3, bucket, make_profile):
    src = tmp_path / "src"
    write_file(src / "f.bin", 40 * MiB, 10)
    # parts de 20 Mio, budget mémoire 16 Mio : chaque part est lue en flux, jamais entière en mémoire
    p = make_profile(src, max_parts=2, memory_budget="16MiB", part_size="5MiB", multipart_threshold="8MiB")
    res = Job(p, tmp_path / "state").run()
    assert res.status == "completed", res
    assert assert_identical(s3, bucket, src) == 1


def test_file_too_large_fails_clearly(tmp_path, s3, bucket, make_profile):
    src = tmp_path / "src"
    write_file(src / "f.bin", 12 * MiB)
    write_file(src / "ok.txt", 10)
    p = make_profile(src, max_object_size="10MiB")
    res = Job(p, tmp_path / "state").run()
    assert res.status == "failed" and res.files_done == 1
    j = J.Journal(Job(p, tmp_path / "state").journal_path)
    assert "taille maximale" in j.failed_files()[0].error


def test_flaky_network_still_completes(tree, s3_endpoint, s3, bucket, make_profile, tmp_path):
    port = int(s3_endpoint.rsplit(":", 1)[1])
    proxy = FlakyProxy(port, cut_probability=0.35, seed=7)
    try:
        p = make_profile(tree, endpoint=f"http://127.0.0.1:{proxy.port}", retries=10)
        res = Job(p, tmp_path / "state").run()
        if res.files_failed:  # au pire une seconde passe suffit
            res = Job(p, tmp_path / "state").run(retry_failed=True)
    finally:
        proxy.close()
    assert res.files_failed == 0, res
    assert proxy.cuts > 0
    assert assert_identical(s3, bucket, tree) == 157


def test_http_proxy_with_auth_and_no_proxy(tmp_path, s3_endpoint, s3, bucket, make_profile):
    src = tmp_path / "src"
    write_file(src / "a.bin", 12 * MiB, 1)
    write_file(src / "b.txt", 100, 2)
    proxy = HttpForwardProxy(require_auth="alice:s3cr3t:@")
    store = SecretStore(tmp_path / "state")
    store.set("proxy", {"username": "alice", "password": "s3cr3t:@", "proxy": f"http://127.0.0.1:{proxy.port}"})
    try:
        data = make_profile(src).model_dump(by_alias=True)
        data["network"] = {"proxy": f"http://127.0.0.1:{proxy.port}", "proxy_credentials": "ref:proxy"}
        res = Job(Profile.model_validate(data), tmp_path / "state").run()
        assert res.status == "completed", res
        assert proxy.requests > 3 and proxy.rejected == 0

        # exception no_proxy : connexion directe, le proxy ne voit rien
        before = proxy.requests
        data["name"] += "-direct"
        data["destination"]["prefix"] = "direct/"
        data["network"]["no_proxy"] = ["127.0.0.0/8"]
        res = Job(Profile.model_validate(data), tmp_path / "state").run()
        assert res.status == "completed" and proxy.requests == before
    finally:
        proxy.close()


def test_rate_limit_is_respected(tmp_path, s3, bucket, make_profile):
    src = tmp_path / "src"
    write_file(src / "f.bin", 12 * MiB, 1)
    p = make_profile(src, rate="4MiB/s")
    t0 = time.time()
    res = Job(p, tmp_path / "state").run()
    dt = time.time() - t0
    assert res.status == "completed"
    assert dt > 2.3, dt   # 12 Mio à 4 Mio/s (avec une rafale initiale)


def test_schedule_pause_blocks_then_stop(tmp_path, s3, bucket, make_profile):
    src = tmp_path / "src"
    write_file(src / "f.txt", 100)
    data = make_profile(src).model_dump(by_alias=True)
    data["schedule"] = {"timezone": "UTC", "windows": [{"days": ["all"], "from": "00:00", "to": "00:00",
                                                        "rate": "pause"}]}
    job = Job(Profile.model_validate(data), tmp_path / "state")
    threading.Timer(2.0, job.stop.set).start()
    res = job.run()
    assert res.status == "interrupted"
    assert objects(s3, bucket) == {}
    # hors pause : la reprise copie le fichier
    data["schedule"] = {"timezone": "UTC", "windows": []}
    assert Job(Profile.model_validate(data), tmp_path / "state").run().status == "completed"


def test_source_modified_during_copy_is_not_validated(tmp_path, s3, bucket, make_profile):
    src = tmp_path / "src"
    f = write_file(src / "vivant.bin", 30 * MiB, 1)
    p = make_profile(src, rate="6MiB/s", part_concurrency=1, workers=1)
    job = Job(p, tmp_path / "state")

    def modify():
        while job.stats.inflight.get(1, 0) < 5 * MiB:
            time.sleep(0.05)
        with open(f, "r+b") as fh:   # modification en place (même taille)
            fh.seek(20 * MiB)
            fh.write(b"MODIFIE" * 1000)

    threading.Thread(target=modify, daemon=True).start()
    res = job.run(retry_passes=0)
    assert res.status == "failed", res
    j = J.Journal(job.journal_path)
    assert "modifi" in j.failed_files()[0].error
    j.close()
    # le prochain passage recopie la nouvelle version, intègre
    p2 = make_profile(src)
    data = p2.model_dump(by_alias=True)
    data["name"] = p.name
    res = Job(Profile.model_validate(data), tmp_path / "state").run()
    assert res.status == "completed"
    assert assert_identical(s3, bucket, src) == 1


def test_target_change(tree, s3, bucket, make_profile, tmp_path):
    """Destination modifiée : acceptée si rien n'a été copié, sinon décision explicite."""
    from any2s3.core.engine import target_change

    state = tmp_path / "state"
    p = make_profile(tree)
    Job(p, state).run(dry_run=True)
    data = p.model_dump(by_alias=True)
    data["destination"]["prefix"] = "premier/"
    first = Profile.model_validate(data)
    res = Job(first, state).run()          # rien n'était copié : suivi conservé sans question
    assert res.status == "completed" and res.files_done == 157

    # même stockage sous une autre adresse (localhost au lieu de 127.0.0.1)
    data["destination"]["endpoint"] = data["destination"]["endpoint"].replace("127.0.0.1", "localhost")
    moved = Profile.model_validate(data)
    info = target_change(moved, Job(moved, state).journal_path)
    assert info["changed"] == ["endpoint"] and info["copied_files"] == 157
    with pytest.raises(TargetMismatch) as exc:
        Job(moved, state).run()
    assert exc.value.info["old"]["prefix"] == "premier/" and "--reset" in str(exc.value)
    res = Job(moved, state).run(keep_target=True)   # « même stockage » : rien n'est recopié
    assert res.files_done == 0 and res.status == "completed"

    data["destination"]["prefix"] = "troisieme/"
    res = Job(Profile.model_validate(data), state).run(reset=True)   # repartir de zéro
    assert res.files_done == 157
    assert sum(1 for k in objects(s3, bucket) if k.startswith("troisieme/")) == 157


def test_dry_run_sends_nothing(tree, s3, bucket, make_profile, tmp_path):
    res = Job(make_profile(tree), tmp_path / "state").run(dry_run=True)
    assert res.counts[J.PENDING][0] == 157
    assert objects(s3, bucket) == {}


def test_unreachable_s3_stops_without_failures(tmp_path, make_profile):
    """S3 injoignable, réglage « arrêter » : arrêt immédiat, rien n'est compté en échec."""
    from ..conftest import free_port

    src = tmp_path / "src"
    for i in range(60):
        write_file(src / f"f{i}.txt", 10, i)
    data = make_profile(src, endpoint=f"http://127.0.0.1:{free_port()}", retries=0, workers=2).model_dump(by_alias=True)
    data["resilience"] = {"s3_unavailable": "stop"}
    t0 = time.time()
    res = Job(Profile.model_validate(data), tmp_path / "state").run(retry_passes=0)
    assert res.status == "interrupted" and "ne répond plus" in (res.error or ""), res.error
    assert res.counts.get(J.PENDING, [0])[0] == 60 and res.files_failed == 0
    assert res.outages and res.outages[0]["kind"] == "s3" and res.outages[0]["stopped"]
    assert time.time() - t0 < 60


@pytest.mark.parametrize("exc, message", [
    (__import__("sqlite3").OperationalError("database or disk is full"), "suivi de la tâche impossible à écrire"),
    (RuntimeError("bug"), "n'ont pas pu être traités"),
])
def test_never_completed_when_files_are_left(tmp_path, make_profile, monkeypatch, exc, message):
    """Un fichier dont le statut ne peut pas être écrit : jamais « terminé », et pas de passes en boucle."""
    src = tmp_path / "src"
    for i in range(5):
        write_file(src / f"f{i}", 100, i)
    real, passes = J.Journal.set_status, []

    def broken(self, fid, *a, **k):
        if fid == 3:
            raise exc
        return real(self, fid, *a, **k)

    copy_pass = Job._copy_pass
    monkeypatch.setattr(J.Journal, "set_status", broken)
    monkeypatch.setattr(Job, "_copy_pass", lambda self, *a: (passes.append(1), copy_pass(self, *a))[1])
    profile = make_profile(src)
    res = Job(profile, tmp_path / "state").run()
    assert res.status == "failed" and message in res.error
    assert len(passes) == 1

    monkeypatch.setattr(J.Journal, "set_status", real)     # disque réparé : la relance finit le travail
    res = Job(profile, tmp_path / "state").run()
    assert res.status == "completed" and res.counts[J.DONE][0] + res.counts.get(J.SKIPPED, (0,))[0] == 5
