"""Source S3 : copie d'un bucket vers un autre (même stockage ou un autre), avec les mêmes garanties
que pour des fichiers : intégrité, métadonnées, reprise, objets modifiés, coupures de la source.

Comme les autres tests d'intégration, chacun tourne contre moto et contre le serveur S3 sur disque.
"""

from __future__ import annotations

import hashlib
import random
import threading
import time
import uuid

import boto3
import pytest
from botocore.config import Config

from any2s3.core import journal as J
from any2s3.core.engine import Job
from any2s3.core.probe import Probe
from any2s3.core.sources import S3Handle, S3Source, version_ns
from any2s3.core.transfer import mtime_str
from any2s3.profiles.model import Profile
from any2s3.secrets import SecretStore

from .test_reprise import SwitchProxy, run_bg, wait_for

MiB = 1024 * 1024


def data(n: int, seed: int) -> bytes:
    return random.Random(seed).randbytes(n)


def client(endpoint):
    return boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1", aws_access_key_id="test",
                        aws_secret_access_key="test", config=Config(s3={"addressing_style": "path"}))


@pytest.fixture
def src_bucket(s3):
    name = f"src-{uuid.uuid4().hex[:10]}"
    s3.create_bucket(Bucket=name)
    return name


def fill(s3, bucket: str) -> dict[str, bytes]:
    """Un bucket source réaliste. Renvoie {chemin relatif : contenu} de ce qui doit être copié."""
    want: dict[str, bytes] = {}

    def put(rel, body, copied=True, **kw):
        s3.put_object(Bucket=bucket, Key="data/" + rel, Body=body, **kw)
        if copied:
            want[rel] = body

    for i in range(12):
        put(f"projets/d{i % 3}/f{i:02d}.bin", data(40_000 + i, i))
    put("dossier é/fichier ü.txt", "texte accentué".encode())
    put("vide.txt", b"")
    put("archives/gros.pdf", data(13 * MiB + 123, 99), ContentType="application/pdf",
        Metadata={"mtime": "1600000000.000000000", "proprietaire": "wajdi"})
    put("brouillon.tmp", b"temporaire", copied=False)
    put(".snapshot/hier/f.bin", b"instantane", copied=False)
    s3.put_object(Bucket=bucket, Key="data/dossier-console/", Body=b"")     # « dossier » d'une console S3
    s3.put_object(Bucket=bucket, Key="ailleurs/hors-prefixe.bin", Body=b"x")  # hors du préfixe source
    return want


def s3_profile(src_endpoint, src_bucket, dst_endpoint, dst_bucket, *, name=None, src_creds="env", **copy) -> Profile:
    return Profile.model_validate({
        "name": name or f"s3-{uuid.uuid4().hex[:8]}",
        "source": {"type": "s3", "exclude": ["*.tmp", ".snapshot"],
                   "s3": {"endpoint": src_endpoint, "bucket": src_bucket, "prefix": "data", "credentials": src_creds}},
        "destination": {"endpoint": dst_endpoint, "bucket": dst_bucket, "prefix": "copie/", "credentials": "env"},
        "copy": {"workers": 4, "part_concurrency": 3, "part_size": "5MiB", "multipart_threshold": "8MiB",
                 "memory_budget": "64MiB", "retries": 3, **copy},
        "resilience": {"check_every": "1s"},
    })


def dest_objects(s3, bucket, prefix="copie/") -> dict[str, dict]:
    out = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for o in page.get("Contents", []):
            out[o["Key"][len(prefix):]] = o
    return out


def check_copy(s3, src_bucket, dst_bucket, want: dict[str, bytes]) -> None:
    got = dest_objects(s3, dst_bucket)
    assert sorted(got) == sorted(want), set(got) ^ set(want)
    for rel, body in want.items():
        obj = s3.get_object(Bucket=dst_bucket, Key="copie/" + rel)
        assert obj["Body"].read() == body, rel
        meta = obj["Metadata"]
        assert meta["sha256"] == hashlib.sha256(body).hexdigest(), rel
        src = s3.head_object(Bucket=src_bucket, Key="data/" + rel)
        assert meta["src-lastmodified"] == mtime_str(version_ns(src["LastModified"], src["ETag"])), rel
        assert meta["src-etag"] == src["ETag"].strip('"'), rel


