"""Limiteur de débit partagé (token bucket), porte de pause et budget mémoire."""

from __future__ import annotations

import io
import os
import threading
import time


class RateLimiter:
    """Débit global en octets/s, modifiable à chaud. None = illimité, 0 = pause."""

    def __init__(self, rate: float | None = None, burst_seconds: float = 0.5):
        self._cond = threading.Condition()
        self._rate: float | None = None
        self._tokens = 0.0
        self._last = time.monotonic()
        self._burst_seconds = burst_seconds
        self._stopped = False
        self.set_rate(rate)

    @property
    def rate(self) -> float | None:
        return self._rate

    @property
    def paused(self) -> bool:
        return self._rate == 0

    def set_rate(self, rate: float | None) -> None:
        with self._cond:
            if rate is not None and rate < 0:
                raise ValueError("débit négatif")
            self._refill()
            self._rate = rate
            if rate:
                self._tokens = min(self._tokens, self._capacity())
            self._cond.notify_all()

    def stop(self) -> None:
        with self._cond:
            self._stopped = True
            self._cond.notify_all()

    def _capacity(self) -> float:
        # au moins 64 Kio pour ne pas fragmenter les petites lectures
        return max(64 * 1024.0, (self._rate or 0) * self._burst_seconds)

    def _refill(self) -> None:
        now = time.monotonic()
        if self._rate:
            self._tokens = min(self._capacity(), self._tokens + (now - self._last) * self._rate)
        self._last = now

    def wait_not_paused(self, stop: threading.Event | None = None) -> bool:
        """Bloque tant que le débit est à 0. Renvoie False si l'arrêt est demandé."""
        with self._cond:
            while self._rate == 0 and not self._stopped and not (stop and stop.is_set()):
                self._cond.wait(0.5)
            return not (self._stopped or (stop and stop.is_set()))

    def consume(self, n: int) -> None:
        """Attend d'avoir le droit d'envoyer n octets.

        Une pause survenue pendant l'envoi d'une part n'arrête pas cette part (cela
        provoquerait un timeout côté S3) : elle termine au dernier débit non nul.
        """
        if n <= 0:
            return
        with self._cond:
            remaining = float(n)
            last_rate = self._rate
            while remaining > 0:
                if self._stopped:
                    return
                rate = self._rate if self._rate != 0 else last_rate
                if not rate:  # illimité
                    return
                last_rate = rate
                self._refill()
                take = min(remaining, self._tokens)
                if take > 0:
                    self._tokens -= take
                    remaining -= take
                    continue
                need = min(remaining, self._capacity())
                self._cond.wait(max(0.001, (need - self._tokens) / rate))


class MemoryBudget:
    """Limite la mémoire occupée par les parts en cours d'envoi."""

    def __init__(self, total: int):
        self.total = total
        self._used = 0
        self._cond = threading.Condition()

    def acquire(self, n: int, stop: threading.Event | None = None) -> bool:
        n = min(n, self.total)
        with self._cond:
            while self._used + n > self.total:
                if stop and stop.is_set():
                    return False
                self._cond.wait(0.5)
            self._used += n
            return True

    def release(self, n: int) -> None:
        n = min(n, self.total)
        with self._cond:
            self._used -= n
            self._cond.notify_all()


class ThrottledReader(io.RawIOBase):
    """Flux lisible et repositionnable (pour les retries de botocore), soumis au limiteur.

    Source : un buffer en mémoire, ou une plage [offset, offset+length) d'un fichier.
    `on_read` reçoit les octets lus pour la première fois (progression) : un retry
    qui relit depuis le début n'est pas compté deux fois.
    """

    CHUNK = 256 * 1024

    def __init__(self, limiter: RateLimiter | None, *, data: bytes | memoryview | None = None,
                 path: bytes | str | None = None, offset: int = 0, length: int = 0,
                 on_read=None, reader=None):
        """reader : objet qui lit la source par plages (pread(taille, position)), par exemple un objet
        d'une source S3 ouvert pour la copie ; il n'est pas fermé ici."""
        super().__init__()
        self._limiter = limiter
        self._data = memoryview(data) if data is not None else None
        self._length = len(self._data) if self._data is not None else length
        self._offset = offset
        self._fd = os.open(path, os.O_RDONLY) if path is not None else None
        self._reader = reader
        self._pos = 0
        self._on_read = on_read
        self._high = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, pos: int, whence: int = 0) -> int:
        if whence == 0:
            new = pos
        elif whence == 1:
            new = self._pos + pos
        else:
            new = self._length + pos
        new = max(0, min(self._length, new))
        self._pos = new
        return new

    def __len__(self) -> int:
        return self._length

    def read(self, size: int = -1) -> bytes:
        remaining = self._length - self._pos
        if remaining <= 0:
            return b""
        if size is None or size < 0 or size > remaining:
            size = remaining
        size = min(size, self.CHUNK) if self._limiter and self._limiter.rate else size
        if self._reader is not None:
            size = min(size, 8 * 1024 * 1024)   # lecture distante : par morceaux, jamais toute la part
        if self._limiter:
            self._limiter.consume(size)
        if self._data is not None:
            chunk = self._data[self._pos:self._pos + size].tobytes()
        elif self._reader is not None:
            chunk = self._reader.pread(size, self._offset + self._pos)
            if len(chunk) != size:
                raise IOError("source raccourcie pendant l'envoi")
        else:
            chunk = os.pread(self._fd, size, self._offset + self._pos)
            if len(chunk) != size:
                raise IOError("fichier source raccourci pendant l'envoi")
        self._pos += len(chunk)
        if self._pos > self._high:
            if self._on_read:
                self._on_read(self._pos - self._high)
            self._high = self._pos
        return chunk

    def readinto(self, b) -> int:
        chunk = self.read(len(b))
        n = len(chunk)
        b[:n] = chunk
        return n

    def close(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            finally:
                self._fd = None
        super().close()
