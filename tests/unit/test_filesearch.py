"""Recherche et tri des fichiers : comparés à une référence simple, avec et sans index, sur des données tirées au sort."""

from __future__ import annotations

import random
import sqlite3
import time

import pytest

from any2s3.core import filesearch as fs
from any2s3.core import journal as J
from any2s3.core import searchindex as si

STATUSES = (J.DONE, J.SKIPPED, J.FAILED, J.PENDING, J.EXCLUDED)


def fill(j, n, seed=1, start=0):
    r = random.Random(seed)
    words = ["facture", "Rapport", "photo", "été", "100%_brut", "a'b\"c", "données", "scan"]
    rows = []
    for i in range(start, start + n):
        st = r.choices(STATUSES, (60, 15, 1, 20, 4))[0]
        path = f"{r.choice(['compta', 'rh', 'compta-2', 'RH/paie'])}/{r.choice(words)}-{i:06d}.{r.choice(['pdf', 'JPG'])}".encode()
        if i % 97 == 0:
            path += b"\xff\xe9"            # nom qui n'est pas de l'UTF-8
        fin = 1000.0 + r.randrange(0, 500) if st in fs.FINISHED else None   # beaucoup d'égalités
        rows.append((path, r.randrange(0, 50), 1, "k", st, 1, 0.0, fin, fin))
    j._db.execute("BEGIN")
    j._db.executemany("INSERT INTO files(relpath,size,mtime_ns,key,status,scan_id,updated,started,finished)"
                      " VALUES(?,?,?,?,?,?,?,?,?)", rows)
    j._db.execute("COMMIT")


def reference(j, q):
    """Même réponse, calculée bêtement."""
    out = []
    for i, p, size, st, fin in j._db.execute("SELECT id, relpath, size, status, finished FROM files"):
        if q.statuses and st not in q.statuses:
            continue
        if q.folder and not p.startswith(q.folder + b"/"):
            continue
        if (q.since is not None and (fin is None or fin < q.since)) or (q.until is not None and (fin is None or fin > q.until)):
            continue
        low = bytes(c + 32 if 65 <= c <= 90 else c for c in p)
        want = bytes(c + 32 if 65 <= c <= 90 else c for c in q.text.encode())
        if want not in low:
            continue
        out.append((i, size, fin, p))
    down = q.order in ("recent", "size")
    return [r[0] for r in sorted(out, key=fs._KEY[q.order], reverse=down)]


@pytest.fixture(params=["parcours", "selection", "tri", "index", "index-tri", "ancien"])
def journal(request, tmp_path, monkeypatch):
    j = J.Journal(tmp_path / "journal.db")
    if request.param == "ancien":      # suivi d'une version antérieure, pas encore converti
        for t in ("totals_ins", "totals_upd", "totals_del"):
            j._db.execute(f"DROP TRIGGER {t}")
        for x in ("TABLE totals", "INDEX files_recent", "INDEX files_size"):
            j._db.execute(f"DROP {x}")
        j.features = j._features()
        assert j.needs_upgrade
    # chaque méthode est forcée tour à tour : sur si peu de fichiers, le parcours répondrait toujours en premier
    monkeypatch.setattr(fs, "SELECT_MAX", 10**6 if request.param in ("selection", "index") else 20)
    if request.param != "parcours":
        monkeypatch.setattr(fs, "QUICK", None)
        monkeypatch.setattr(fs, "SECOND", None)
    fill(j, 4000)
    if request.param.startswith("index"):
        if not si.supported():
            pytest.skip("SQLite sans trigram")
        assert si.build(j.path) == "ready"
        fill(j, 500, seed=2, start=4000)          # inscrits après la construction de l'index
        assert si.progress(j.path)[1] == 4000
    yield j
    j.close()


def test_same_answer_as_reference(journal):
    r = random.Random(7)
    texts = ["", "", "facture", "RAPPORT", "0012", "é", "été", "%", "100%_", "a'b\"c", "introuvable", "-000123", "compta/ph", "pd", "\\"]
    for k in range(400):
        q = fs.Query(statuses=r.choice([None, (J.DONE, J.SKIPPED), (J.FAILED,), (J.PENDING, J.IN_PROGRESS), (J.EXCLUDED, J.VANISHED), (J.DONE,)]),
                     text=r.choice(texts), folder=r.choice([b"", b"", b"compta", b"RH", b"RH/paie", b"rien"]),
                     order=r.choice(fs.ORDERS), limit=r.choice([1, 7, 100]))
        if r.random() < 0.3:
            q.since = 1000.0 + r.randrange(0, 400)
        if r.random() < 0.3:
            q.until = 1100.0 + r.randrange(0, 400)
        want = reference(journal, q)
        res = fs.search(journal, q, budget=None if k % 2 else 30)
        assert [x["id"] for x in res.rows] == want[:q.limit], q
        assert res.more == (len(want) > q.limit) and not res.partial, q
        assert res.found in (None, len(want)), q


