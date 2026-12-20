"""Plages horaires : débit autorisé à un instant donné, et heure de fin simulée."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ..profiles.model import Schedule as ScheduleModel
from ..profiles.model import expand_days
from ..units import parse_rate

_UNSET = object()


@dataclass
class _Window:
    days: list[int]
    start: int   # minutes depuis minuit
    end: int     # minutes depuis minuit (peut être <= start : la plage passe minuit)
    rate: float | None


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


class Schedule:
    """Débit par défaut du profil, remplacé par la première plage qui couvre l'instant."""

    def __init__(self, model: ScheduleModel, default_rate: float | None):
        self.tz = ZoneInfo(model.timezone)
        self.default_rate = default_rate
        self.windows = [
            _Window(expand_days(w.days), _minutes(w.from_), _minutes(w.to), parse_rate(w.rate))
            for w in model.windows
        ]

    def rate_at(self, when: datetime | None = None) -> float | None:
        when = (when or datetime.now(self.tz)).astimezone(self.tz)
        dow = when.weekday()
        minute = when.hour * 60 + when.minute
        for w in self.windows:
            if w.start < w.end:
                if dow in w.days and w.start <= minute < w.end:
                    return w.rate
            elif w.start == w.end:  # journée entière
                if dow in w.days:
                    return w.rate
            else:  # passe minuit : [start, 24h) le jour indiqué, [0, end) le lendemain
                if dow in w.days and minute >= w.start:
                    return w.rate
                if (dow - 1) % 7 in w.days and minute < w.end:
                    return w.rate
        return self.default_rate

    def describe_now(self) -> str:
        from ..units import human_rate

        return human_rate(self.rate_at())

    def eta(self, remaining_bytes: int, capacity_bps: float, now: datetime | None = None,
            horizon_days: int = 60) -> datetime | None:
        """Heure de fin en simulant les plages minute par minute.

        capacity_bps : débit observé quand rien ne bride la copie. Dans chaque minute, le
        débit retenu est min(plafond de la plage, capacité).
        """
        if remaining_bytes <= 0:
            return now or datetime.now(self.tz)
        if capacity_bps <= 0:
            return None
        t = (now or datetime.now(self.tz)).astimezone(self.tz)
        if not self.windows:
            rate = self.default_rate
            eff = capacity_bps if rate is None else min(rate, capacity_bps)
            return t + timedelta(seconds=remaining_bytes / eff) if eff > 0 else None
        left = float(remaining_bytes)
        # première minute partielle
        step = timedelta(seconds=60 - t.second - t.microsecond / 1e6)
        end = t + timedelta(days=horizon_days)
        while t < end:
            rate = self.rate_at(t)
            eff = capacity_bps if rate is None else min(rate, capacity_bps)
            secs = step.total_seconds()
            if eff > 0:
                if left <= eff * secs:
                    return t + timedelta(seconds=left / eff)
                left -= eff * secs
            t += step
            step = timedelta(minutes=1)
        return None