# ====================================================================== copie
def test_bucket_to_bucket(tmp_path, s3_endpoint, s3, src_bucket, bucket):
    want = fill(s3, src_bucket)
    job = Job(s3_profile(s3_endpoint, src_bucket, s3_endpoint, bucket), tmp_path / "state")
    res = job.run()
    assert res.status == "completed", res
    assert res.files_done == len(want) and res.files_failed == 0, res
    check_copy(s3, src_bucket, bucket, want)

    # métadonnées : date d'origine portée par l'objet source, métadonnées et type de contenu gardés
    big = s3.head_object(Bucket=bucket, Key="copie/archives/gros.pdf")
    assert big["Metadata"]["mtime"] == "1600000000.000000000"
    assert big["Metadata"]["proprietaire"] == "wajdi"
    assert big["ContentType"] == "application/pdf"
    assert big["ETag"].strip('"').endswith("-3")                 # envoyé en 3 parts de 5 Mio
    # sans date d'origine : celle de l'objet sur le S3 source
    small = s3.head_object(Bucket=bucket, Key="copie/projets/d0/f00.bin")
    src = s3.head_object(Bucket=src_bucket, Key="data/projets/d0/f00.bin")
    assert small["Metadata"]["mtime"] == mtime_str(int(src["LastModified"].timestamp()) * 10**9)

    # journal : rien d'autre que ce qui était à copier ; scan sans « dossiers » ni objets hors préfixe
    j = J.Journal(job.journal_path, readonly=True)
    try:
        counts = j.counts()
    finally:
        j.close()
    assert counts[J.DONE][0] == len(want) and J.FAILED not in counts


def test_rerun_copies_only_changes(tmp_path, s3_endpoint, s3, src_bucket, bucket):
    want = fill(s3, src_bucket)
    p = s3_profile(s3_endpoint, src_bucket, s3_endpoint, bucket)
    assert Job(p, tmp_path / "state").run().files_done == len(want)

    again = Job(p, tmp_path / "state")
    res = again.run()
    assert res.status == "completed" and res.files_done == 0 and again.stats.bytes_sent == 0, res

    # un objet réécrit avec la même taille (dans la même seconde) et un nouvel objet
    new = data(40_000, 1234)
    s3.put_object(Bucket=src_bucket, Key="data/projets/d0/f00.bin", Body=new)
    s3.put_object(Bucket=src_bucket, Key="data/nouveau.bin", Body=b"nouveau")
    want["projets/d0/f00.bin"], want["nouveau.bin"] = new, b"nouveau"
    third = Job(p, tmp_path / "state")
    res = third.run()
    assert res.files_done == 2 and res.files_failed == 0, res
    check_copy(s3, src_bucket, bucket, want)


def test_existing_identical_copy_is_recognised(tmp_path, s3_endpoint, s3, src_bucket, bucket):
    """Suivi perdu (autre serveur, journal effacé) : les objets déjà copiés ne sont pas renvoyés."""
    want = fill(s3, src_bucket)
    p = s3_profile(s3_endpoint, src_bucket, s3_endpoint, bucket)
    Job(p, tmp_path / "a").run()
    res = Job(p, tmp_path / "b").run()
    assert res.files_skipped == len(want) and res.files_done == 0, res


def test_verify_download_and_other_credentials(tmp_path, s3_endpoint, s3, src_bucket, bucket):
    """Relecture complète de chaque copie ; identifiants de la source dans le coffre chiffré."""
    want = fill(s3, src_bucket)
    store = SecretStore(tmp_path / "state")
    store.set("s3-ancien", {"kind": "s3", "access_key": "ancien", "secret_key": "secret-ancien"})
    p = s3_profile(s3_endpoint, src_bucket, s3_endpoint, bucket, src_creds="ref:s3-ancien", verify="download")
    job = Job(p, tmp_path / "state", store=store)
    res = job.run()
    assert res.status == "completed" and res.files_done == len(want), res
    assert job.source.client()._request_signer._credentials.access_key == "ancien"
    check_copy(s3, src_bucket, bucket, want)


