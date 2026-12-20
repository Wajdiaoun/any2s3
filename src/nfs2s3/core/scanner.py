"""Parcours parallèle de la source et inscription dans le journal.

Les chemins sont manipulés en octets (os.scandir sur bytes) : aucun nom de
fichier, même mal encodé, ne fait planter le scan.
"""

from __future__ import annotations

import logging
import os
import queue
import stat as st
import threading
import time
from dataclasses import dataclass, field

from . import journal as J
from .keys import Excluder, KeyError_, display_path, relpath_to_key

log = logging.getLogger(__name__)

BATCH = 5000


@dataclass
class ScanStats:
    files: int = 0
    bytes: int = 0
    excluded: int = 0
    deferred: int = 0
    dirs: int = 0
    errors: list[str] = field(default_factory=list)
    seconds: float = 0.0
    current: str = ""        # dernier répertoire parcouru (affichage en direct)


def scan(root: str, jrnl: J.Journal, *, prefix: str, exclude: list[str], follow_symlinks: bool,
         min_age: float, threads: int = 8, stop: threading.Event | None = None,
         progress=None, thread_prefix: str = "") -> tuple[ScanStats, list[int]]:
    """Scanne `root`, met le journal à jour, renvoie (stats, uploads devenus obsolètes)."""
    t0 = time.time()
    root_b = os.fsencode(os.path.abspath(root))
    if not os.path.isdir(root_b):
        raise FileNotFoundError(f"source introuvable ou pas un répertoire : {root}")
    excl = Excluder(exclude)
    scan_id = jrnl.new_scan_id()
    stats = ScanStats()
    now = time.time()
    dirs: queue.Queue = queue.Queue()
    results: queue.Queue = queue.Queue(maxsize=64)
    pending = [1]
    pending_lock = threading.Lock()
    seen_dirs: set[tuple[int, int]] = set()
    seen_lock = threading.Lock()
    stop = stop or threading.Event()

    try:
        rst = os.stat(root_b)
        seen_dirs.add((rst.st_dev, rst.st_ino))
    except OSError:
        pass
    dirs.put(b"")

    def entry_for_file(rel: bytes, s: os.stat_result) -> tuple:
        try:
            key = relpath_to_key(rel, prefix)
        except KeyError_ as exc:
            return (rel, s.st_size, s.st_mtime_ns, s.st_mode, s.st_uid, s.st_gid, None, J.EXCLUDED, str(exc))
        if min_age and (now - s.st_mtime) < min_age:
            return (rel, s.st_size, s.st_mtime_ns, s.st_mode, s.st_uid, s.st_gid, key, J.DEFERRED,
                    "modifié récemment (min_age)")
        return (rel, s.st_size, s.st_mtime_ns, s.st_mode, s.st_uid, s.st_gid, key, J.PENDING, None)

    def excluded_entry(rel: bytes, reason: str) -> tuple:
        return (rel, 0, 0, None, None, None, None, J.EXCLUDED, reason)

    def worker():
        while True:
            rel_dir = dirs.get()
            if rel_dir is None:
                return
            batch: list = []
            subdirs = 0
            try:
                if stop.is_set():
                    continue
                path = os.path.join(root_b, rel_dir) if rel_dir else root_b
                try:
                    it = os.scandir(path)
                except OSError as exc:
                    batch.append(excluded_entry(rel_dir or b".", f"répertoire illisible : {exc.strerror}"))
                    results.put(("err", f"{display_path(path)} : {exc.strerror}"))
                    continue
                with it:
                    for de in it:
                        rel = os.path.join(rel_dir, de.name) if rel_dir else de.name
                        rel_txt = display_path(rel).replace(os.sep, "/")
                        name_txt = display_path(de.name)
                        if excl.excluded(rel_txt, name_txt):
                            continue
                        try:
                            is_link = de.is_symlink()
                            if is_link and not follow_symlinks:
                                batch.append(excluded_entry(rel, "lien symbolique ignoré (follow_symlinks: false)"))
                                continue
                            s = de.stat(follow_symlinks=follow_symlinks)
                        except OSError as exc:
                            batch.append(excluded_entry(rel, f"stat impossible : {exc.strerror}"))
                            continue
                        if st.S_ISDIR(s.st_mode):
                            if is_link:
                                with seen_lock:
                                    ident = (s.st_dev, s.st_ino)
                                    if ident in seen_dirs:
                                        batch.append(excluded_entry(rel, "boucle de liens symboliques ignorée"))
                                        continue
                                    seen_dirs.add(ident)
                            with pending_lock:
                                pending[0] += 1
                            subdirs += 1
                            dirs.put(rel)
                        elif st.S_ISREG(s.st_mode):
                            batch.append(entry_for_file(rel, s))
                        else:
                            batch.append(excluded_entry(rel, "fichier spécial (socket, FIFO, périphérique)"))
                        if len(batch) >= BATCH:
                            results.put(("batch", batch))
                            batch = []
            finally:
                if batch:
                    results.put(("batch", batch))
                results.put(("dir", rel_dir))
                with pending_lock:
                    pending[0] -= 1
                    if pending[0] == 0:
                        for _ in range(threads):
                            dirs.put(None)
                        results.put(("end", None))

    workers = [threading.Thread(target=worker, name=f"{thread_prefix}scan-{i}", daemon=True) for i in range(threads)]
    for w in workers:
        w.start()

    stale: list[int] = []
    while True:
        kind, payload = results.get()
        if kind == "end":
            break
        if kind == "err":
            stats.errors.append(payload)
        elif kind == "dir":
            stats.dirs += 1
            stats.current = display_path(payload) or "."
            stats.seconds = time.time() - t0
            if progress:
                progress(stats)
        elif kind == "batch":
            stale += jrnl.upsert_scanned(scan_id, payload)
            for e in payload:
                if e[7] == J.EXCLUDED:
                    stats.excluded += 1
                elif e[7] == J.DEFERRED:
                    stats.deferred += 1
                else:
                    stats.files += 1
                    stats.bytes += e[1]
            stats.seconds = time.time() - t0
            if progress:
                progress(stats)
    for w in workers:
        w.join()
    if stop.is_set():
        raise InterruptedError("scan interrompu")
    jrnl.mark_unseen(scan_id)
    stats.seconds = time.time() - t0
    return stats, stale
