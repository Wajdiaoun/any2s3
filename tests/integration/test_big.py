"""Gros fichier au-delà de la limite d'un PutObject (5 Gio). Long : lancer avec NFS2S3_BIG_TEST=6 (taille en Gio)."""

from __future__ import annotations

import os
import subprocess
import time

import pytest

from nfs2s3.core.engine import Job

from .test_copy import sha256_file

GiB = 1 << 30
SIZE_GIB = float(os.environ.get("NFS2S3_BIG_TEST", "0"))

pytestmark = [pytest.mark.slow,
              pytest.mark.skipif(SIZE_GIB <= 0, reason="test long : définir NFS2S3_BIG_TEST=<taille en Gio>")]


def test_file_larger_than_5gib(tmp_path, s3_disk):
    import boto3

    from nfs2s3.profiles.model import Profile

    s3 = boto3.client("s3", endpoint_url=s3_disk, region_name="us-east-1")
    bucket = "gros-fichiers"
    s3.create_bucket(Bucket=bucket)
    src = tmp_path / "src"
    src.mkdir()
    big = src / "enorme.bin"
    size = int(SIZE_GIB * GiB) + 12345
    with open(big, "wb") as fh:
        subprocess.run(["head", "-c", str(size), "/dev/urandom"], stdout=fh, check=True)
    p = Profile.model_validate({
        "name": "gros", "source": {"path": str(src)},
        "destination": {"endpoint": s3_disk, "bucket": bucket, "prefix": "dst/", "credentials": "env"},
        "copy": {"part_size": "64MiB", "multipart_threshold": "64MiB", "memory_budget": "512MiB",
                 "workers": 2, "part_concurrency": 4, "verify": "download"}})
    t0 = time.time()
    res = Job(p, tmp_path / "state").run()
    dt = time.time() - t0
    assert res.status == "completed", res
    head = s3.head_object(Bucket=bucket, Key="dst/enorme.bin")
    assert head["ContentLength"] == size
    assert head["Metadata"]["sha256"] == sha256_file(big)
    print(f"\n{size / GiB:.2f} Gio copiés et vérifiés en {dt:.0f}s ({size / dt / (1 << 20):.0f} Mio/s), "
          f"ETag {head['ETag']}")


def test_huge_parts_streamed_like_a_5tib_file(tmp_path, s3_disk):
    """Un fichier de 5 Tio exige des parts d'environ 525 Mio (10 000 parts max). On reproduit ce cas
    à petite échelle : max_parts=6 force des parts de plusieurs centaines de Mio, plus grosses que
    le budget mémoire, donc lues et envoyées en flux."""
    import boto3

    from nfs2s3.profiles.model import Profile

    s3 = boto3.client("s3", endpoint_url=s3_disk, region_name="us-east-1")
    bucket = "parts-geantes"
    s3.create_bucket(Bucket=bucket)
    src = tmp_path / "src"
    src.mkdir()
    big = src / "geant.bin"
    size = int(min(SIZE_GIB, 3) * GiB) + 999
    with open(big, "wb") as fh:
        subprocess.run(["head", "-c", str(size), "/dev/urandom"], stdout=fh, check=True)
    p = Profile.model_validate({
        "name": "geant", "source": {"path": str(src)},
        "destination": {"endpoint": s3_disk, "bucket": bucket, "prefix": "dst/", "credentials": "env"},
        "copy": {"part_size": "64MiB", "multipart_threshold": "64MiB", "memory_budget": "256MiB",
                 "max_parts": 6, "workers": 1, "part_concurrency": 3, "verify": "sha256"}})
    res = Job(p, tmp_path / "state").run()
    assert res.status == "completed", res
    head = s3.head_object(Bucket=bucket, Key="dst/geant.bin")
    assert head["ContentLength"] == size and head["ETag"].strip('"').endswith("-6")
    assert head["Metadata"]["sha256"] == sha256_file(big)
