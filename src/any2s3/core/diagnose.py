"""Diagnostic d'un fichier qui n'a pas pu être copié : explication de l'erreur, et test de lecture
immédiat avec le compte du service (droits sur chaque répertoire parent, ouverture, lecture).

Le test ne copie rien et n'écrit rien : il lit le début et la fin du fichier (ou de l'objet S3).
"""

from __future__ import annotations

import grp
import os
import pwd
import shlex
import stat as st
import time

from .keys import display_path

READ_PROBE = 1024 * 1024        # octets lus au début et à la fin
CHECK_TIMEOUT = 15.0            # un montage NFS bloqué ne bloque pas le test


def _user(uid: int | None) -> str:
    if uid is None:
        return "?"
    try:
        return f"{pwd.getpwuid(uid).pw_name} ({uid})"
    except KeyError:
        return f"uid {uid} (inconnu de ce serveur)"


def _group(gid: int | None) -> str:
    if gid is None:
        return "?"
    try:
        return f"{grp.getgrgid(gid).gr_name} ({gid})"
    except KeyError:
        return f"gid {gid} (inconnu de ce serveur)"


def service_identity() -> dict:
    uid = os.geteuid()
    try:
        name = pwd.getpwuid(uid).pw_name
    except KeyError:
        name = str(uid)
    groups = []
    for g in sorted(set(os.getgroups()) | {os.getegid()}):
        try:
            groups.append(grp.getgrgid(g).gr_name)
        except KeyError:
            groups.append(str(g))
    return {"user": name, "uid": uid, "groups": groups}


def mode_text(mode: int | None) -> str:
    return st.filemode(mode) + f" ({oct(mode & 0o7777)[2:]})" if mode is not None else "?"


