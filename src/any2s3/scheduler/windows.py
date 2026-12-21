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

    def _week(self) -> list[tuple[int, int, float | None]]:
        """Semaine découpée en segments de débit constant : (minute de début, minute de fin, débit),
        minutes comptées depuis lundi 00:00. Calculé une fois : le planning se répète chaque semaine."""
        if getattr(self, "_segments", None) is None:
            monday = datetime(2024, 1, 1, tzinfo=self.tz)   # un lundi
            segs: list[tuple[int, int, float | None]] = []
            for m in range(7 * 1440):
                rate = self._rate_at_week_minute(m, monday)
                if segs and segs[-1][2] == rate and segs[-1][1] == m:
                    segs[-1] = (segs[-1][0], m + 1, rate)
                else:
                    segs.append((m, m + 1, rate))
            self._segments = segs
        return self._segments

    def _rate_at_week_minute(self, m: int, monday: datetime) -> float | None:
        day, minute = divmod(m, 1440)
        return self.rate_at(monday.replace(day=1 + day, hour=minute // 60, minute=minute % 60))

    def eta(self, remaining_bytes: int, capacity_bps: float, now: datetime | None = None,
            horizon_days: int = 60) -> datetime | None:
        """Heure de fin : la copie avance au débit min(plafond de la plage, capacité) dans chaque
        segment du planning, segment après segment (quelques dizaines d'étapes par semaine).

        capacity_bps : débit observé quand rien ne bride la copie.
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
        segs = self._week()
        week = 7 * 1440 * 60.0
        # position dans la semaine, en secondes depuis lundi 00:00 (heure locale)
        pos = (t.weekday() * 1440 + t.hour * 60 + t.minute) * 60.0 + t.second + t.microsecond / 1e6
        left = float(remaining_bytes)
        elapsed, horizon = 0.0, horizon_days * 86400.0
        i = next(k for k, (a, b, _r) in enumerate(segs) if a * 60 <= pos < b * 60)
        while elapsed < horizon:
            a, b, rate = segs[i]
            span = b * 60.0 - pos
            eff = capacity_bps if rate is None else min(rate, capacity_bps)
            if eff > 0:
                if left <= eff * span:
                    return t + timedelta(seconds=elapsed + left / eff)
                left -= eff * span
            elapsed += span
            i += 1
            if i == len(segs):
                i = 0
            pos = segs[i][0] * 60.0
        return None
