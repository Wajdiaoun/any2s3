"""Journaux d'activité des lancements : fichiers qui tournent et se compressent, relus dans l'ordre.

Sur une très grosse copie (des millions de fichiers au niveau « files »), un lancement produit des
centaines de Mo de journal : il est découpé en fichiers de logs.max_size, les anciens sont compressés
(gzip, environ 10 fois plus petits) et seuls les logs.max_files derniers sont gardés. Le suivi de la
tâche (journal SQLite) garde de toute façon l'état et l'historique des incidents de chaque fichier.
"""

from __future__ import annotations

import gzip
import os
import re
import shutil
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, Iterator

GZ = ".gz"


def _gzip_rotator(source: str, dest: str) -> None:
    with open(source, "rb") as fin, gzip.open(dest, "wb", compresslevel=6) as fout:
        shutil.copyfileobj(fin, fout, 1024 * 1024)
    os.remove(source)


class _RunHandler(RotatingFileHandler):
    """Note dans <id>.purge combien de fichiers ont été effacés, pour pouvoir le dire à l'écran."""

    def doRollover(self) -> None:
        last = Path(self.rotation_filename(f"{self.baseFilename}.{self.backupCount}")) if self.backupCount else None
        if last is None or last.exists():
            try:
                mark = purge_file(Path(self.baseFilename))
                mark.write_text(str(erased_files(mark) + 1))
            except OSError:
                pass
        super().doRollover()


def purge_file(log_path: Path) -> Path:
    return log_path.with_name(log_path.name[:-len(".log")] + ".purge")


def erased_files(mark: Path) -> int:
    try:
        return int(mark.read_text())
    except (OSError, ValueError):
        return 0


STAMP = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:,\d+)?")


def first_stamp(path: Path) -> str:
    """Date de la première ligne datée d'un fichier de journal (« » si aucune)."""
    try:
        for n, line in enumerate(forward_lines(path)):
            if m := STAMP.match(line):
                return m.group(0)
            if n >= 500:
                break
    except (OSError, EOFError):
        pass
    return ""


def run_handler(path: Path, *, max_bytes: int, max_files: int, compress: bool = True) -> RotatingFileHandler:
    """Journal d'un lancement : <id>.log, puis <id>.log.1.gz, <id>.log.2.gz… (max_files fichiers en tout)."""
    h = _RunHandler(path, maxBytes=max_bytes, backupCount=max(0, max_files - 1), encoding="utf-8")
    if compress:
        h.namer = lambda name: name + GZ
        h.rotator = _gzip_rotator
    return h


def run_files(logs: Path, run_id: str) -> list[Path]:
    """Fichiers d'un lancement, du plus ancien au plus récent (rotations comprises, compressées ou non)."""
    def rank(p: Path) -> int:
        m = re.search(r"\.log\.(\d+)(?:\.gz)?$", p.name)
        return int(m.group(1)) if m else 0

    files = sorted((p for p in logs.glob(f"{run_id}.log.*") if rank(p)), key=lambda p: -rank(p))
    base = logs / f"{run_id}.log"
    if base.exists():
        files.append(base)
    return files


def reverse_lines(path: Path, chunk: int = 65536) -> Iterator[str]:
    """Lignes d'un fichier non compressé, de la dernière à la première, sans tout lire en mémoire."""
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        pos, rest = fh.tell(), b""
        while pos > 0:
            step = min(chunk, pos)
            pos -= step
            fh.seek(pos)
            data = fh.read(step) + rest
            lines = data.split(b"\n")
            rest = lines[0]
            for line in reversed(lines[1:]):
                if line:
                    yield line.decode("utf-8", "replace")
        if rest:
            yield rest.decode("utf-8", "replace")


def forward_lines(path: Path) -> Iterator[str]:
    opener = gzip.open if path.name.endswith(GZ) else open
    with opener(path, "rb") as fh:  # type: ignore[operator]
        for line in fh:
            line = line.rstrip(b"\n")
            if line:
                yield line.decode("utf-8", "replace")


def matching_lines_reversed(path: Path, keep: Callable[[str], bool], limit: int) -> tuple[list[str], bool]:
    """Les `limit` dernières lignes retenues par `keep`, de la plus récente à la plus ancienne, et
    s'il y en avait davantage. Un fichier compressé se lit du début (gzip ne se relit pas à l'envers),
    en ne gardant en mémoire que `limit` lignes."""
    if limit <= 0:
        return [], True
    if not path.name.endswith(GZ):
        out: list[str] = []
        for line in reverse_lines(path):
            if keep(line):
                if len(out) >= limit:
                    return out, True
                out.append(line)
        return out, False
    last: deque[str] = deque(maxlen=limit)
    seen = 0
    for line in forward_lines(path):
        if keep(line):
            last.append(line)
            seen += 1
    return list(reversed(last)), seen > limit
