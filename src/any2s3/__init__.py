"""any2s3 (anciennement nfs2s3) : migration robuste de données fichier vers S3."""

from __future__ import annotations

import os

__version__ = "0.12.0"

#: ancien nom, encore accepté pour les variables d'environnement et les chemins
LEGACY_NAME = "nfs2s3"


def getenv(name: str, default: str | None = None) -> str | None:
    """Variable ANY2S3_<name>, sinon l'ancienne NFS2S3_<name> (installations nfs2s3)."""
    return os.environ.get(f"ANY2S3_{name}") or os.environ.get(f"NFS2S3_{name}") or default
