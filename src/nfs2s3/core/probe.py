"""« nfs2s3 test » : vérifie la source, l'accès S3 (proxy compris) et les capacités du stockage."""

from __future__ import annotations

import base64
import hashlib
import os
import time
import uuid
from dataclasses import dataclass

from .transfer import describe


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


def probe(profile, client) -> list[Check]:
    checks: list[Check] = []
    src = profile.source.path
    if os.path.isdir(src) and os.access(src, os.R_OK | os.X_OK):
        checks.append(Check("source lisible", True, src))
    else:
        checks.append(Check("source lisible", False, f"{src} introuvable ou illisible"))

    bucket = profile.destination.bucket
    t0 = time.time()
    try:
        client.list_objects_v2(Bucket=bucket, MaxKeys=1, Prefix=profile.destination.prefix)
        checks.append(Check("connexion S3 et liste du bucket", True, f"{(time.time() - t0) * 1000:.0f} ms"))
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("connexion S3 et liste du bucket", False, describe(exc)))
        return checks

    key = f"{profile.destination.prefix}.nfs2s3-test-{uuid.uuid4().hex}"
    body = os.urandom(1024)
    md5 = hashlib.md5(body).digest()
    try:
        resp = client.put_object(Bucket=bucket, Key=key, Body=body, ContentMD5=base64.b64encode(md5).decode(),
                                 Metadata={"sha256": hashlib.sha256(body).hexdigest(), "mtime": "0.000000000"})
        etag = resp.get("ETag", "").strip('"')
        checks.append(Check("écriture (PutObject + Content-MD5)", True))
        checks.append(Check("ETag = MD5 (contrôle d'intégrité)", etag == md5.hex(),
                            "oui" if etag == md5.hex() else
                            f"non ({etag}) : chiffrement côté serveur ? régler copy.check_etag: false"))
        head = client.head_object(Bucket=bucket, Key=key)
        meta = {k.lower(): v for k, v in head.get("Metadata", {}).items()}
        checks.append(Check("métadonnées x-amz-meta conservées", meta.get("sha256") == hashlib.sha256(body).hexdigest()))
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("écriture (PutObject + Content-MD5)", False, describe(exc)))
    finally:
        try:
            client.delete_object(Bucket=bucket, Key=key)
        except Exception as exc:  # noqa: BLE001
            checks.append(Check("suppression de l'objet de test", False, f"{key} : {describe(exc)}"))

    try:
        up = client.create_multipart_upload(Bucket=bucket, Key=key + ".mpu")
        client.abort_multipart_upload(Bucket=bucket, Key=key + ".mpu", UploadId=up["UploadId"])
        checks.append(Check("upload multipart (création / annulation)", True))
    except Exception as exc:  # noqa: BLE001
        checks.append(Check("upload multipart (création / annulation)", False, describe(exc)))
    return checks
