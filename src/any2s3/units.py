"""Conversion des tailles, débits et durées écrits par un humain."""

from __future__ import annotations

from any2s3.i18n import tr

import re

_SIZE_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([KMGTP]?)(i?)([BO]?)\s*$", re.IGNORECASE)
_DURATION_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([smhdw])", re.IGNORECASE)

_POWERS = {"": 0, "K": 1, "M": 2, "G": 3, "T": 4, "P": 5}
_DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_size(value: int | str) -> int:
    """'64MiB' -> 67108864, '20MB' -> 20000000, '1.5G' -> 1610612736 (sans « B », binaire).
    Unités françaises acceptées : '20Mo' = 20MB, '64Mio' = 64MiB, '500Ko', '1,5Go'."""
    if isinstance(value, bool):
        raise ValueError(tr('taille invalide : {value!r}', value=value))
    if isinstance(value, int):
        if value < 0:
            raise ValueError(tr('taille négative : {value}', value=value))
        return value
    m = _SIZE_RE.match(str(value))
    if not m:
        raise ValueError(tr('taille invalide : {value!r} (exemples : 64MiB, 20MB, 20Mo, 1G)', value=value))
    number, prefix, binary, byte = m.groups()
    number = number.replace(",", ".")
    prefix = prefix.upper()
    # « 20MB » = décimal ; « 20MiB » ou « 20M » = binaire (habitude des admins)
    base = 1000 if (byte and not binary) else 1024
    return int(float(number) * base ** _POWERS[prefix])


def parse_rate(value: int | str | None) -> float | None:
    """Débit en octets/s. None ou 'unlimited' = illimité, 0 ou 'pause' = pause."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip().lower()
    if text in ("unlimited", "illimite", "illimité", "off", "none", "", "max"):
        return None
    if text in ("pause", "0"):
        return 0.0
    if text.endswith("/s"):
        text = text[:-2]
    return float(parse_size(text))


def parse_duration(value: int | float | str) -> float:
    """'15m' -> 900, '1h30m' -> 5400, 30 -> 30 secondes."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    parts = _DURATION_RE.findall(text)
    if not parts or "".join(n + u for n, u in parts).lower() != text.replace(" ", "").lower():
        raise ValueError(tr('durée invalide : {value!r} (exemples : 30s, 15m, 1h30m)', value=value))
    return sum(float(n) * _DURATION_UNITS[u.lower()] for n, u in parts)


def human_size(n: float) -> str:
    n = float(n)
    for unit in ("o", "Kio", "Mio", "Gio", "Tio", "Pio"):
        if abs(n) < 1024 or unit == "Pio":
            return f"{n:.0f} {unit}" if unit == "o" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} Pio"


def human_rate(bps: float | None) -> str:
    if bps is None:
        return tr('illimité')
    if bps == 0:
        return "pause"
    return human_size(bps) + "/s"


def human_speed(bps: float) -> str:
    """Débit mesuré (jamais « pause » : 0 o/s veut dire que rien ne passe)."""
    return human_size(max(0.0, bps)) + "/s"


def human_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d:
        return f"{d}j {h:02d}h{m:02d}"
    if h:
        return f"{h}h{m:02d}m{s:02d}s"
    return f"{m}m{s:02d}s"


#: débit minimal accepté à la saisie : en dessous, c'est presque toujours une unité oubliée (« 20 » = 20 o/s)
MIN_RATE = 1024.0


def rate_problem(value) -> str | None:
    """Message si un débit saisi est absurdement faible (et sans doute une unité oubliée), sinon None."""
    rate = parse_rate(value)
    if rate is None or rate == 0 or rate >= MIN_RATE:
        return None
    return (tr('« {value} » = {rate:g} octet(s) par seconde : beaucoup trop lent (unité oubliée ?). Écrire par exemple 20MB/s, 20Mo/s ou 500KB/s ; vide = illimité, pause = arrêt', value=value, rate=rate))
