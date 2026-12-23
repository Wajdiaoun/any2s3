"""Coffre de secrets local : clés S3 et identifiants proxy chiffrés (AES-256-GCM).

La clé maître vit dans un fichier séparé en 0600 ; le coffre seul ne suffit pas
à lire les secrets. Les profils ne contiennent que des références « ref:<nom> ».
"""

from __future__ import annotations

from any2s3.i18n import tr

import base64
import json
import os
import secrets as _secrets
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_MAGIC = b"NFS2S3v1"   # en-tête du format chiffré : inchangé, les secrets existants restent lisibles


@dataclass
class S3Credentials:
    access_key: str
    secret_key: str
    session_token: str | None = None


class SecretStore:
    def __init__(self, state_dir: str | Path):
        self.dir = Path(state_dir)
        self.key_file = self.dir / "master.key"
        self.store_file = self.dir / "secrets.enc"
        self._lock = threading.Lock()

    # --- clé maître --------------------------------------------------------
    def _master_key(self, create: bool) -> bytes:
        if self.key_file.exists():
            mode = self.key_file.stat().st_mode & 0o777
            if mode & 0o077:
                raise PermissionError(
                    tr("{self_key_file} est lisible par d'autres utilisateurs (mode {oct}) ; corriger avec : chmod 600 {self_key_file}", self_key_file=self.key_file, oct=oct(mode))
                )
            raw = self.key_file.read_bytes()
            key = base64.b64decode(raw.strip())
            if len(key) != 32:
                raise ValueError(tr('{self_key_file} : clé maître invalide', self_key_file=self.key_file))
            return key
        if not create:
            raise FileNotFoundError(tr("aucune clé maître ({self_key_file}) : aucun secret n'a été enregistré", self_key_file=self.key_file))
        self.dir.mkdir(parents=True, exist_ok=True)
        key = AESGCM.generate_key(bit_length=256)
        fd = os.open(self.key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(base64.b64encode(key) + b"\n")
        return key

    # --- lecture / écriture ------------------------------------------------
    def _load(self, create: bool) -> dict:
        if not self.store_file.exists():
            if not create:
                self._master_key(create=False)
            return {}
        key = self._master_key(create=False)
        blob = self.store_file.read_bytes()
        if not blob.startswith(_MAGIC):
            raise ValueError(tr('{self_store_file} : format inconnu', self_store_file=self.store_file))
        nonce, ct = blob[len(_MAGIC):len(_MAGIC) + 12], blob[len(_MAGIC) + 12:]
        data = AESGCM(key).decrypt(nonce, ct, _MAGIC)
        return json.loads(data.decode("utf-8"))

    def _save(self, data: dict) -> None:
        key = self._master_key(create=True)
        nonce = _secrets.token_bytes(12)
        ct = AESGCM(key).encrypt(nonce, json.dumps(data).encode("utf-8"), _MAGIC)
        tmp = self.store_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(_MAGIC + nonce + ct)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.store_file)

    def set(self, name: str, value: dict) -> None:
        with self._lock:
            data = self._load(create=True)
            data[name] = value
            self._save(data)

    def get(self, name: str) -> dict:
        with self._lock:
            data = self._load(create=False)
        if name not in data:
            raise KeyError(tr('secret inconnu : {name!r} (voir : any2s3 secret list)', name=name))
        return data[name]

    def delete(self, name: str) -> None:
        with self._lock:
            data = self._load(create=False)
            if name not in data:
                raise KeyError(tr('secret inconnu : {name!r}', name=name))
            del data[name]
            self._save(data)

    def names(self) -> list[str]:
        try:
            with self._lock:
                return sorted(self._load(create=False))
        except FileNotFoundError:
            return []


def resolve_s3_credentials(ref: str | None, store: SecretStore) -> S3Credentials | None:
    """None = laisser boto3 chercher (variables, ~/.aws, rôle)."""
    if ref is None:
        return None
    if ref == "env":
        ak, sk = os.environ.get("AWS_ACCESS_KEY_ID"), os.environ.get("AWS_SECRET_ACCESS_KEY")
        if not ak or not sk:
            raise ValueError(
                tr('credentials: env, mais AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY ne sont pas définis. Le plus simple : enregistrer les clés dans Administration › Secrets (type « Clés S3 »), puis les choisir dans le profil, champ « Identifiants ». Sinon : les écrire dans /etc/any2s3/env puis systemctl restart any2s3'))
        return S3Credentials(ak, sk, os.environ.get("AWS_SESSION_TOKEN"))
    name = ref[4:] if ref.startswith("ref:") else ref
    value = store.get(name)
    try:
        return S3Credentials(value["access_key"], value["secret_key"], value.get("session_token"))
    except KeyError as exc:
        raise ValueError(tr("le secret {name!r} n'est pas une paire de clés S3", name=name)) from exc


def proxy_origin(url: str) -> str:
    """« http://proxy:8080 » : l'adresse d'un proxy sous une forme comparable (ValueError si invalide)."""
    text = url.strip() if "://" in url else "http://" + url.strip()
    try:
        u = urlsplit(text)
        host, port = u.hostname, u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        host = None
    if not host or u.scheme not in ("http", "https") or u.username is not None:
        raise ValueError(tr("adresse de proxy invalide (attendu : http://proxy.mondomaine.fr:8080, sans identifiant)"))
    return f"{u.scheme}://{host}:{port}"


def resolve_proxy_credentials(ref: str | None, store: SecretStore, proxy: str) -> tuple[str, str] | None:
    """Identifiant à présenter à `proxy`. Il ne part que vers l'adresse enregistrée avec lui : un profil
    ne peut pas l'envoyer à un autre serveur."""
    if ref is None:
        return None
    value = store.get(ref[4:] if ref.startswith("ref:") else ref)
    if "username" in value and not value.get("proxy"):
        raise ValueError(tr("le secret {ref!r} n'est lié à aucune adresse de proxy : l'enregistrer à nouveau avec l'adresse du proxy (Administration › Secrets, ou any2s3 secret set)", ref=ref))
    if "username" in value and value["proxy"] != proxy_origin(proxy):
        raise ValueError(tr("le secret {ref!r} est réservé au proxy {allowed}, pas à {asked}", ref=ref, allowed=value["proxy"], asked=proxy_origin(proxy)))
    try:
        return value["username"], value["password"]
    except KeyError as exc:
        raise ValueError(tr("le secret {ref!r} n'est pas un identifiant proxy", ref=ref)) from exc
