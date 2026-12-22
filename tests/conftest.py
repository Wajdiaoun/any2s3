"""Fixtures communes : serveur S3 local (moto), proxys de test, profils."""

from __future__ import annotations

import os
import random
import select
import socket
import threading
import uuid
from pathlib import Path

import boto3
import pytest
from botocore.config import Config

from any2s3.profiles.model import Profile

import logging
logging.getLogger("werkzeug").setLevel(logging.ERROR)
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
# langue des messages : français pour les tests existants, quelle que soit la langue de la machine
for _var in ("ANY2S3_LANG", "LC_ALL", "LC_MESSAGES", "LANG"):
    os.environ.pop(_var, None)


@pytest.fixture(autouse=True)
def _langue_par_defaut():
    """Chaque test repart en français : la commande en ligne règle la langue pour tout le processus."""
    from any2s3 import i18n
    yield
    i18n.set_default(None)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session", params=["moto", "disque"])
def s3_endpoint(request, tmp_path_factory):
    """Chaque test d'intégration tourne contre deux serveurs : moto, et un serveur S3 sur disque."""
    if request.param == "moto":
        from moto.server import ThreadedMotoServer

        port = free_port()
        server = ThreadedMotoServer(ip_address="127.0.0.1", port=port, verbose=False)
        server.start()
        yield f"http://127.0.0.1:{port}"
        server.stop()
    else:
        from .s3disk import S3DiskServer

        server = S3DiskServer(tmp_path_factory.mktemp("s3disk")).start()
        yield server.endpoint
        server.stop()


@pytest.fixture(scope="session")
def s3_disk(tmp_path_factory):
    from .s3disk import S3DiskServer

    server = S3DiskServer(tmp_path_factory.mktemp("s3disk-big")).start()
    yield server.endpoint
    server.stop()


@pytest.fixture
def s3(s3_endpoint):
    return boto3.client("s3", endpoint_url=s3_endpoint, region_name="us-east-1",
                        aws_access_key_id="test", aws_secret_access_key="test",
                        config=Config(s3={"addressing_style": "path"}))


@pytest.fixture
def bucket(s3):
    name = f"b-{uuid.uuid4().hex[:12]}"
    s3.create_bucket(Bucket=name)
    return name


@pytest.fixture
def make_profile(tmp_path, s3_endpoint, bucket):
    def _make(source: Path, endpoint: str | None = None, name: str | None = None, **copy) -> Profile:
        data = {
            "name": name or f"t-{uuid.uuid4().hex[:8]}",
            "source": {"path": str(source)},
            "destination": {"endpoint": endpoint or s3_endpoint, "bucket": bucket, "prefix": "dst/",
                            "credentials": "env"},
            "copy": {"workers": 4, "part_concurrency": 3, "part_size": "5MiB", "multipart_threshold": "8MiB",
                     "memory_budget": "64MiB", "retries": 6, **copy},
        }
        return Profile.model_validate(data)

    return _make


def write_file(path: Path, size: int, seed: int = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(seed)
    with open(path, "wb") as fh:
        left = size
        while left:
            n = min(left, 1 << 20)
            fh.write(rnd.randbytes(n))
            left -= n
    return path


# ------------------------------------------------------------------ proxys de test
class _Base:
    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(128)
        self.port = self.sock.getsockname()[1]
        self.running = True
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while self.running:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(c,), daemon=True).start()

    def close(self):
        self.running = False
        self.sock.close()

    @staticmethod
    def pump(a, b, on_bytes=None):
        try:
            while True:
                r, _, _ = select.select([a, b], [], [], 30)
                if not r:
                    return
                for s in r:
                    data = s.recv(65536)
                    if not data:
                        return
                    if on_bytes and on_bytes(len(data)) is False:
                        return
                    (b if s is a else a).sendall(data)
        except OSError:
            return
        finally:
            for s in (a, b):
                try:
                    s.close()
                except OSError:
                    pass


class FlakyProxy(_Base):
    """Proxy TCP qui coupe brutalement des connexions en plein transfert.

    La 1re connexion et une connexion sur trois sont coupées après 64 Kio à 2 Mio ; les autres
    au hasard selon cut_probability.
    """

    def __init__(self, target_port: int, cut_probability: float = 0.3, seed: int = 1):
        self.target = target_port
        self.p = cut_probability
        self.rnd = random.Random(seed)
        self.cuts = 0
        self.connections = 0
        self.lock = threading.Lock()
        super().__init__()

    def handle(self, client):
        upstream = socket.create_connection(("127.0.0.1", self.target))
        with self.lock:
            self.connections += 1
            cut = self.connections % 3 == 1 or self.rnd.random() < self.p
            limit = self.rnd.randint(64 * 1024, 2 * 1024 * 1024) if cut else None
        sent = [0]

        def on_bytes(n):
            sent[0] += n
            if limit is not None and sent[0] > limit:
                with self.lock:
                    self.cuts += 1
                return False
            return True

        self.pump(client, upstream, on_bytes)


class HttpForwardProxy(_Base):
    """Proxy HTTP minimal (requêtes en forme absolue) qui compte les requêtes et vérifie l'authentification."""

    def __init__(self, require_auth: str | None = None):
        self.requests = 0
        self.rejected = 0
        self.require_auth = require_auth
        super().__init__()

    def handle(self, client):
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = client.recv(65536)
            if not chunk:
                client.close()
                return
            buf += chunk
        head, rest = buf.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        method, url, version = lines[0].split(" ", 2)
        headers = lines[1:]
        if self.require_auth is not None:
            import base64

            expected = "Basic " + base64.b64encode(self.require_auth.encode()).decode()
            if not any(h.lower().startswith("proxy-authorization:") and h.split(":", 1)[1].strip() == expected
                       for h in headers):
                self.rejected += 1
                client.sendall(b"HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic\r\n"
                               b"Content-Length: 0\r\nConnection: close\r\n\r\n")
                client.close()
                return
        from urllib.parse import urlsplit

        u = urlsplit(url)
        upstream = socket.create_connection((u.hostname, u.port or 80))
        path = u.path + (f"?{u.query}" if u.query else "")
        kept = [h for h in headers if not h.lower().startswith(("proxy-", "connection:"))]
        req = f"{method} {path} {version}\r\n" + "\r\n".join(kept + ["Connection: close"]) + "\r\n\r\n"
        self.requests += 1
        upstream.sendall(req.encode("latin-1") + rest)
        self.pump(client, upstream)
