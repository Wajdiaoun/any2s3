from __future__ import annotations

import os
import stat
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from any2s3.cli import TEMPLATE
from any2s3.core import journal as J
from any2s3.core.keys import Excluder, KeyError_, relpath_to_key
from any2s3.core.ratelimit import MemoryBudget, RateLimiter, ThrottledReader
from any2s3.core.s3client import _proxy_url, host_bypasses_proxy
from any2s3.core.transfer import TooLarge, TransferConfig, plan_part_size
from any2s3.profiles.model import Profile, expand_days
from any2s3.scheduler import Schedule
from any2s3.secrets import SecretStore
from any2s3.units import parse_duration, parse_rate, parse_size

MiB, GiB, TiB = 1 << 20, 1 << 30, 1 << 40


# ------------------------------------------------------------------ unités
@pytest.mark.parametrize("text,expected", [
    ("64MiB", 64 * MiB), ("64M", 64 * MiB), ("20MB", 20_000_000), ("1.5G", int(1.5 * GiB)),
    ("5TiB", 5 * TiB), ("1024", 1024), (2048, 2048), ("10 KiB", 10240),
])
def test_parse_size(text, expected):
    assert parse_size(text) == expected


@pytest.mark.parametrize("bad", ["", "abc", "-5M", "5X", True])
def test_parse_size_invalid(bad):
    with pytest.raises(ValueError):
        parse_size(bad)


def test_parse_rate_and_duration():
    assert parse_rate("unlimited") is None and parse_rate(None) is None
    assert parse_rate("pause") == 0
    assert parse_rate("20MB/s") == 20_000_000
    assert parse_duration("1h30m") == 5400 and parse_duration("15m") == 900 and parse_duration(30) == 30
    with pytest.raises(ValueError):
        parse_duration("15 minutes")


# ------------------------------------------------------------------ profils
def _base(**over):
    d = {"name": "p1", "source": {"path": "/tmp"}, "destination": {"bucket": "mon-bucket"}}
    d.update(over)
    return d


def test_template_is_valid(tmp_path):
    f = tmp_path / "p.yaml"
    f.write_text(TEMPLATE.format(name="demo"))
    p = Profile.load(f)
    assert p.schedule.windows[0].from_ == "08:00"
    # export puis réimport : identique
    f2 = tmp_path / "p2.yaml"
    p.save(f2)
    assert Profile.load(f2) == p
    assert "secret" not in f2.read_text().lower().replace("secret set", "")


@pytest.mark.parametrize("over,msg", [
    ({"unknown": 1}, "Extra inputs"),
    ({"copy": {"part_size": "1MiB"}}, "5MiB"),
    ({"copy": {"workers": 0}}, "greater than or equal"),
    ({"destination": {"bucket": "Bad_Bucket!"}}, "bucket"),
    ({"destination": {"bucket": "ok-bucket", "credentials": "plaintext"}}, "credentials"),
    ({"schedule": {"windows": [{"days": ["mon"], "from": "25:00", "to": "08:00", "rate": "pause"}]}}, "heure"),
    ({"schedule": {"windows": [{"days": ["xyz"], "from": "08:00", "to": "09:00", "rate": "pause"}]}}, "jour"),
    ({"schedule": {"timezone": "Mars/Olympus"}}, "fuseau"),
    ({"version": 99}, "version"),
])
def test_profile_validation_errors(over, msg):
    with pytest.raises(ValidationError) as exc:
        Profile.model_validate(_base(**over))
    assert msg.lower() in str(exc.value).lower()


def test_prefix_normalized():
    p = Profile.model_validate(_base(destination={"bucket": "mon-bucket", "prefix": "/a/b"}))
    assert p.destination.prefix == "a/b/"


def test_expand_days():
    assert expand_days(["mon-fri"]) == [0, 1, 2, 3, 4]
    assert expand_days(["fri-mon"]) == [0, 4, 5, 6]
    assert expand_days(["sam", "dim"]) == [5, 6]
    assert expand_days(["all"]) == list(range(7))


