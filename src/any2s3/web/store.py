"""État du serveur web : configuration, utilisateurs, sessions, journal d'audit, profils."""

from __future__ import annotations

from any2s3.i18n import tr

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .. import getenv
from ..profiles.model import _NAME_RE, Profile

ROLES = ("viewer", "operator", "admin")
_USER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")


# ------------------------------------------------------------------ configuration
class ServerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = "127.0.0.1"
    port: int = 8080
    browse_roots: List[str] = Field(default_factory=lambda: ["/mnt", "/srv", "/data"])
    secure_cookies: bool = False      # True derrière HTTPS (nginx)
    session_hours: float = 12
    max_login_failures: int = 5
    lockout_minutes: float = 5
    audit_days: float = 0            # audit gardé ce nombre de jours (effacé au démarrage) ; 0 : toujours
    resume_on_start: bool = True     # relance les tâches interrompues par un arrêt du service

    @classmethod
    def load(cls, state_dir: Path) -> "ServerConfig":
        """ANY2S3_CONFIG, sinon <état>/server.yaml, sinon /etc/any2s3/server.yaml (installation RPM),
        sinon /etc/nfs2s3/server.yaml (installation faite sous l'ancien nom)."""
        env = getenv("CONFIG")
        candidates = [Path(env)] if env else [Path(state_dir) / "server.yaml", Path("/etc/any2s3/server.yaml"),
                                              Path("/etc/nfs2s3/server.yaml")]
        for f in candidates:
            if f.exists():
                return cls.model_validate(yaml.safe_load(f.read_text(encoding="utf-8")) or {})
        return cls()


# ------------------------------------------------------------------ mots de passe
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(bytes.fromhex(dk)))
        return hmac.compare_digest(got, bytes.fromhex(dk))
    except (ValueError, TypeError):
        return False


