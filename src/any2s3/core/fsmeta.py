"""Date de création (« birth time ») d'un fichier, via l'appel système statx de Linux.

Python ne l'expose pas sous Linux (os.stat n'a pas st_birthtime). glibc 2.28+ fournit
statx() ; le système de fichiers doit la connaître (xfs, ext4, btrfs : oui ; NFS : selon le
serveur et le noyau — souvent non). Absente : None, et rien n'est inventé.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import threading

AT_FDCWD = -100
AT_SYMLINK_NOFOLLOW = 0x100
AT_STATX_DONT_SYNC = 0x4000   # pas d'aller-retour réseau en plus sur NFS
STATX_BTIME = 0x800


class _Timestamp(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_int64), ("tv_nsec", ctypes.c_uint32), ("_pad", ctypes.c_int32)]


class _Statx(ctypes.Structure):
    _fields_ = [
        ("stx_mask", ctypes.c_uint32), ("stx_blksize", ctypes.c_uint32), ("stx_attributes", ctypes.c_uint64),
        ("stx_nlink", ctypes.c_uint32), ("stx_uid", ctypes.c_uint32), ("stx_gid", ctypes.c_uint32),
        ("stx_mode", ctypes.c_uint16), ("_pad1", ctypes.c_uint16), ("stx_ino", ctypes.c_uint64),
        ("stx_size", ctypes.c_uint64), ("stx_blocks", ctypes.c_uint64), ("stx_attributes_mask", ctypes.c_uint64),
        ("stx_atime", _Timestamp), ("stx_btime", _Timestamp), ("stx_ctime", _Timestamp), ("stx_mtime", _Timestamp),
        ("stx_rdev_major", ctypes.c_uint32), ("stx_rdev_minor", ctypes.c_uint32),
        ("stx_dev_major", ctypes.c_uint32), ("stx_dev_minor", ctypes.c_uint32),
        ("_spare", ctypes.c_uint64 * 14),
    ]


_lock = threading.Lock()
_statx = None
_loaded = False


def _load():
    global _statx, _loaded
    with _lock:
        if _loaded:
            return _statx
        _loaded = True
        try:
            libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
            fn = libc.statx
            fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(_Statx)]
            fn.restype = ctypes.c_int
            _statx = fn
        except (OSError, AttributeError):
            _statx = None
        return _statx


def birth_time_ns(path: bytes | str) -> int | None:
    """Date de création en nanosecondes depuis 1970, ou None si le système ne la fournit pas."""
    fn = _load()
    if fn is None:
        return None
    buf = _Statx()
    raw = os.fsencode(path)
    if fn(AT_FDCWD, raw, AT_SYMLINK_NOFOLLOW | AT_STATX_DONT_SYNC, STATX_BTIME, ctypes.byref(buf)) != 0:
        return None
    if not buf.stx_mask & STATX_BTIME:
        return None
    ts = buf.stx_btime
    if ts.tv_sec <= 0:
        return None
    return ts.tv_sec * 1_000_000_000 + ts.tv_nsec
