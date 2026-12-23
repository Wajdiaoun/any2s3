"""Parcours parallèle de la source et inscription dans le journal.

Les chemins sont manipulés en octets (os.scandir sur bytes) : aucun nom de
fichier, même mal encodé, ne fait planter le scan.
"""

from __future__ import annotations

from any2s3.i18n import tr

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


CONFIG_DIRS = ("/etc/any2s3", "/etc/nfs2s3")


class ForbiddenSource(ValueError):
    """La source est un répertoire d'any2s3 : ses secrets partiraient vers le S3."""


def check_source_path(path: str, protected: tuple[str, ...], *, resolve: bool = True) -> None:
    """Refuse une source située dans un répertoire d'any2s3. resolve=False : sans lire le disque
    (un montage NFS bloqué ne doit pas bloquer l'enregistrement d'un profil)."""
    norm = os.path.realpath if resolve else os.path.abspath
    real = norm(path)
    for d in protected:
        for base in {os.path.abspath(d), os.path.realpath(d)}:
            if real == base or real.startswith(base.rstrip("/") + "/"):
                raise ForbiddenSource(tr("{path} : répertoire interne d'any2s3 (réglages, secrets), il ne peut pas être copié", path=path))


def _identities(protected: tuple[str, ...]) -> set[tuple[int, int]]:
    out = set()
    for d in protected:
        try:
            s = os.stat(d)
            out.add((s.st_dev, s.st_ino))
        except OSError:
            pass
    return out