# ====================================================================== explications
def explain(code: str | None, message: str = "", *, source_kind: str = "files", path: str = "",
            uid: int | None = None, gid: int | None = None, mode: int | None = None) -> dict | None:
    """{titre, conseil} pour un code d'erreur (EACCES, EIO, AccessDenied, MODIFIE…) ou un motif
    d'exclusion. None si rien de particulier à dire."""
    me = service_identity()
    q = shlex.quote(path) if path else "<chemin>"
    text = (message or "").lower()
    if source_kind == "files" and code in ("EACCES", "EPERM"):
        return {"title": "Lecture refusée au compte du service",
                "advice": (f"Le service lit la source sous le compte « {me['user']} » (uid {me['uid']}, groupes : "
                           f"{', '.join(me['groups'])}). Le fichier appartient à {_user(uid)}, groupe {_group(gid)}, "
                           f"droits {mode_text(mode)}. Pour l'autoriser sans changer le propriétaire : "
                           f"setfacl -m u:{me['user']}:r {q} — et le droit de traverser chaque répertoire parent "
                           f"(setfacl -m u:{me['user']}:x <répertoire>), ou ajouter {me['user']} au groupe du fichier "
                           "si ce groupe a la lecture. Sur un partage NFS, ces droits se règlent sur le serveur "
                           "(export, root_squash, ACL NFSv4). « Tester la lecture » indique le répertoire qui bloque.")}
    if code == "EIO":
        return {"title": "Erreur d'entrée/sortie en lisant le fichier",
                "advice": (f"Le système a renvoyé une erreur de lecture : secteur défectueux, fichier abîmé sur le "
                           f"serveur NFS, ou incident réseau ponctuel. Vérifier sur ce serveur : "
                           f"dd if={q} of=/dev/null bs=1M, et « dmesg » ; côté serveur NFS, ses journaux et l'état "
                           "des disques. Si « Tester la lecture » réussit maintenant, c'était ponctuel : relancer "
                           "ce fichier.")}
    if code == "ESTALE":
        return {"title": "Référence NFS périmée (stale file handle)",
                "advice": ("Le fichier a été remplacé ou le partage remonté pendant la copie. Le relancer suffit en "
                           "général ; si cela se répète, remonter le partage (umount/mount) et vérifier l'export.")}
    if code == "ENOENT" or "introuvable" in text:
        return {"title": "Fichier disparu depuis le scan",
                "advice": ("Il a été supprimé, déplacé ou renommé après le parcours de la source. Un lancement avec "
                           "un scan complet met la liste à jour (bouton « Reprendre avec un scan complet »).")}
    if code in ("ETIMEDOUT", "EHOSTDOWN", "EHOSTUNREACH", "ENETUNREACH", "ENOTCONN", "ECONNRESET"):
        return {"title": "Le serveur de la source ne répondait pas",
                "advice": ("Coupure réseau ou serveur NFS indisponible au moment de la lecture. Si cela touche "
                           "beaucoup de fichiers, régler « Si la source ne répond plus » sur « Attendre son "
                           "retour » ; sinon relancer ce fichier.")}
    if code == "MODIFIE" or "modifié" in text or "remplacé" in text:
        return {"title": "Fichier modifié pendant sa copie",
                "advice": ("Sa taille ou sa date a changé pendant l'envoi : il n'est jamais validé à moitié, il sera "
                           "recopié au prochain passage. Un fichier modifié en permanence (journal, base de données "
                           "ouverte) doit être exclu, ou copié à l'arrêt de l'application ; « Ignorer les fichiers "
                           "modifiés depuis moins de » (min_age) évite les fichiers en cours d'écriture.")}
    if code == "TROP_GROS":
        return {"title": "Fichier plus gros que ce que le stockage accepte pour un objet",
                "advice": "Augmenter copy.max_object_size si le stockage S3 l'accepte (5 Tio sur AWS)."}
    if code in ("AccessDenied", "403"):
        where = "le bucket source" if source_kind == "s3" and "source" in text else "le stockage S3"
        return {"title": f"Accès refusé par {where}",
                "advice": ("Les clés sont reconnues mais n'ont pas ce droit (politique du bucket ou du compte). "
                           "Destination : s3:PutObject, s3:GetObject, multipart ; source S3 : s3:ListBucket et "
                           "s3:GetObject. Le bouton « Tester » du profil vérifie chaque droit.")}
    if code == "InvalidObjectState" or "archivé" in text:
        return {"title": "Objet archivé (GLACIER / DEEP_ARCHIVE)",
                "advice": "Le restaurer sur le stockage source (RestoreObject) avant de le copier."}
    if code in ("SlowDown", "ServiceUnavailable", "InternalError", "RequestTimeout") or "réseau" in text:
        return {"title": "Le stockage S3 a refusé ou n'a pas répondu à temps",
                "advice": ("Erreur passagère du service : le fichier est retenté en fin de copie. Si elle se répète, "
                           "réduire « Fichiers en parallèle » ou fixer une limite de débit.")}
    if "non utf-8" in text:
        return {"title": "Nom de fichier qui n'est pas en UTF-8",
                "advice": (f"S3 n'accepte que des noms UTF-8. Renommer le fichier, ou convertir l'arborescence : "
                           f"convmv -f latin1 -t utf8 -r --notest {q}")}
    if "lien symbolique" in text:
        return {"title": "Lien symbolique ignoré",
                "advice": "Les liens ne sont pas suivis par défaut ; régler « Liens symboliques » sur « Suivre »."}
    if "fichier spécial" in text:
        return {"title": "Fichier spécial (socket, FIFO, périphérique)",
                "advice": "Ces fichiers n'ont pas de contenu à copier : ils sont ignorés et signalés."}
    if "min_age" in text or "récemment" in text:
        return {"title": "Fichier trop récent",
                "advice": "Il est copié au prochain lancement, une fois plus ancien que le délai min_age du profil."}
    return None


# ====================================================================== test de lecture
def _step(steps: list, label: str, ok: bool, detail: str = "", code: str | None = None) -> None:
    steps.append({"label": label, "ok": ok, "detail": detail, "code": code})