def test_between_two_storages(tmp_path, s3_endpoint, s3, s3_disk, src_bucket):
    """Source et destination sur deux stockages différents (migration d'un fournisseur à un autre)."""
    want = fill(s3, src_bucket)
    dst = client(s3_disk)
    dst.create_bucket(Bucket="cible")
    res = Job(s3_profile(s3_endpoint, src_bucket, s3_disk, "cible"), tmp_path / "state").run()
    assert res.status == "completed" and res.files_done == len(want), res
    got = dest_objects(dst, "cible")
    assert sorted(got) == sorted(want)
    for rel, body in want.items():
        assert dst.get_object(Bucket="cible", Key="copie/" + rel)["Body"].read() == body


def test_scan_lists_every_page(tmp_path, s3_endpoint, s3, src_bucket, bucket):
    """Plus de 1000 objets : la liste est paginée (simulation, rien n'est copié)."""
    for i in range(1105):
        s3.put_object(Bucket=src_bucket, Key=f"data/n/{i:05d}", Body=b"")
    job = Job(s3_profile(s3_endpoint, src_bucket, s3_endpoint, bucket), tmp_path / "state")
    res = job.run(dry_run=True)
    assert res.scan["files"] == 1105, res.scan
    assert not dest_objects(s3, bucket)


def test_min_age_defers_recent_objects(tmp_path, s3_endpoint, s3, src_bucket, bucket):
    s3.put_object(Bucket=src_bucket, Key="data/recent.bin", Body=b"tout frais")
    p = s3_profile(s3_endpoint, src_bucket, s3_endpoint, bucket)
    d = p.model_dump(by_alias=True)
    d["source"]["min_age"] = "1h"
    res = Job(Profile.model_validate(d), tmp_path / "state").run()
    assert res.files_done == 0 and res.scan["deferred"] == 1, res


# ====================================================================== changements de la source
def test_object_replaced_during_copy(tmp_path, s3_endpoint, s3, src_bucket, bucket, monkeypatch):
    """Objet remplacé pendant son envoi : jamais validé (If-Match), recopié au lancement suivant."""
    old, new = data(13 * MiB, 1), data(13 * MiB, 2)
    s3.put_object(Bucket=src_bucket, Key="data/gros.bin", Body=old)
    p = s3_profile(s3_endpoint, src_bucket, s3_endpoint, bucket, verify="size", part_concurrency=1, workers=1)
    real = S3Handle.pread
    state = {"n": 0}

    def pread(self, size, offset):
        state["n"] += 1
        if state["n"] == 2:
            time.sleep(1.1)   # autre seconde : le nouvel objet n'a pas la même date
            s3.put_object(Bucket=src_bucket, Key="data/gros.bin", Body=new)
        return real(self, size, offset)

    monkeypatch.setattr(S3Handle, "pread", pread)
    res = Job(p, tmp_path / "state").run(retry_passes=0)
    assert res.files_done == 0 and res.files_failed == 1, res
    with pytest.raises(Exception):
        s3.head_object(Bucket=bucket, Key="copie/gros.bin")
    monkeypatch.setattr(S3Handle, "pread", real)

    res = Job(p, tmp_path / "state").run()
    assert res.files_done == 1, res
    assert s3.get_object(Bucket=bucket, Key="copie/gros.bin")["Body"].read() == new


def test_object_deleted_after_scan_is_a_plain_failure(tmp_path, s3_endpoint, s3, src_bucket, bucket, monkeypatch):
    """Un objet supprimé entre le scan et sa copie : échec de ce seul objet, pas une coupure de la source."""
    for i in range(3):
        s3.put_object(Bucket=src_bucket, Key=f"data/f{i}", Body=b"contenu %d" % i)
    p = s3_profile(s3_endpoint, src_bucket, s3_endpoint, bucket)
    real = S3Source.scan

    def scan(self, *a, **kw):
        out = real(self, *a, **kw)
        s3.delete_object(Bucket=src_bucket, Key="data/f1")
        return out

    monkeypatch.setattr(S3Source, "scan", scan)
    job = Job(p, tmp_path / "state")
    res = job.run(retry_passes=0)
    assert res.files_done == 2 and res.files_failed == 1 and not res.outages, res
    j = J.Journal(job.journal_path, readonly=True)
    try:
        failed = list(j.files_to_copy((J.FAILED,)))
    finally:
        j.close()
    assert "introuvable" in failed[0].error


