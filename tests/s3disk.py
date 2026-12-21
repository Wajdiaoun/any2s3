"""Mini serveur S3 sur disque, pour tester les très gros fichiers.

moto garde chaque objet en mémoire (un objet de 6 Gio ne tient pas dans une petite
machine de test). Ce serveur écrit tout en flux sur disque et implémente le
strict nécessaire à any2s3 : PutObject, multipart complet (avec ListParts),
HeadObject, GetObject (avec Range et If-Match), DeleteObject, ListObjectsV2 (paginée),
ListMultipartUploads. Il sert aussi de source S3 dans les tests.
Il vérifie Content-MD5 comme S3 et calcule les ETag comme S3. Aucune
authentification : réservé aux tests.
"""

from __future__ import annotations

import hashlib
import base64
import json
import os
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
from xml.sax.saxutils import escape

CHUNK = 1 << 20
NS = 'xmlns="http://s3.amazonaws.com/doc/2006-03-01/"'


class S3DiskServer:
    def __init__(self, root: str | Path, host: str = "127.0.0.1", port: int = 0):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        handler = type("H", (_Handler,), {"store": self})
        self.httpd = ThreadingHTTPServer((host, port), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.endpoint = f"http://{host}:{self.port}"
        self.lock = threading.Lock()
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    # chemins
    def bucket(self, b: str) -> Path:
        return self.root / b

    def obj(self, b: str, key: str) -> Path:
        return self.bucket(b) / "objects" / hashlib.sha1(key.encode()).hexdigest()

    def upload(self, b: str, upload_id: str) -> Path:
        return self.bucket(b) / "uploads" / re.sub(r"[^A-Za-z0-9-]", "", upload_id)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    store: S3DiskServer

    def log_message(self, *args):
        pass

    # ------------------------------------------------------------ outils
    def _parse(self):
        u = urlsplit(self.path)
        parts = u.path.lstrip("/").split("/", 1)
        bucket = unquote(parts[0])
        key = unquote(parts[1]) if len(parts) > 1 else ""
        q = {k: v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
        return bucket, key, q

    def _send(self, code: int, body: bytes = b"", headers: dict | None = None, ctype: str = "application/xml"):
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if body or code not in (204, 304):
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, code: int, s3code: str, msg: str = ""):
        body = f'<?xml version="1.0" encoding="UTF-8"?><Error><Code>{s3code}</Code><Message>{escape(msg)}</Message></Error>'
        self._send(code, body.encode())

    def _drain(self):
        n = int(self.headers.get("Content-Length") or 0)
        while n > 0:
            n -= len(self.rfile.read(min(CHUNK, n)))

    def _receive(self, dest: Path) -> tuple[str, int] | None:
        """Reçoit le corps en flux dans dest ; vérifie Content-MD5. None si refusé (réponse déjà envoyée)."""
        n = int(self.headers.get("Content-Length") or 0)
        md5 = hashlib.md5()
        tmp = dest.with_name(dest.name + f".tmp-{uuid.uuid4().hex}")
        tmp.parent.mkdir(parents=True, exist_ok=True)
        total = 0
        with open(tmp, "wb") as fh:
            while total < n:
                chunk = self.rfile.read(min(CHUNK, n - total))
                if not chunk:
                    break
                fh.write(chunk)
                md5.update(chunk)
                total += len(chunk)
        if total != n:
            tmp.unlink(missing_ok=True)
            self.close_connection = True
            return None
        given = self.headers.get("Content-MD5")
        if given and base64.b64decode(given) != md5.digest():
            tmp.unlink(missing_ok=True)
            self._error(400, "BadDigest", "The Content-MD5 you specified did not match what we received.")
            return None
        os.replace(tmp, dest)
        return md5.hexdigest(), total

    def _meta_headers(self) -> dict:
        meta = {k.lower(): v for k, v in self.headers.items() if k.lower().startswith("x-amz-meta-")}
        if self.headers.get("Content-Type"):
            meta["content-type"] = self.headers["Content-Type"]
        return meta

    # ------------------------------------------------------------ verbes
    def do_PUT(self):
        b, key, q = self._parse()
        st = self.store
        if not key:
            st.bucket(b).mkdir(parents=True, exist_ok=True)
            self._drain()
            return self._send(200)
        if not st.bucket(b).exists():
            self._drain()
            return self._error(404, "NoSuchBucket")
        if "uploadId" in q:
            up = st.upload(b, q["uploadId"])
            if not up.exists():
                self._drain()
                return self._error(404, "NoSuchUpload")
            n = int(q["partNumber"])
            got = self._receive(up / f"part-{n:05d}")
            if got is None:
                return
            (up / f"part-{n:05d}.etag").write_text(got[0])
            return self._send(200, headers={"ETag": f'"{got[0]}"'})
        obj = st.obj(b, key)
        got = self._receive(obj.with_suffix(".data"))
        if got is None:
            return
        meta = {"key": key, "etag": got[0], "size": got[1], "meta": self._meta_headers()}
        obj.with_suffix(".json").write_text(json.dumps(meta))
        self._send(200, headers={"ETag": f'"{got[0]}"'})

    def do_POST(self):
        b, key, q = self._parse()
        st = self.store
        if "uploads" in q:
            self._drain()
            upload_id = uuid.uuid4().hex
            up = st.upload(b, upload_id)
            up.mkdir(parents=True)
            (up / "info.json").write_text(json.dumps({"key": key, "meta": self._meta_headers()}))
            body = (f'<?xml version="1.0" encoding="UTF-8"?><InitiateMultipartUploadResult {NS}><Bucket>{b}</Bucket>'
                    f'<Key>{escape(key)}</Key><UploadId>{upload_id}</UploadId></InitiateMultipartUploadResult>')
            return self._send(200, body.encode())
        if "uploadId" in q:
            n = int(self.headers.get("Content-Length") or 0)
            xml = self.rfile.read(n).decode()
            up = st.upload(b, q["uploadId"])
            if not up.exists():
                return self._error(404, "NoSuchUpload")
            import xml.etree.ElementTree as ET

            parts = []
            for el in ET.fromstring(xml).iter():
                if el.tag.split("}")[-1] == "Part":
                    fields = {c.tag.split("}")[-1]: (c.text or "") for c in el}
                    parts.append((int(fields["PartNumber"]), fields["ETag"].strip('"')))
            md5s = b""
            obj = st.obj(b, key)
            tmp = obj.with_name(obj.name + f".tmp-{uuid.uuid4().hex}")
            tmp.parent.mkdir(parents=True, exist_ok=True)
            size = 0
            with open(tmp, "wb") as out:
                for num, etag in parts:
                    p = up / f"part-{num:05d}"
                    real = (up / f"part-{num:05d}.etag").read_text() if p.exists() else None
                    if real != etag:
                        out.close()
                        tmp.unlink(missing_ok=True)
                        return self._error(400, "InvalidPart", f"part {num}")
                    md5s += bytes.fromhex(etag)
                    with open(p, "rb") as fh:
                        shutil.copyfileobj(fh, out, CHUNK)
                    size += p.stat().st_size
            os.replace(tmp, obj.with_suffix(".data"))
            etag = f"{hashlib.md5(md5s).hexdigest()}-{len(parts)}"
            info = json.loads((up / "info.json").read_text())
            obj.with_suffix(".json").write_text(json.dumps({"key": key, "etag": etag, "size": size,
                                                            "meta": info["meta"]}))
            shutil.rmtree(up)
            body = (f'<?xml version="1.0" encoding="UTF-8"?><CompleteMultipartUploadResult {NS}><Bucket>{b}</Bucket>'
                    f'<Key>{escape(key)}</Key><ETag>"{etag}"</ETag></CompleteMultipartUploadResult>')
            return self._send(200, body.encode())
        self._drain()
        self._error(400, "NotImplemented")

    def _head_or_get(self, with_body: bool):
        b, key, q = self._parse()
        st = self.store
        if not key:
            if "uploads" in q:
                return self._list_uploads(b)
            return self._list_objects(b, q)
        if "uploadId" in q:
            return self._list_parts(b, key, q)
        obj = st.obj(b, key)
        meta_file = obj.with_suffix(".json")
        if not meta_file.exists():
            return self._error(404, "NoSuchKey") if with_body else self._send(404)
        meta = json.loads(meta_file.read_text())
        data_file = obj.with_suffix(".data")
        user = dict(meta["meta"])
        ctype = user.pop("content-type", "binary/octet-stream")
        headers = {"ETag": f'"{meta["etag"]}"', "Last-Modified": formatdate(data_file.stat().st_mtime, usegmt=True),
                   "Accept-Ranges": "bytes", **user}
        if_match = self.headers.get("If-Match")
        if if_match and if_match.strip().strip('"') not in (meta["etag"], "*"):
            return self._error(412, "PreconditionFailed", "At least one of the pre-conditions you specified did not hold")
        size = meta["size"]
        start, end, code = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng:
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng.strip())
            if not m or (not m.group(1) and not m.group(2)):
                return self._error(416, "InvalidRange", "The requested range is not satisfiable")
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:   # bytes=-N : les N derniers octets
                start, end = max(0, size - int(m.group(2))), size - 1
            if start >= size or start > end:
                return self._error(416, "InvalidRange", "The requested range is not satisfiable")
            code = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        length = end - start + 1 if size else 0
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(length if with_body else size))
        self.send_header("Content-Type", ctype)
        self.end_headers()
        if not with_body:
            return
        with open(data_file, "rb") as fh:
            fh.seek(start)
            left = length
            while left > 0:
                chunk = fh.read(min(CHUNK, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def do_HEAD(self):
        self._head_or_get(False)

    def do_GET(self):
        self._head_or_get(True)

    def do_DELETE(self):
        b, key, q = self._parse()
        st = self.store
        if "uploadId" in q:
            up = st.upload(b, q["uploadId"])
            if not up.exists():
                return self._error(404, "NoSuchUpload")
            shutil.rmtree(up)
            return self._send(204)
        obj = st.obj(b, key)
        for suffix in (".json", ".data"):
            obj.with_suffix(suffix).unlink(missing_ok=True)
        self._send(204)

    # ------------------------------------------------------------ listes
    def _list_parts(self, b, key, q):
        up = self.store.upload(b, q["uploadId"])
        if not up.exists():
            return self._error(404, "NoSuchUpload")
        marker = int(q.get("part-number-marker", 0) or 0)
        maxp = int(q.get("max-parts", 1000) or 1000)
        nums = sorted(int(p.name[5:]) for p in up.glob("part-?????") if not p.name.endswith(".etag"))
        nums = [n for n in nums if n > marker]
        page, more = nums[:maxp], len(nums) > maxp
        xml = [f'<?xml version="1.0" encoding="UTF-8"?><ListPartsResult {NS}><Bucket>{b}</Bucket>'
               f'<Key>{escape(key)}</Key><UploadId>{q["uploadId"]}</UploadId>'
               f'<IsTruncated>{"true" if more else "false"}</IsTruncated>']
        if more:
            xml.append(f"<NextPartNumberMarker>{page[-1]}</NextPartNumberMarker>")
        for n in page:
            p = up / f"part-{n:05d}"
            etag = (up / f"part-{n:05d}.etag").read_text()
            xml.append(f'<Part><PartNumber>{n}</PartNumber><ETag>"{etag}"</ETag><Size>{p.stat().st_size}</Size></Part>')
        xml.append("</ListPartsResult>")
        self._send(200, "".join(xml).encode())

    def _list_uploads(self, b):
        xml = [f'<?xml version="1.0" encoding="UTF-8"?><ListMultipartUploadsResult {NS}><Bucket>{b}</Bucket>']
        for up in sorted((self.store.bucket(b) / "uploads").glob("*")):
            info = json.loads((up / "info.json").read_text())
            xml.append(f"<Upload><Key>{escape(info['key'])}</Key><UploadId>{up.name}</UploadId></Upload>")
        xml.append("<IsTruncated>false</IsTruncated></ListMultipartUploadsResult>")
        self._send(200, "".join(xml).encode())

    def _list_objects(self, b, q):
        if not self.store.bucket(b).exists():
            return self._error(404, "NoSuchBucket")
        prefix = q.get("prefix", "")
        after = q.get("continuation-token") or q.get("start-after") or ""
        items = []
        for m in (self.store.bucket(b) / "objects").glob("*.json"):
            meta = json.loads(m.read_text())
            if meta["key"].startswith(prefix) and meta["key"] > after:
                try:
                    meta["mtime"] = m.with_suffix(".data").stat().st_mtime
                except FileNotFoundError:
                    continue
                items.append(meta)
        items.sort(key=lambda m: m["key"])
        maxk = int(q.get("max-keys", 1000) or 1000)
        page, more = items[:maxk], len(items) > maxk
        xml = [f'<?xml version="1.0" encoding="UTF-8"?><ListBucketResult {NS}><Name>{b}</Name>'
               f"<Prefix>{escape(prefix)}</Prefix><KeyCount>{len(page)}</KeyCount>"
               f"<MaxKeys>{maxk}</MaxKeys><IsTruncated>{'true' if more else 'false'}</IsTruncated>"]
        if more:
            xml.append(f"<NextContinuationToken>{escape(page[-1]['key'])}</NextContinuationToken>")
        for m in page:
            lm = datetime.fromtimestamp(m["mtime"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
            xml.append(f'<Contents><Key>{escape(m["key"])}</Key><LastModified>{lm}</LastModified>'
                       f'<Size>{m["size"]}</Size><ETag>"{m["etag"]}"</ETag><StorageClass>STANDARD</StorageClass></Contents>')
        xml.append("</ListBucketResult>")
        self._send(200, "".join(xml).encode())
