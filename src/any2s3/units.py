"""Conversion des tailles, débits et durées écrits par un humain."""

from __future__ import annotations

import re

_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([KMGTP]?)(i?)(B?)\s*$", re.IGNORECASE)
_DURATION_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([smhdw])", re.IGNORECASE)

_POWERS = {"": 0, "K": 1, "M": 2, "G": 3, "T": 4, "P": 5}
_DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_size(value: int | str) -> int:
    """'64MiB' -> 67108864, '20MB' -> 20000000, '1.5G' -> 1610612736 (sans « B », binaire)."""
    if isinstance(value, bool):
        raise ValueError(f"taille invalide : {value!r}")
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"taille négative : {value}")
        return value
    m = _SIZE_RE.match(str(value))
    if not m:
        raise ValueError(f"taille invalide : {value!r} (exemples : 64MiB, 20MB, 1G)")
    number, prefix, binary, byte = m.groups()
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
    if text in ("unlimited", "illimite", "illimité", "off", "none", ""):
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
        raise ValueError(f"durée invalide : {value!r} (exemples : 30s, 15m, 1h30m)")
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
        return "illimité"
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
