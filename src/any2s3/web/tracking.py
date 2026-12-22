"""Entretien des suivis en arrière-plan : conversion des anciens suivis, index de recherche des fichiers.

Un seul fil, en priorité basse. La conversion n'a lieu que lorsque la tâche ne tourne pas (sinon la tâche la
fait elle-même au lancement) ; l'index, dans son propre fichier, se construit aussi pendant la copie, avec au
plus la moitié du temps d'un processeur, et jamais pendant le scan.
"""

from __future__ import annotations

import fcntl
import logging
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

from any2s3.i18n import tr

from ..core import journal as J
from ..core import searchindex as si

log = logging.getLogger(__name__)

EVERY = 5.0
QUIET_PHASES = ("copy", "finishing", "done")


class TrackingKeeper:
    def __init__(self, jobs, profiles):
        self.jobs, self.profiles = jobs, profiles
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.converting: str | None = None
        self.building: str | None = None
        self._blocked: dict[str, str] = {}        # nom -> « disk » : place insuffisante au dernier passage
        self._seen: dict[str, tuple] = {}         # nom -> signature du suivi à jour
        self._said: set[tuple[str, str]] = set()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="entretien-suivi", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(15)

    def _loop(self) -> None:
        try:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)
        except OSError:
            pass
        while not self._stop.wait(EVERY):
            self.tick()

    def tick(self) -> None:
        for jp in sorted((self.jobs.state_dir / "jobs").glob("*/journal.db")):
            if self._stop.is_set():
                return
            name = jp.parent.name
            try:
                self._keep(name, jp)
            except Exception as exc:  # noqa: BLE001  (un suivi illisible ne doit pas arrêter l'entretien des autres)
                self._once(name, str(exc), logging.WARNING, tr("entretien du suivi de %s : %s"), name, exc)
            finally:
                self.converting = self.building = None

    def _once(self, name: str, key: str, level: int, msg: str, *args) -> None:
        if (name, key) not in self._said:
            self._said.add((name, key))
            log.log(level, msg, *args)

    def _keep(self, name: str, jp: Path) -> None:
        sig = self.jobs._journal_signature(jp)
        if self._seen.get(name) == sig:
            return
        try:
            wanted = self.profiles.get(name).tracking.search_index
        except Exception:  # noqa: BLE001  (profil supprimé ou illisible : on ne touche à rien)
            return
        running = self.jobs.running(name)
        if running and getattr(self.jobs.get(name), "phase", "") not in QUIET_PHASES:
            return
        ro = J.Journal(jp, readonly=True)
        try:
            old, last = ro.needs_upgrade or ro.get_meta("journal_id") is None, ro.max_id()
            need = ro.upgrade_bytes()
        finally:
            ro.close()
        if old:
            if running or not self._convert(name, jp, need):
                return
        if not wanted:
            si.remove(jp)
        elif last > si.MIN_FILES and si.supported():
            self.building = name
            if si.progress(jp)[1] < last:
                self._once(name, "build", logging.INFO, tr("index de recherche de %s : construction pour %d fichiers"), name, last)
            state = si.build(jp, pause=self._pause)
            if state == "disk":
                self._blocked[name] = "disk"
                self._once(name, "disk", logging.WARNING,
                           tr("index de recherche de %s non construit : pas assez de place sur le disque"), name)
                return
            self._blocked.pop(name, None)
            if state != "ready":
                return
        self._seen[name] = sig if not running else ()

    def _pause(self, seconds: float) -> bool:
        """Entre deux lots : autant de repos que de travail si une copie tourne."""
        job = self.jobs.get(self.building or "")
        if job is not None and self.jobs.running(self.building or "") and job.phase not in QUIET_PHASES:
            return True          # la tâche vient de démarrer : son scan passe d'abord
        busy = any(self.jobs.running(n) for n in list(self.jobs._threads))
        return self._stop.wait(seconds if busy else 0.001)

    def _convert(self, name: str, jp: Path, need: int) -> bool:
        if shutil.disk_usage(jp.parent).free < need + si.MARGIN:
            self._once(name, "convdisk", logging.WARNING, tr("suivi de %s non converti : pas assez de place sur le disque"), name)
            return False
        lock = self.jobs.tracking_lock(name)
        if not lock.acquire(blocking=False):
            return False
        try:
            fh = open(jp.parent / ".lock", "a+")   # même verrou que la commande any2s3 run
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                fh.close()
                return False
            try:
                self.converting = name
                t0 = time.monotonic()
                j = J.Journal(jp)
                try:
                    done = j.upgrade(self._stop.is_set)
                finally:
                    j.close()
                if done:
                    log.info(tr("suivi de %s converti pour la recherche rapide en %.0f s"), name, time.monotonic() - t0)
                return done
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)
                fh.close()
        finally:
            self.converting = None
            lock.release()

    def info(self, name: str, wanted: bool) -> dict:
        """État de l'index de recherche, pour l'interface."""
        jp = self.jobs.journal_path(name)
        out = {"state": "small", "percent": 100.0, "files": 0, "size": 0, "converting": self.converting == name}
        try:
            j = J.Journal(jp, readonly=True)
            try:
                last, ident = j.max_id(), j.get_meta("journal_id")
            finally:
                j.close()
        except sqlite3.Error:
            return out
        out["files"] = last
        if last <= si.MIN_FILES:
            return out
        if not wanted:
            return {**out, "state": "off", "percent": 0.0}
        if not si.supported():
            return {**out, "state": "unsupported", "percent": 0.0}
        got, done = si.progress(jp)
        done = done if got == ident else 0
        state = "ready" if done >= last else self._blocked.get(name) or ("building" if self.building == name or done else "waiting")
        return {**out, "state": state, "percent": round(100 * done / last, 1), "size": si.size(jp)}