# ------------------------------------------------------------------ planning
def _sched(windows, default=None, tz="Europe/Paris"):
    p = Profile.model_validate(_base(schedule={"timezone": tz, "windows": windows}))
    return Schedule(p.schedule, default)


def test_schedule_rate_at():
    s = _sched([
        {"days": ["mon-fri"], "from": "08:00", "to": "19:00", "rate": "20MB/s"},
        {"days": ["mon-fri"], "from": "19:00", "to": "08:00", "rate": "unlimited"},
        {"days": ["sat"], "from": "10:00", "to": "14:00", "rate": "pause"},
    ], default=5_000_000)
    tz = ZoneInfo("Europe/Paris")
    assert s.rate_at(datetime(2026, 12, 21, 9, 0, tzinfo=tz)) == 20_000_000      # lundi 9h
    assert s.rate_at(datetime(2026, 12, 21, 23, 0, tzinfo=tz)) is None           # lundi 23h
    assert s.rate_at(datetime(2026, 12, 22, 3, 0, tzinfo=tz)) is None            # mardi 3h (plage de lundi soir)
    assert s.rate_at(datetime(2026, 12, 26, 11, 0, tzinfo=tz)) == 0              # samedi 11h : pause
    assert s.rate_at(datetime(2026, 12, 26, 15, 0, tzinfo=tz)) == 5_000_000      # samedi 15h : défaut
    assert s.rate_at(datetime(2026, 12, 26, 3, 0, tzinfo=tz)) is None            # samedi 3h : plage de vendredi soir
    assert s.rate_at(datetime(2026, 12, 27, 3, 0, tzinfo=tz)) == 5_000_000       # dimanche 3h


def test_schedule_eta_accounts_for_pauses():
    tz = ZoneInfo("Europe/Paris")
    s = _sched([{"days": ["all"], "from": "08:00", "to": "20:00", "rate": "pause"}])
    start = datetime(2026, 12, 21, 19, 0, tzinfo=tz)
    # 2 h de transfert à 1 Mo/s, mais la copie ne tourne qu'à partir de 20h
    eta = s.eta(7200 * 1_000_000, 1_000_000, now=start)
    assert eta == datetime(2026, 12, 21, 22, 0, tzinfo=tz)
    # sans plage : calcul direct
    s2 = _sched([], default=None)
    assert s2.eta(3600, 1, now=start) == datetime(2026, 12, 21, 20, 0, tzinfo=tz)
    assert s2.eta(10, 0, now=start) is None


# ------------------------------------------------------------------ tailles de part
def _cfg(**kw):
    base = dict(multipart_threshold=64 * MiB, part_size=64 * MiB, max_part_size=5 * GiB, max_parts=10000,
                max_object_size=5 * TiB, part_concurrency=4, verify="sha256", overwrite="if-different",
                preserve_metadata=True, retries=3)
    base.update(kw)
    return TransferConfig(**base)


