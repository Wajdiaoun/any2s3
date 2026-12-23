"""Correspondance chemin de fichier -> clé S3, et règles de validité."""

from __future__ import annotations

from any2s3.i18n import tr

import fnmatch
import os

MAX_KEY_BYTES = 1024


def csv_text(v: str) -> str:
    """Texte d'une cellule CSV : Excel exécuterait un nom de fichier qui commence comme une formule."""
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def display_path(relpath: bytes) -> str:
    """Chemin affichable et journalisable même s'il n'est pas en UTF-8 valide."""
    return relpath.decode("utf-8", errors="backslashreplace")


class KeyError_(ValueError):
    """Chemin impossible à convertir en clé S3 valide."""


def relpath_to_key(relpath: bytes, prefix: str) -> str:
    """b'projets/a b.txt' + 'archive/' -> 'archive/projets/a b.txt'.

    Le chemin doit être de l'UTF-8 valide : S3 ne stocke que des clés UTF-8. Un nom
    en Latin-1 ou CP1252 est refusé avec un message clair (les règles de
    transcodage arrivent avec l'audit en v2).
    """
    try:
        text = relpath.decode("utf-8")
    except UnicodeDecodeError as exc:
        shown = display_path(relpath)
        raise KeyError_(tr('nom de fichier non UTF-8 : {shown}', shown=shown)) from exc
    if os.sep != "/":
        text = text.replace(os.sep, "/")
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise KeyError_(tr('nom de fichier contenant des caractères de contrôle'))
    key = prefix + text
    if len(key.encode("utf-8")) > MAX_KEY_BYTES:
        raise KeyError_(tr('clé S3 de plus de {MAX_KEY_BYTES} octets ({len})', MAX_KEY_BYTES=MAX_KEY_BYTES, len=len(key.encode('utf-8'))))
    return key


class Excluder:
    """Motifs d'exclusion façon glob, testés sur le chemin relatif et sur le nom.

    « *.tmp » exclut tous les .tmp ; « .snapshot » ou « .snapshot/** » exclut le
    répertoire et tout son contenu ; « logs/*.gz » vise un chemin précis.
    """

    def __init__(self, patterns: list[str]):
        self.patterns = []
        for p in patterns:
            p = p.strip()
            if not p:
                continue
            if p.endswith("/**"):
                p = p[:-3]
            self.patterns.append(p.rstrip("/"))

    def excluded(self, relpath: str, name: str) -> bool:
        for p in self.patterns:
            if "/" in p:
                if fnmatch.fnmatchcase(relpath, p):
                    return True
            elif fnmatch.fnmatchcase(name, p):
                return True
        return False