def test_resume_interrupted_multipart(tmp_path, s3_endpoint, s3, src_bucket, bucket):
    """Arrêt au milieu d'un gros objet : la relance reprend aux parts manquantes, sans tout renvoyer."""
    body = data(30 * MiB + 7, 5)
    s3.put_object(Bucket=src_bucket, Key="data/tres-gros.bin", Body=body)
    p = s3_profile(s3_endpoint, src_bucket, s3_endpoint, bucket, workers=1, part_concurrency=1, rate="8MiB/s",
                   verify="sha256")
    job = Job(p, tmp_path / "state")
    t, box = run_bg(job)

    def parts_done():
        j = job.journal
        return j is not None and any(j.done_parts(fid) for fid, _u, _k in j.all_uploads()) and \
            sum(len(j.done_parts(fid)) for fid, _u, _k in j.all_uploads()) >= 2

    wait_for(parts_done, timeout=60)
    job.stop.set()
    t.join(60)
    assert box["res"].status == "interrupted"

    again = Job(p, tmp_path / "state")
    res = again.run()
    assert res.status == "completed" and res.files_done == 1, res
    assert again.stats.bytes_resumed >= 2 * 5 * MiB
    assert again.stats.bytes_sent < len(body)
    assert s3.get_object(Bucket=bucket, Key="copie/tres-gros.bin")["Body"].read() == body


# ====================================================================== coupure de la source
def test_source_s3_outage_waits_then_resumes(tmp_path, s3_endpoint, s3, src_bucket, bucket):
    for i in range(20):
        s3.put_object(Bucket=src_bucket, Key=f"data/f{i:02d}", Body=data(150_000, i))
    proxy = SwitchProxy(int(s3_endpoint.rsplit(":", 1)[1]))
    try:
        p = s3_profile(f"http://127.0.0.1:{proxy.port}", src_bucket, s3_endpoint, bucket, workers=2,
                       part_concurrency=1, rate="1MiB/s", retries=1)
        job = Job(p, tmp_path / "state")
        t, box = run_bg(job)
        wait_for(lambda: job.stats.files_done >= 3, timeout=60)
        proxy.cut()
        wait_for(lambda: job.outage is not None, timeout=60)
        assert job.outage_view()["kind"] == "source"
        time.sleep(2)
        proxy.up = True
        t.join(180)
        res = box["res"]
        j = J.Journal(job.journal_path, readonly=True)
        try:
            errors = [(r.relpath, r.error) for r in j.files_to_copy((J.FAILED,))]
        finally:
            j.close()
        assert res.status == "completed" and res.files_failed == 0, (res, errors)
        # un objet envoyé juste avant la coupure, mais pas encore vérifié, revient dans la file : au passage
        # suivant il est reconnu identique sur la destination (non renvoyé)
        assert res.files_done + res.files_skipped == 20, res
        assert res.outages and res.outages[0]["kind"] == "source", res
        for i in range(20):
            got = s3.get_object(Bucket=bucket, Key=f"copie/f{i:02d}")["Body"].read()
            assert got == data(150_000, i), i
    finally:
        proxy.close()


def test_source_s3_unreachable_at_start_then_back(tmp_path, s3_endpoint, s3, src_bucket, bucket):
    s3.put_object(Bucket=src_bucket, Key="data/a", Body=b"a")
    proxy = SwitchProxy(int(s3_endpoint.rsplit(":", 1)[1]))
    proxy.up = False
    try:
        p = s3_profile(f"http://127.0.0.1:{proxy.port}", src_bucket, s3_endpoint, bucket, retries=1)
        job = Job(p, tmp_path / "state")
        t, box = run_bg(job)
        wait_for(lambda: job.outage is not None, timeout=60)
        proxy.up = True
        t.join(120)
        assert box["res"].status == "completed" and box["res"].files_done == 1, box["res"]
    finally:
        proxy.close()