def check_file(root: bytes, relpath: bytes, *, size: int | None = None, mtime_ns: int | None = None) -> dict:
    """Relit un fichier de la source avec le compte du service. Ne modifie rien."""
    import errno as E

    steps: list = []
    path = os.path.join(root, relpath)
    shown = display_path(path)
    # 1. chaque répertoire parent doit être traversable
    parts = relpath.split(os.sep.encode())[:-1]
    cur = root
    for part in [b""] + parts:
        cur = os.path.join(cur, part) if part else cur
        if not os.access(cur, os.X_OK):
            try:
                s = os.stat(cur)
                who = f"propriétaire {_user(s.st_uid)}, groupe {_group(s.st_gid)}, droits {mode_text(s.st_mode)}"
            except OSError as exc:
                who = exc.strerror or str(exc)
            _step(steps, "Répertoires parents", False, f"{display_path(cur)} n'est pas traversable par le service ({who})",
                  "EACCES")
            return {"ok": False, "path": shown, "steps": steps, "code": "EACCES"}
    _step(steps, "Répertoires parents", True, f"{len(parts) + 1} répertoire(s) traversable(s)")
    # 2. informations
    try:
        s = os.stat(path)
    except OSError as exc:
        code = E.errorcode.get(exc.errno, str(exc.errno))
        _step(steps, "Informations du fichier", False, exc.strerror or str(exc), code)
        return {"ok": False, "path": shown, "steps": steps, "code": code}
    info = (f"{s.st_size} octets · modifié le {time.strftime('%d/%m/%Y %H:%M:%S', time.localtime(s.st_mtime))} · "
            f"propriétaire {_user(s.st_uid)}, groupe {_group(s.st_gid)}, droits {mode_text(s.st_mode)}")
    changed = size is not None and (s.st_size != size or (mtime_ns is not None and s.st_mtime_ns != mtime_ns))
    _step(steps, "Informations du fichier", True, info + (" · différent du dernier scan" if changed else ""))
    meta = {"uid": s.st_uid, "gid": s.st_gid, "mode": s.st_mode}
    # 3. ouverture et lecture du début et de la fin
    t0 = time.monotonic()
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as exc:
        code = E.errorcode.get(exc.errno, str(exc.errno))
        _step(steps, "Ouverture en lecture", False, exc.strerror or str(exc), code)
        return {"ok": False, "path": shown, "steps": steps, "code": code, **meta}
    _step(steps, "Ouverture en lecture", True)
    try:
        n = len(os.pread(fd, READ_PROBE, 0))
        if s.st_size > READ_PROBE:
            n += len(os.pread(fd, READ_PROBE, max(READ_PROBE, s.st_size - READ_PROBE)))
    except OSError as exc:
        code = E.errorcode.get(exc.errno, str(exc.errno))
        _step(steps, "Lecture du contenu", False, exc.strerror or str(exc), code)
        return {"ok": False, "path": shown, "steps": steps, "code": code, **meta}
    finally:
        os.close(fd)
    _step(steps, "Lecture du contenu", True, f"{n} octets lus (début et fin) en {(time.monotonic() - t0) * 1000:.0f} ms")
    return {"ok": True, "path": shown, "steps": steps, "code": None, "changed": changed, **meta}


def check_object(source, row) -> dict:
    """Relit un objet d'une source S3 (informations, puis le début et la fin du contenu)."""
    from .sources import S3Handle
    from .transfer import SourceChanged, error_code

    steps: list = []
    shown = f"s3://{source.bucket}/{source.prefix}{row.relpath.decode('utf-8', 'replace')}"
    try:
        h = S3Handle(source, row)
        _step(steps, "Informations de l'objet", True, f"{row.size} octets · ETag {h.version}"
              + (f" · {h.content_type}" if h.content_type else ""))
    except SourceChanged as exc:
        _step(steps, "Informations de l'objet", True, str(exc))
        return {"ok": True, "path": shown, "steps": steps, "code": None, "changed": True}
    except Exception as exc:  # noqa: BLE001
        code = error_code(exc)
        _step(steps, "Informations de l'objet", False, str(exc), code)
        return {"ok": False, "path": shown, "steps": steps, "code": code}
    t0 = time.monotonic()
    try:
        n = len(h.pread(min(READ_PROBE, row.size), 0)) if row.size else 0
        if row.size > READ_PROBE:
            n += len(h.pread(READ_PROBE, max(READ_PROBE, row.size - READ_PROBE)))
    except Exception as exc:  # noqa: BLE001
        code = error_code(exc)
        _step(steps, "Lecture du contenu", False, str(exc), code)
        return {"ok": False, "path": shown, "steps": steps, "code": code}
    _step(steps, "Lecture du contenu", True, f"{n} octets lus (début et fin) en {(time.monotonic() - t0) * 1000:.0f} ms")
    return {"ok": True, "path": shown, "steps": steps, "code": None}
