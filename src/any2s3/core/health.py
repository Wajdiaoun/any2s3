"""Santé de la source et du S3 : détecter une coupure, puis son retour.

Une erreur de lecture isolée (fichier abîmé, supprimé) ne doit pas arrêter une migration ;
une source qui ne répond plus (serveur NFS arrêté, partage démonté, réseau coupé) ne doit
pas transformer des milliers de fichiers en échecs. On distingue les deux en vérifiant la
racine de la source, toujours dans un fil à part et avec un délai : un montage NFS « hard »
bloqué ne bloque jamais la tâche.
"""

from __future__ import annotations

from any2s3.i18n import carry, tr

import errno
import os
import threading
import time

# erreurs qui peuvent venir d'une source indisponible (à confirmer par une vérification)
SUSPECT_ERRNOS = {
    errno.EIO, errno.ETIMEDOUT, errno.ESTALE, errno.ENOTCONN, errno.EHOSTDOWN, errno.EHOSTUNREACH,
    errno.ENETUNREACH, errno.ENETDOWN, errno.ENODEV, errno.ENXIO, errno.ECONNREFUSED, errno.ECONNRESET,
    errno.ECONNABORTED, errno.ENOENT, errno.ENOTDIR, errno.EREMOTEIO, errno.ENOLINK, errno.EACCES,
    errno.EPERM, errno.EBADF,
}

NETWORK_FS = ("nfs", "nfs4", "cifs", "smb3", "smbfs", "fuse.sshfs", "glusterfs", "ceph", "fuse.glusterfs",
              "lustre", "gpfs", "beegfs", "9p", "fuse.s3fs", "fuse.rclone")


def is_network_fs(fstype: str) -> bool:
    return fstype in NETWORK_FS or fstype.startswith(("nfs", "fuse.", "cifs", "smb"))


def mount_of(path: str | bytes) -> tuple[str, str, str] | None:
    """(point de montage, type, source) du système de fichiers qui contient path."""
    try:
        real = os.path.realpath(os.fsdecode(path))
        best = None
        with open("/proc/self/mounts", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                src, mnt, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
                if real == mnt or real.startswith(mnt.rstrip("/") + "/"):
                    if best is None or len(mnt) > len(best[0]):
                        best = (mnt, fstype, src)
        return best
    except OSError:
        return None


def is_suspect(exc: BaseException) -> bool:
    return isinstance(exc, OSError) and exc.errno in SUSPECT_ERRNOS


class SourceHealth:
    """Vérifie que la racine de la source répond, et qu'elle est toujours sur le même partage.

    `expected` : (type de système de fichiers, source du montage) attendus, enregistrés au journal
    au premier scan réussi. Un partage NFS non remonté après un redémarrage laisse un répertoire
    vide sur le disque local : sans cette référence, il serait pris pour une source vidée.
    """

    def __init__(self, root: str | bytes, timeout: float = 15.0, expected: tuple[str, str] | None = None):
        self.root = os.fsdecode(root)
        self.timeout = timeout
        self.expected = expected
        self._lock = threading.Lock()
        self._pending: threading.Thread | None = None
        self._pending_since = 0.0
        self._cache: tuple[float, bool, str] | None = None

    def current_fs(self) -> tuple[str, str] | None:
        m = mount_of(self.root)
        return (m[1], m[2]) if m else None

    def _probe(self) -> None:
        os.stat(self.root)
        with os.scandir(self.root) as it:
            next(it, None)
        if self.expected and is_network_fs(self.expected[0]):
            cur = self.current_fs()
            if cur is None or not is_network_fs(cur[0]):
                raise OSError(errno.ENODEV, tr("le partage {v} n'est plus monté ({self_root} est maintenant sur le disque local)", v=self.expected[1], self_root=self.root))

    def check(self, max_age: float = 3.0) -> tuple[bool, str]:
        """(disponible, raison). Jamais plus long que `timeout`, même si le montage est bloqué."""
        with self._lock:
            now = time.monotonic()
            if self._cache and now - self._cache[0] < max_age:
                return self._cache[1], self._cache[2]
            if self._pending is not None and self._pending.is_alive():
                waited = int(now - self._pending_since)
                res = (False, tr('{self_root} ne répond plus depuis {waited} s (montage NFS bloqué ou serveur injoignable : la lecture reprendra seule à son retour)', self_root=self.root, waited=waited))
                self._cache = (now, *res)
                return res
            box: dict = {}

            def probe():
                try:
                    self._probe()
                    box["ok"] = True
                except BaseException as exc:  # noqa: BLE001
                    box["error"] = exc

            t = threading.Thread(target=carry(probe), daemon=True, name="source-health")
            t.start()
            t.join(self.timeout)
            if t.is_alive():
                self._pending, self._pending_since = t, now
                res = (False, tr('{self_root} ne répond pas en {self_timeout:.0f} s (serveur NFS injoignable ?)', self_root=self.root, self_timeout=self.timeout))
            elif "error" in box:
                exc = box["error"]
                if isinstance(exc, OSError):
                    text = exc.strerror or str(exc)
                    if exc.errno == errno.ENOENT:
                        text = tr('introuvable (partage démonté, ou répertoire renommé ?)')
                    res = (False, f"{self.root} : {text}")
                else:
                    res = (False, f"{self.root} : {exc}")
            else:
                self._pending = None
                res = (True, "")
            self._cache = (time.monotonic(), *res)
            return res


def s3_check(client, bucket: str, prefix: str) -> tuple[bool, str]:
    """Le S3 répond-il ? (liste d'un objet ; une réponse d'erreur S3 compte comme « joignable »)."""
    from botocore.exceptions import ClientError

    from .transfer import describe, is_retriable

    try:
        client.list_objects_v2(Bucket=bucket, MaxKeys=1, Prefix=prefix)
        return True, ""
    except ClientError as exc:
        if is_retriable(exc):
            return False, describe(exc)
        return True, ""   # 403, 404… : le service répond ; ce n'est pas une coupure
    except Exception as exc:  # noqa: BLE001
        return False, describe(exc)