def test_part_size_grows_for_huge_files():
    cfg = _cfg()
    assert plan_part_size(100 * GiB, cfg) == 64 * MiB
    p = plan_part_size(5 * TiB, cfg)
    assert p % MiB == 0 and -(-5 * TiB // p) <= 10000 and p <= 5 * GiB
    assert plan_part_size(1000 * GiB, cfg) == 103 * MiB  # 1000 Gio / 10000 = 102,4 Mio -> 103 Mio


def test_part_size_limits():
    with pytest.raises(TooLarge):
        plan_part_size(6 * TiB, _cfg())
    # un stockage qui accepte plus (ex. MinIO : 10000 x 5 Gio)
    big = _cfg(max_object_size=48 * TiB)
    p = plan_part_size(40 * TiB, big)
    assert p <= 5 * GiB and -(-40 * TiB // p) <= 10000


# ------------------------------------------------------------------ limiteur
def test_rate_limiter_accuracy():
    lim = RateLimiter(4 * MiB)
    t0 = time.monotonic()
    for _ in range(16):
        lim.consume(512 * 1024)  # 8 Mio
    dt = time.monotonic() - t0
    assert 1.6 < dt < 2.6, dt


def test_rate_limiter_pause_and_resume():
    lim = RateLimiter(0)
    stop = threading.Event()
    released = []

    def waiter():
        released.append(lim.wait_not_paused(stop))

    t = threading.Thread(target=waiter)
    t.start()
    time.sleep(0.3)
    assert not released
    lim.set_rate(None)
    t.join(2)
    assert released == [True]


def test_throttled_reader_retry_not_double_counted(tmp_path):
    counted = []
    data = os.urandom(300_000)
    r = ThrottledReader(None, data=data, on_read=counted.append)
    assert r.read() == data
    r.seek(0)
    assert r.read() == data  # un retry relit tout
    assert sum(counted) == len(data)
    f = tmp_path / "f"
    f.write_bytes(data)
    r2 = ThrottledReader(None, path=str(f), offset=1000, length=5000)
    assert r2.read() == data[1000:6000]
    r2.seek(-10, 2)
    assert r2.read() == data[5990:6000]
    r2.close()


def test_memory_budget_blocks():
    b = MemoryBudget(100)
    assert b.acquire(60)
    stop = threading.Event()
    got = []
    t = threading.Thread(target=lambda: got.append(b.acquire(60, stop)))
    t.start()
    time.sleep(0.2)
    assert not got
    b.release(60)
    t.join(2)
    assert got == [True]


# ------------------------------------------------------------------ clés
def test_keys():
    assert relpath_to_key("a/été.txt".encode(), "p/") == "p/a/été.txt"
    with pytest.raises(KeyError_, match="UTF-8"):
        relpath_to_key(b"caf\xe9.txt", "")
    with pytest.raises(KeyError_, match="1024"):
        relpath_to_key(b"x" * 1100, "")
    with pytest.raises(KeyError_, match="contr"):
        relpath_to_key(b"a\nb", "")


def test_excluder():
    e = Excluder(["*.tmp", ".snapshot/**", "logs/*.gz"])
    assert e.excluded("a/b/c.tmp", "c.tmp")
    assert e.excluded(".snapshot", ".snapshot")
    assert e.excluded("x/.snapshot", ".snapshot")
    assert e.excluded("logs/a.gz", "a.gz")
    assert not e.excluded("other/a.gz", "a.gz")
    assert not e.excluded("a/b/c.txt", "c.txt")


# ------------------------------------------------------------------ proxy
def test_no_proxy_matching():
    np = ["10.0.0.0/8", "*.interne.fr", ".corp.local", "s3.exact.fr"]
    assert host_bypasses_proxy("10.10.10.150", np)
    assert not host_bypasses_proxy("192.168.1.1", np)
    assert host_bypasses_proxy("s3.interne.fr", np)
    assert host_bypasses_proxy("a.corp.local", np) and host_bypasses_proxy("corp.local", np)
    assert host_bypasses_proxy("S3.EXACT.FR", np)
    assert not host_bypasses_proxy("s3.amazonaws.com", np)
    assert _proxy_url("http://proxy:8080", ("u@x", "p:w")) == "http://u%40x:p%3Aw@proxy:8080"


# ------------------------------------------------------------------ secrets
def test_secret_store(tmp_path):
    st = SecretStore(tmp_path)
    st.set("s3", {"access_key": "AK", "secret_key": "TRES-SECRET"})
    assert SecretStore(tmp_path).get("s3")["secret_key"] == "TRES-SECRET"
    assert b"TRES-SECRET" not in (tmp_path / "secrets.enc").read_bytes()
    assert stat.S_IMODE((tmp_path / "master.key").stat().st_mode) == 0o600
    assert st.names() == ["s3"]
    os.chmod(tmp_path / "master.key", 0o644)
    with pytest.raises(PermissionError):
        st.get("s3")
    os.chmod(tmp_path / "master.key", 0o600)
    st.delete("s3")
    with pytest.raises(KeyError):
        st.get("s3")


# ------------------------------------------------------------------ journal
def _entry(rel, size=10, mtime=1, status=J.PENDING, key="k"):
    return (rel, size, mtime, 0o644, 0, 0, key, status, None)


def test_journal_rescan_logic(tmp_path):
    j = J.Journal(tmp_path / "j.db")
    sid = j.new_scan_id()
    j.upsert_scanned(sid, [_entry(b"a"), _entry(b"b"), _entry(b"c")])
    rows = {r.relpath: r for r in j.iter_files()}
    j.set_status(rows[b"a"].id, J.DONE, sha256="x")
    j.set_status(rows[b"b"].id, J.DONE)
    j.start_upload(rows[b"c"].id, "up1", 5, 10, 1)
    j.set_status(rows[b"c"].id, J.IN_PROGRESS)
    sid = j.new_scan_id()
    # a inchangé ; b modifié ; c modifié pendant son upload ; d nouveau
    stale = j.upsert_scanned(sid, [_entry(b"a"), _entry(b"b", mtime=2), _entry(b"c", size=20), _entry(b"d")])
    rows = {r.relpath: r for r in j.iter_files()}
    assert rows[b"a"].status == J.DONE and rows[b"a"].sha256 == "x"
    assert rows[b"b"].status == J.PENDING
    assert rows[b"c"].status == J.PENDING and stale == [rows[b"c"].id]
    assert rows[b"d"].status == J.PENDING
    sid = j.new_scan_id()
    j.upsert_scanned(sid, [_entry(b"a"), _entry(b"b", mtime=2)])
    j.mark_unseen(sid)
    rows = {r.relpath: r for r in j.iter_files()}
    assert rows[b"d"].status == J.VANISHED and rows[b"a"].status == J.DONE
    # lecture par lots
    assert [r.relpath for r in j.files_to_copy(batch=1)] == [b"b"]
    j.close()


def _eta_minute_by_minute(sched, remaining, capacity, t):
    """Référence : la simulation minute par minute des versions 0.7 et avant."""
    from datetime import timedelta
    left = float(remaining)
    step = timedelta(seconds=60 - t.second - t.microsecond / 1e6)
    end = t + timedelta(days=60)
    while t < end:
        rate = sched.rate_at(t)
        eff = capacity if rate is None else min(rate, capacity)
        secs = step.total_seconds()
        if eff > 0:
            if left <= eff * secs:
                return t + timedelta(seconds=left / eff)
            left -= eff * secs
        t += step
        step = timedelta(minutes=1)
    return None


def test_eta_by_segments_matches_minute_simulation_and_is_fast():
    """Heure de fin d'un planning à plages : même résultat qu'en simulant chaque minute, sans en payer
    le prix (calculée à chaque rafraîchissement de l'interface)."""
    import random
    import time as _t
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from any2s3.profiles.model import Schedule as M
    from any2s3.scheduler.windows import Schedule

    rnd = random.Random(7)
    days = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    for _ in range(60):
        wins = []
        for _ in range(rnd.randint(1, 4)):
            a, b = rnd.randint(0, 23), rnd.randint(0, 24)
            wins.append({"days": rnd.sample(days, rnd.randint(1, 7)), "from": f"{a:02d}:30",
                         "to": "24:00" if b == 24 else f"{b:02d}:00",
                         "rate": rnd.choice(["pause", "1MB/s", "20MB/s", "unlimited"])})
        sched = Schedule(M.model_validate({"timezone": "Europe/Paris", "windows": wins}), rnd.choice([None, 4e6]))
        now = datetime(2026, 12, rnd.randint(1, 28), rnd.randint(0, 23), rnd.randint(0, 59), 17,
                       tzinfo=ZoneInfo("Europe/Paris"))
        remaining, capacity = rnd.choice([10**8, 10**11, 10**13]), rnd.choice([1e6, 1e8])
        ref = _eta_minute_by_minute(sched, remaining, capacity, now)
        got = sched.eta(remaining, capacity, now)
        assert (ref is None) == (got is None), wins
        if ref:
            assert abs((ref - got).total_seconds()) < 1, wins

    sched.eta(10**15, 5e7)
    t0 = _t.perf_counter()
    for _ in range(200):
        sched.eta(10**15, 5e7)        # aucune fin dans les 60 jours : le pire cas
    assert (_t.perf_counter() - t0) / 200 < 0.005


def test_rate_limiter_low_rate_never_blocks_changes():
    """Débit très faible (« 20 » saisi sans unité = 20 o/s) : un envoi en attente ne doit ni occuper le
    processeur ni garder le verrou ; pause, reprise et changement de débit répondent tout de suite."""
    import threading
    import time as _t

    from any2s3.core.ratelimit import RateLimiter

    lim = RateLimiter(20.0)
    lim.consume(1)
    done = threading.Event()
    threads = [threading.Thread(target=lambda: (lim.consume(15_000), done.set()), daemon=True) for _ in range(4)]
    for th in threads:
        th.start()
    _t.sleep(0.5)
    cpu0, t0 = _t.process_time(), _t.monotonic()
    _t.sleep(1.0)
    assert _t.process_time() - cpu0 < 0.2, "les envois en attente occupent le processeur"
    for change in (0.0, 30.0, None):          # pause, autre débit, illimité
        t1 = _t.monotonic()
        lim.set_rate(change)
        assert _t.monotonic() - t1 < 0.2, f"set_rate({change}) bloqué"
    assert done.wait(2), "les envois en attente ne sont pas repartis en illimité"
    assert _t.monotonic() - t0 < 5


def test_rate_limiter_accuracy_and_pause_in_flight():
    import threading
    import time as _t

    from any2s3.core.ratelimit import RateLimiter

    lim = RateLimiter(2_000_000.0)
    lim.consume(1_000_000)                    # vide la réserve de départ
    t0 = _t.monotonic()
    ths = [threading.Thread(target=lim.consume, args=(1_000_000,)) for _ in range(4)]
    for th in ths:
        th.start()
    for th in ths:
        th.join()
    assert 1.6 < _t.monotonic() - t0 < 2.6   # 4 Mo à 2 Mo/s, tous fils confondus

    # pause pendant un envoi : il se termine au dernier débit, il ne reste pas bloqué
    res: dict = {}
    th = threading.Thread(target=lambda: res.setdefault("t", (lim.consume(1_000_000), _t.monotonic())[1]))
    t1 = _t.monotonic()
    th.start()
    _t.sleep(0.2)
    lim.set_rate(0.0)
    th.join(3)
    assert not th.is_alive() and res["t"] - t1 < 1.0
    assert lim.paused


def test_pause_never_speeds_up_uploads_in_progress():
    """Une pause pendant l'envoi d'une part : la part se termine au débit fixé, elle ne part pas à fond."""
    lim = RateLimiter(1 * MiB)
    data = b"x" * (2 * MiB)
    reader = ThrottledReader(lim, data=data)
    got = len(reader.read(64 * 1024))
    lim.set_rate(0)
    t0 = time.monotonic()
    while chunk := reader.read(-1):
        got += len(chunk)
    dt = time.monotonic() - t0
    assert got == len(data)
    assert 1.2 < dt < 3.5, dt
    # sans limite avant la pause : rien à respecter, l'envoi se termine tout de suite
    lim = RateLimiter(None)
    lim.set_rate(0)
    t0 = time.monotonic()
    assert len(ThrottledReader(lim, data=data).read(-1)) == len(data)
    assert time.monotonic() - t0 < 0.5