# ====================================================================== test de connexion
def test_probe_source_bucket(tmp_path, s3_endpoint, s3, src_bucket, bucket):
    fill(s3, src_bucket)
    store = SecretStore(tmp_path)
    snap = Probe(s3_profile(s3_endpoint, src_bucket, s3_endpoint, bucket), store).run()
    src = snap["steps"][0]
    assert src["label"] == "Source : bucket S3 lisible"
    assert src["status"] == "ok" and src_bucket in src["detail"] and "lecture vérifiée" in src["detail"], src

    snap = Probe(s3_profile(s3_endpoint, "absent-" + src_bucket, s3_endpoint, bucket), store).run()
    assert snap["steps"][0]["status"] == "fail" and "n'existe pas" in snap["steps"][0]["detail"], snap["steps"][0]

    snap = Probe(s3_profile("http://127.0.0.1:9", src_bucket, s3_endpoint, bucket), store).run()
    assert snap["steps"][0]["status"] == "fail" and "injoignable" in snap["steps"][0]["detail"], snap["steps"][0]
    # la destination est testée quand même : les deux problèmes se voient en une fois
    assert snap["steps"][-1]["status"] == "ok", snap["steps"][-1]


# ====================================================================== unitaire : scan
class _FakeS3:
    def __init__(self, contents):
        self.contents = contents

    def list_objects_v2(self, **kw):
        return {"Contents": self.contents, "IsTruncated": False}


def test_scan_rules(tmp_path):
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).replace(year=2025)
    p = s3_profile("http://x", "src", "http://y", "dst")
    src = S3Source(p, SecretStore(tmp_path))
    src._client = _FakeS3([
        {"Key": "data/ok.bin", "Size": 3, "LastModified": now, "ETag": '"a"'},
        {"Key": "data/froid.bin", "Size": 3, "LastModified": now, "ETag": '"b"', "StorageClass": "GLACIER"},
        {"Key": "data/rep/", "Size": 0, "LastModified": now, "ETag": '"c"'},
        {"Key": "data/bizarre/", "Size": 5, "LastModified": now, "ETag": '"d"'},
        {"Key": "data/x/.snapshot/y", "Size": 1, "LastModified": now, "ETag": '"e"'},
        {"Key": "data/ctl\x01.bin", "Size": 1, "LastModified": now, "ETag": '"f"'},
    ])
    j = J.Journal(tmp_path / "j.db")
    try:
        stats, _ = src.scan(j, prefix="copie/", exclude=[".snapshot"], min_age=0)
        assert (stats.files, stats.excluded) == (1, 3), stats
        rows = {r.relpath: r for r in j.files_to_copy((J.PENDING,))}
        assert list(rows) == [b"ok.bin"] and rows[b"ok.bin"].key == "copie/ok.bin"
    finally:
        j.close()
    # même date, autre ETag : autre version
    assert version_ns(now, '"a"') != version_ns(now, '"b"')
    assert version_ns(now, '"a"') // 10**9 == int(now.timestamp())


def test_profile_model_and_export():
    p = s3_profile("http://ancien:9000", "vieux", "http://neuf", "neuf")
    assert p.source.label == "s3://vieux/data/ (http://ancien:9000)"
    text = p.to_yaml()
    assert "type: s3" in text and "follow_symlinks" not in text
    assert Profile.model_validate(__import__("yaml").safe_load(text)).source.s3.bucket == "vieux"
    files = Profile.model_validate({"name": "f", "source": {"path": "/mnt"}, "destination": {"bucket": "bb"}})
    assert files.source.type == "files" and "type:" not in files.to_yaml()   # lisible par les versions 0.7
    with pytest.raises(Exception, match="bucket source obligatoire"):
        Profile.model_validate({"name": "f", "source": {"type": "s3"}, "destination": {"bucket": "bb"}})
    with pytest.raises(Exception, match="répertoire source obligatoire"):
        Profile.model_validate({"name": "f", "source": {"type": "files"}, "destination": {"bucket": "bb"}})