class SourceUnavailable(Exception):
    """La source a cessé de répondre pendant le scan : le scan est à refaire à son retour."""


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
         progress=None, thread_prefix: str = "", on_error=None,
         abort: threading.Event | None = None,
         protected: tuple[str, ...] = ()) -> tuple[ScanStats, list[int]]:
    """Scanne `root`, met le journal à jour, renvoie (stats, uploads devenus obsolètes).

    on_error(exc) : appelé sur une erreur de lecture ; True = la source est indisponible, le scan
    s'arrête (SourceUnavailable) sans rien marquer comme disparu. `abort` peut aussi être levé de
    l'extérieur (montage bloqué détecté par la surveillance de la tâche). `protected` : répertoires
    d'any2s3, jamais copiés même s'ils sont sous la racine ou au bout d'un lien.
    """
    t0 = time.time()
    root_b = os.fsencode(os.path.abspath(root))
    if not os.path.isdir(root_b):
        raise FileNotFoundError(tr('source introuvable ou pas un répertoire : {root}', root=root))
    excl = Excluder(exclude)
    scan_id = jrnl.new_scan_id()
    stats = ScanStats()
    now = time.time()
    dirs: queue.Queue = queue.Queue()
    results: queue.Queue = queue.Queue(maxsize=64)
    pending = [1]
    pending_lock = threading.Lock()
    seen_dirs: set[tuple[int, int]] = set()
    internal = _identities(protected)
    seen_lock = threading.Lock()
    stop = stop or threading.Event()
    abort = abort or threading.Event()
    reason: list[str] = []

    def halted() -> bool:
        return stop.is_set() or abort.is_set()

    def suspect(exc: OSError, where: bytes) -> bool:
        if on_error is not None and on_error(exc):
            if not reason:
                reason.append(f"{display_path(where)} : {exc.strerror or exc}")
            abort.set()
            return True
        return False

    def put(item) -> None:
        while True:
            try:
                results.put(item, timeout=0.5)
                return
            except queue.Full:
                if abort.is_set():
                    return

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
                    tr('modifié récemment (min_age)'))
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
                if halted():
                    continue
                path = os.path.join(root_b, rel_dir) if rel_dir else root_b
                try:
                    it = os.scandir(path)
                except OSError as exc:
                    if suspect(exc, path):
                        continue
                    batch.append(excluded_entry(rel_dir or b".", tr('répertoire illisible : {exc_strerror}', exc_strerror=exc.strerror)))
                    put(("err", f"{display_path(path)} : {exc.strerror}"))
                    continue
                with it:
                    for de in it:
                        if abort.is_set():
                            break
                        rel = os.path.join(rel_dir, de.name) if rel_dir else de.name
                        rel_txt = display_path(rel).replace(os.sep, "/")
                        name_txt = display_path(de.name)
                        if excl.excluded(rel_txt, name_txt):
                            continue
                        try:
                            is_link = de.is_symlink()
                            if is_link and not follow_symlinks:
                                batch.append(excluded_entry(rel, tr('lien symbolique ignoré (follow_symlinks: false)')))
                                continue
                            s = de.stat(follow_symlinks=follow_symlinks)
                            if is_link and protected:
                                try:
                                    check_source_path(os.fsdecode(os.path.join(root_b, rel)), protected)
                                except ForbiddenSource:
                                    batch.append(excluded_entry(rel, tr("répertoire interne d'any2s3, jamais copié")))
                                    continue
                        except OSError as exc:
                            if suspect(exc, os.path.join(root_b, rel)):
                                break
                            batch.append(excluded_entry(rel, tr('stat impossible : {exc_strerror}', exc_strerror=exc.strerror)))
                            continue
                        if st.S_ISDIR(s.st_mode):
                            if (s.st_dev, s.st_ino) in internal:
                                batch.append(excluded_entry(rel, tr("répertoire interne d'any2s3, jamais copié")))
                                continue
                            if is_link:
                                with seen_lock:
                                    ident = (s.st_dev, s.st_ino)
                                    if ident in seen_dirs:
                                        batch.append(excluded_entry(rel, tr('boucle de liens symboliques ignorée')))
                                        continue
                                    seen_dirs.add(ident)
                            with pending_lock:
                                pending[0] += 1
                            subdirs += 1
                            dirs.put(rel)
                        elif st.S_ISREG(s.st_mode):
                            batch.append(entry_for_file(rel, s))
                        else:
                            batch.append(excluded_entry(rel, tr('fichier spécial (socket, FIFO, périphérique)')))
                        if len(batch) >= BATCH:
                            put(("batch", batch))
                            batch = []
            finally:
                if batch and not abort.is_set():
                    put(("batch", batch))
                put(("dir", rel_dir))
                with pending_lock:
                    pending[0] -= 1
                    if pending[0] == 0:
                        for _ in range(threads):
                            dirs.put(None)
                        put(("end", None))

    workers = [threading.Thread(target=worker, name=f"{thread_prefix}scan-{i}", daemon=True) for i in range(threads)]
    for w in workers:
        w.start()

    stale: list[int] = []
    while True:
        try:
            kind, payload = results.get(timeout=0.5)
        except queue.Empty:
            if abort.is_set():
                break
            continue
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
    if abort.is_set():
        # des fils peuvent rester bloqués sur un montage figé : ils sortiront à son retour
        for _ in range(threads):
            dirs.put(None)
        for w in workers:
            w.join(0.5)
        if stop.is_set():
            raise InterruptedError(tr('scan interrompu'))
        raise SourceUnavailable(reason[0] if reason else tr('la source ne répond plus'))
    for w in workers:
        w.join()
    if stop.is_set():
        raise InterruptedError(tr('scan interrompu'))
    found = stats.files + stats.excluded + stats.deferred
    if found == 0 and sum(n for n, _ in jrnl.counts().values()) > 0:
        # source vide alors que des fichiers étaient connus : prudence, rien n'est marqué disparu
        log.warning(tr("source vide alors que %d fichier(s) étaient connus : rien n'est marqué comme disparu (partage démonté ?)"), sum(n for n, _ in jrnl.counts().values()))
    else:
        jrnl.mark_unseen(scan_id)
    stats.seconds = time.time() - t0
    return stats, stale