# ------------------------------------------------------------------ base du serveur
_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY,
    password TEXT NOT NULL,
    role     TEXT NOT NULL,
    created  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    username   TEXT NOT NULL REFERENCES users(username) ON DELETE CASCADE,
    expires    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    id       INTEGER PRIMARY KEY,
    at       REAL NOT NULL,
    username TEXT,
    action   TEXT NOT NULL,
    target   TEXT,
    detail   TEXT
);
CREATE TABLE IF NOT EXISTS login_failures (
    username TEXT PRIMARY KEY,
    count    INTEGER NOT NULL,
    last     REAL NOT NULL
);
"""


@dataclass
class User:
    username: str
    role: str

    def can(self, role: str) -> bool:
        return ROLES.index(self.role) >= ROLES.index(role)


class ServerDB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=30)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(_SCHEMA)
        cols = {r[1] for r in self._db.execute("PRAGMA table_info(users)")}
        if "lang" not in cols:   # 0.10 : langue choisie par l'utilisateur (vide = celle du navigateur)
            self._db.execute("ALTER TABLE users ADD COLUMN lang TEXT")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # utilisateurs
    def add_user(self, username: str, password: str, role: str) -> None:
        if not _USER_RE.fullmatch(username):
            raise ValueError(tr("nom d'utilisateur invalide (lettres, chiffres, . _ @ -)"))
        if role not in ROLES:
            raise ValueError(tr('rôle inconnu : {role} ({join})', role=role, join=', '.join(ROLES)))
        if len(password) < 10:
            raise ValueError(tr('mot de passe trop court (10 caractères minimum)'))
        with self._lock:
            try:
                self._db.execute("INSERT INTO users(username, password, role, created) VALUES(?,?,?,?)", (username, hash_password(password), role, time.time()))
            except sqlite3.IntegrityError as exc:
                raise ValueError(tr("l'utilisateur {username} existe déjà", username=username)) from exc

    def update_user(self, username: str, *, password: str | None = None, role: str | None = None) -> None:
        if role is not None and role not in ROLES:
            raise ValueError(tr('rôle inconnu : {role}', role=role))
        if password is not None and len(password) < 10:
            raise ValueError(tr('mot de passe trop court (10 caractères minimum)'))
        with self._lock:
            if not self._db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                raise KeyError(username)
            if role is not None:
                self._db.execute("UPDATE users SET role=? WHERE username=?", (role, username))
            if password is not None:
                self._db.execute("UPDATE users SET password=? WHERE username=?", (hash_password(password), username))
                self._db.execute("DELETE FROM sessions WHERE username=?", (username,))

    def delete_user(self, username: str) -> None:
        with self._lock:
            if not self._db.execute("DELETE FROM users WHERE username=?", (username,)).rowcount:
                raise KeyError(username)

    def users(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT username, role, created FROM users ORDER BY username").fetchall()
        return [{"username": u, "role": r, "created": c} for u, r, c in rows]

    def count_admins(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0]

    # connexion
    def authenticate(self, username: str, password: str, max_failures: int, lockout_s: float) -> User | None:
        """Renvoie l'utilisateur, None si refusé ; lève PermissionError si verrouillé."""
        now = time.time()
        with self._lock:
            fail = self._db.execute("SELECT count, last FROM login_failures WHERE username=?", (username,)).fetchone()
            if fail and fail[0] >= max_failures and now - fail[1] < lockout_s:
                raise PermissionError(tr("trop d'échecs de connexion : compte verrouillé quelques minutes"))
            # l'essai compte avant la vérification (lente) du mot de passe : des essais simultanés ne passent
            # pas au travers du verrouillage ; une connexion réussie l'efface
            self._db.execute("DELETE FROM login_failures WHERE last < ?", (now - lockout_s,))
            self._db.execute("INSERT INTO login_failures VALUES(?,1,?) ON CONFLICT(username) DO UPDATE SET count=count+1, last=?",
                             (username, now, now))
            row = self._db.execute("SELECT password, role FROM users WHERE username=?", (username,)).fetchone()
        ok = row is not None and verify_password(password, row[0])
        if row is None:
            verify_password(password, hash_password("leurre-temps-constant"))  # même durée qu'un vrai essai
        if not ok:
            return None
        with self._lock:
            self._db.execute("DELETE FROM login_failures WHERE username=?", (username,))
        return User(username, row[1])

    def create_session(self, username: str, hours: float) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
            self._db.execute("INSERT INTO sessions VALUES(?,?,?)",
                             (hashlib.sha256(token.encode()).hexdigest(), username, time.time() + hours * 3600))
        return token

    def session_user(self, token: str) -> User | None:
        h = hashlib.sha256(token.encode()).hexdigest()
        with self._lock:
            row = self._db.execute(
                "SELECT u.username, u.role FROM sessions s JOIN users u ON u.username=s.username "
                "WHERE s.token_hash=? AND s.expires>?", (h, time.time())).fetchone()
        return User(*row) if row else None

    def session_lang(self, token: str) -> str | None:
        """Langue enregistrée de l'utilisateur de cette session (None : pas choisie ou pas connecté)."""
        h = hashlib.sha256(token.encode()).hexdigest()
        with self._lock:
            row = self._db.execute(
                "SELECT u.lang FROM sessions s JOIN users u ON u.username=s.username "
                "WHERE s.token_hash=? AND s.expires>?", (h, time.time())).fetchone()
        return row[0] if row else None

    def user_lang(self, username: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT lang FROM users WHERE username=?", (username,)).fetchone()
        return row[0] if row else None

    def set_user_lang(self, username: str, lang: str | None) -> None:
        with self._lock:
            self._db.execute("UPDATE users SET lang=? WHERE username=?", (lang, username))

    def delete_session(self, token: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))

    # audit
    def audit(self, username: str | None, action: str, target: str | None = None, detail: dict | None = None) -> None:
        with self._lock:
            self._db.execute("INSERT INTO audit(at, username, action, target, detail) VALUES(?,?,?,?,?)",
                             (time.time(), username, action, target, json.dumps(detail, ensure_ascii=False) if detail else None))

    def purge_audit(self, days: float) -> int:
        """Efface les entrées plus anciennes que `days` jours ; 0 : tout garder."""
        if days <= 0:
            return 0
        with self._lock:
            return self._db.execute("DELETE FROM audit WHERE at < ?", (time.time() - days * 86400,)).rowcount

    def audit_log(self, limit: int = 200) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT at, username, action, target, detail FROM audit ORDER BY id DESC LIMIT ?",
                                    (limit,)).fetchall()
        return [{"at": a, "username": u, "action": ac, "target": t, "detail": json.loads(d) if d else None}
                for a, u, ac, t, d in rows]


# ------------------------------------------------------------------ profils
class ProfileStore:
    """Un fichier YAML par profil : les mêmes fichiers servent à la CLI."""

    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def path(self, name: str) -> Path:
        if not _NAME_RE.fullmatch(name):
            raise ValueError(tr('nom de profil invalide : {name!r}', name=name))
        return self.dir / f"{name}.yaml"

    def names(self) -> list[str]:
        return sorted(p.stem for p in self.dir.glob("*.yaml") if _NAME_RE.fullmatch(p.stem))

    def get(self, name: str) -> Profile:
        p = self.path(name)
        if not p.exists():
            raise KeyError(name)
        return Profile.load(p)

    def save(self, profile: Profile) -> None:
        p = self.path(profile.name)
        tmp = p.with_suffix(".tmp")
        with self._lock:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(profile.to_yaml())
                fh.flush()
                os.fsync(fh.fileno())     # une coupure de courant ne laisse pas un profil vide
            os.replace(tmp, p)

    def delete(self, name: str) -> None:
        p = self.path(name)
        if not p.exists():
            raise KeyError(name)
        p.unlink()