def test_pages_follow_each_other_without_gap_or_repeat(journal):
    for order in fs.ORDERS:
        for text, folder in (("", b""), ("facture", b""), ("", b"compta")):
            q = fs.Query(text=text, folder=folder, order=order, limit=333)
            want, got = reference(journal, q), []
            while True:
                res = fs.search(journal, q)
                got += [x["id"] for x in res.rows]
                if not res.more:
                    break
                q.after = got[-1]
            assert got == want, (order, text, folder)


def test_time_limit_is_reported_not_hidden(tmp_path):
    j = J.Journal(tmp_path / "journal.db")
    fill(j, 60_000)
    res = fs.search(j, fs.Query(text="zz", order="size"), budget=0.0)
    assert res.partial and res.found is None
    # la limite de temps ne reste pas accrochée au suivi, partagé avec la copie
    assert sum(n for n, _ in j.counts().values()) == 60_000
    j.close()


def test_totals_stay_exact_whatever_happens(tmp_path):
    p = tmp_path / "journal.db"
    j = J.Journal(p)

    def same():
        real = {s: (n, b) for s, n, b in j._db.execute("SELECT status, COUNT(*), SUM(size) FROM files GROUP BY status")}
        assert j.counts() == real
        ro = J.Journal(p, readonly=True)
        assert ro.counts() == real
        ro.close()

    ent = [(f"f{i}".encode(), i, 1, 0o644, 0, 0, f"k{i}", J.PENDING if i % 9 else J.EXCLUDED, None) for i in range(300)]
    j.upsert_scanned(1, ent)
    same()
    for i in range(1, 200):
        j.set_status(i, (J.DONE, J.SKIPPED, J.FAILED, J.IN_PROGRESS)[i % 4])
    same()
    j.upsert_scanned(2, [(e[0], e[1] + (i % 5 == 0), *e[2:]) for i, e in enumerate(ent[:250])])   # tailles changées
    same()
    j.mark_unseen(2)
    same()
    j.reset_failed()
    same()
    with pytest.raises(sqlite3.Error):
        j.upsert_scanned(3, [ent[0], (None,) * 9])          # lot refusé : tout est annulé, totaux compris
    same()
    j.close()


def test_upgrade_can_be_interrupted_and_resumed(tmp_path, monkeypatch):
    monkeypatch.setattr(J, "SMALL", -1)      # pas de conversion automatique à l'ouverture
    p = tmp_path / "journal.db"
    j = J.Journal(p)
    assert j.needs_upgrade
    fill(j, 30_000)
    before = j.counts()
    assert j.upgrade(lambda: True) is False and j.needs_upgrade
    assert j.counts() == before
    assert j.upgrade() is True and not j.needs_upgrade and j.counts() == before
    assert not j._db.execute("SELECT 1 FROM sqlite_master WHERE name='files_finished'").fetchone()
    j.close()


@pytest.mark.skipif(not si.supported(), reason="SQLite sans trigram")
def test_index_follows_the_right_journal(tmp_path, monkeypatch):
    p = tmp_path / "journal.db"
    j = J.Journal(p)
    fill(j, 45_000)
    # interrompue après un lot, puis reprise
    assert si.build(p, pause=lambda s: True) == "stopped" and si.progress(p)[1] == si.BATCH
    assert si.build(p) == "ready" and si.progress(p) == (j.get_meta("journal_id"), 45_000)
    si.check(p)
    assert si.progress(p)[1] == 45_000
    j.close()
    # suivi réinitialisé : l'ancien index n'est ni utilisé ni gardé
    for s in ("", "-wal", "-shm"):
        (tmp_path / f"journal.db{s}").unlink(missing_ok=True)
    j = J.Journal(p)
    fill(j, 50_000, seed=3)
    q = fs.Query(text="000123", limit=1000)
    assert [x["id"] for x in fs.search(j, q).rows] == reference(j, q)
    si.check(p)
    assert si.progress(p) == (None, 0)
    # disque presque plein : on ne construit pas
    monkeypatch.setattr(si, "MARGIN", 1 << 60)
    assert si.build(p) == "disk"
    j.close()


def test_iter_files_is_complete_and_ordered(tmp_path):
    j = J.Journal(tmp_path / "journal.db")
    fill(j, 1000)
    assert [f.id for f in j.iter_files(batch=77)] == list(range(1, 1001))
    want = [i for i, in j._db.execute("SELECT id FROM files WHERE status IN ('failed','excluded') ORDER BY id")]
    assert [f.id for f in j.iter_files((J.FAILED, J.EXCLUDED), batch=7)] == want
    t0 = time.monotonic()
    assert not list(j.iter_files((J.VANISHED,))) and time.monotonic() - t0 < 1
    j.close()
