"""Ressources du serveur any2s3 (processeur, mémoire, réseau, disque), lues dans /proc toutes les 10 s.

Deux heures gardées en mémoire : de quoi voir si une copie est freinée par la machine elle-même."""

from __future__ import annotations

import os
import shutil
import threading
import time
from collections import deque
from pathlib import Path

PROC, NET = Path("/proc"), Path("/sys/class/net")


def cpu_times() -> tuple[float, float, float]:
    """(occupé, attente disque ou NFS, total) en ticks, tous processeurs confondus."""
    v = [int(x) for x in (PROC / "stat").read_text().split("\n", 1)[0].split()[1:9]]
    user, nice, system, idle, iowait, irq, softirq, steal = v + [0] * (8 - len(v))
    busy = user + nice + system + irq + softirq + steal
    return busy, iowait, busy + idle + iowait


def memory() -> tuple[int, int]:
    """(utilisée, totale) en octets ; le cache disque récupérable ne compte pas comme utilisé."""
    d = {}
    for line in (PROC / "meminfo").read_text().splitlines():
        k, _, v = line.partition(":")
        d[k] = int(v.split()[0]) * 1024
    return d["MemTotal"] - d.get("MemAvailable", d.get("MemFree", 0)), d["MemTotal"]


def interfaces() -> list[str]:
    """Interfaces comptées : les cartes physiques. Un bond ou un VLAN reposerait sur elles et serait compté
    deux fois ; sans carte physique (conteneur), les interfaces qui n'en recouvrent pas d'autre."""
    try:
        names = [n for n in sorted(os.listdir(NET)) if n != "lo" and (NET / n / "statistics").is_dir()]
    except OSError:
        return []
    physical = [n for n in names if (NET / n / "device").exists()]
    if physical:
        return physical
    return [n for n in names if not any(x.startswith("lower_") for x in os.listdir(NET / n))]


def net_bytes() -> tuple[int, int]:
    rx = tx = 0
    for n in interfaces():
        try:
            rx += int((NET / n / "statistics" / "rx_bytes").read_text())
            tx += int((NET / n / "statistics" / "tx_bytes").read_text())
        except (OSError, ValueError):
            continue
    return rx, tx


def process() -> tuple[float, int]:
    """(ticks processeur, mémoire résidente) du service any2s3."""
    fields = (PROC / "self" / "stat").read_text().rsplit(")", 1)[1].split()
    return int(fields[11]) + int(fields[12]), int(fields[21]) * os.sysconf("SC_PAGE_SIZE")


class SystemMonitor:
    def __init__(self, state_dir: str | Path, *, every: float = 10.0, keep: int = 720):
        self.state_dir, self.every = str(state_dir), every
        self.points: deque[dict] = deque(maxlen=keep)
        self._last: tuple | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="system-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        self.sample()
        wait = 2.0   # premier point tôt, puis au rythme normal
        while not self._stop.wait(wait):
            self.sample()
            wait = self.every

    def sample(self) -> None:
        try:
            now = time.time()
            cur = (now, cpu_times(), net_bytes(), process())
            used, total = memory()
            last, self._last = self._last, cur
            if last is None or now - last[0] <= 0:
                return
            dt = now - last[0]
            (b0, w0, t0), (b1, w1, t1) = last[1], cur[1]
            ticks = max(1, t1 - t0)
            self.points.append({
                "t": round(now, 1), "cpu": round(100 * max(0, b1 - b0) / ticks, 1),
                "iowait": round(100 * max(0, w1 - w0) / ticks, 1),
                "app_cpu": round(100 * max(0, cur[3][0] - last[3][0]) / os.sysconf("SC_CLK_TCK") / dt / (os.cpu_count() or 1), 1),
                "mem": used, "app_mem": cur[3][1],
                "rx": round(max(0, cur[2][0] - last[2][0]) / dt), "tx": round(max(0, cur[2][1] - last[2][1]) / dt)})
        except (OSError, ValueError, KeyError, IndexError):   # /proc masqué ou autre système : pas de mesure
            return

    def view(self) -> dict:
        try:
            _used, total = memory()
        except (OSError, KeyError, ValueError):
            total = None
        try:
            d = shutil.disk_usage(self.state_dir)
            disk = {"total": d.total, "free": d.free}
        except OSError:
            disk = None
        try:
            load = os.getloadavg()[0]
        except OSError:
            load = None
        return {"cpus": os.cpu_count(), "mem_total": total, "disk": disk, "load": load,
                "interfaces": interfaces(), "points": list(self.points)}
