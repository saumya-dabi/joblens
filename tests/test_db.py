import os
import sqlite3

import pytest

from joblens.db import available_migrations, connect, current_version, migrate

SQLITE_ONLY = pytest.mark.skipif(
    os.environ.get("JOBLENS_DB_DRIVER", "").lower() == "libsql",
    reason="SQLite file pragmas (WAL, busy_timeout)",
)


@SQLITE_ONLY
def test_wal_and_foreign_keys(tmp_path):
    conn = connect(tmp_path / "a.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_migrations_apply_once(tmp_path):
    conn = connect(tmp_path / "a.db")
    applied = migrate(conn)
    assert applied == [n for n, _, _ in available_migrations()]
    assert migrate(conn) == []
    assert current_version(conn) == applied[-1]


def test_fts5_tracks_inserts_updates_deletes(tmp_path):
    conn = connect(tmp_path / "a.db")
    migrate(conn)
    conn.execute(
        "INSERT INTO jobs(fingerprint, title, company_name, location_raw, description_text)"
        " VALUES ('fp1', 'Senior Product Manager', 'Fictional Corp', 'Bengaluru, India', 'Own the roadmap')"
    )
    hits = conn.execute("SELECT rowid FROM jobs_fts WHERE jobs_fts MATCH 'product manag*'").fetchall()
    assert len(hits) == 1
    conn.execute("UPDATE jobs SET title = 'Staff Data Engineer' WHERE fingerprint = 'fp1'")
    assert conn.execute("SELECT count(*) FROM jobs_fts WHERE jobs_fts MATCH 'product'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM jobs_fts WHERE jobs_fts MATCH 'engineer'").fetchone()[0] == 1
    conn.execute("DELETE FROM jobs")
    assert conn.execute("SELECT count(*) FROM jobs_fts WHERE jobs_fts MATCH 'engineer'").fetchone()[0] == 0


def test_job_sources_cascade(tmp_path):
    conn = connect(tmp_path / "a.db")
    migrate(conn)
    conn.execute("INSERT INTO sources(id, kind) VALUES ('greenhouse', 'ats')")
    conn.execute("INSERT INTO jobs(fingerprint, title, company_name) VALUES ('fp', 'X', 'Y')")
    conn.execute("INSERT INTO job_sources(job_id, source_id, external_id) VALUES (1, 'greenhouse', '123')")
    conn.execute("DELETE FROM jobs")
    assert conn.execute("SELECT count(*) FROM job_sources").fetchone()[0] == 0


def test_shared_connection_survives_concurrent_request_threads(tmp_path):
    """Prod 2026-11-04 10:01-10:51Z: five /jobs/{id} pages 500'd with `sqlite3.InterfaceError: bad parameter or other
    API misuse` while the launch traffic ran requests in parallel. Every sync route runs in Starlette's threadpool on
    the one shared `app.state.db` connection (check_same_thread=False); its prepared-statement cache hands the same
    cached statement for the same SQL text to two threads at once, so one thread re-binds or resets the other's
    statement mid-step: InterfaceError, IndexError, or worse, a row that belongs to the other request. The connection
    must not share prepared statements across threads."""
    import threading

    conn = connect(tmp_path / "a.db")
    conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t VALUES (?, ?)", [(i, f"row-{i}") for i in range(2000)])
    errors: list[str] = []

    def worker(k: int) -> None:
        for i in range(1500):
            want = (i * 7 + k) % 2000
            try:
                row = conn.execute("SELECT id, v FROM t WHERE id = ?", (want,)).fetchone()
                if row is None or row[0] != want or row[1] != f"row-{want}":
                    errors.append(f"wrong row for {want}: {tuple(row) if row else None}")
            except Exception as e:  # noqa: BLE001 - every failure kind is the finding
                errors.append(f"{type(e).__name__}: {e}")

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, (len(errors), errors[:3])


def test_readonly_connection_survives_concurrent_request_threads(tmp_path):
    """The request-path read connection (connect_readonly, HealthProbe and friends) is shared the same way."""
    import threading

    from joblens.db import connect_readonly

    w = connect(tmp_path / "b.db")
    w.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)")
    w.executemany("INSERT INTO t VALUES (?, ?)", [(i, f"row-{i}") for i in range(2000)])
    w.close()
    conn = connect_readonly(tmp_path / "b.db")
    errors: list[str] = []

    def worker(k: int) -> None:
        for i in range(1500):
            want = (i * 11 + k) % 2000
            try:
                row = conn.execute("SELECT id, v FROM t WHERE id = ?", (want,)).fetchone()
                if row is None or row[0] != want:
                    errors.append(f"wrong row for {want}")
            except Exception as e:  # noqa: BLE001
                errors.append(f"{type(e).__name__}: {e}")

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, (len(errors), errors[:3])


def test_concurrent_transactions_on_the_shared_connection_never_interleave(tmp_path):
    """Review F1 (2026-11-05): the API's request threads also WRITE through the one shared connection
    (tracker.save_job, profile and auth stores all use `with transaction(conn)`). Two threads interleaved BEGIN /
    COMMIT on it: "cannot start a transaction within a transaction", "cannot commit - no transaction is active", and
    one thread's ROLLBACK undoing another's write. Every transaction on one connection must run alone, and each
    thread's row must be the one it wrote."""
    import threading

    from joblens.db import transaction

    conn = connect(tmp_path / "w.db")
    conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, who TEXT NOT NULL)")
    errors: list[str] = []
    mine: dict[int, list[int]] = {k: [] for k in range(8)}

    def worker(k: int) -> None:
        for i in range(150):
            try:
                with transaction(conn):
                    conn.execute("INSERT INTO t(who) VALUES (?)", (f"w{k}-{i}",))
                    rid = conn.execute("SELECT id FROM t WHERE who = ?", (f"w{k}-{i}",)).fetchone()[0]
                mine[k].append(rid)
            except Exception as e:  # noqa: BLE001 - every failure kind is the finding
                errors.append(f"{type(e).__name__}: {e}")

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, (len(errors), sorted(set(errors))[:4])
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 8 * 150
    assert not conn.in_transaction


def test_a_failed_transaction_rolls_back_only_its_own_write(tmp_path):
    """One request's failure (its ROLLBACK) must not undo a write another request made at the same time."""
    import threading

    from joblens.db import transaction

    conn = connect(tmp_path / "r.db")
    conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, who TEXT NOT NULL)")
    barrier = threading.Barrier(2)

    def good() -> None:
        barrier.wait()
        for i in range(200):
            with transaction(conn):
                conn.execute("INSERT INTO t(who) VALUES (?)", (f"good-{i}",))

    def bad() -> None:
        barrier.wait()
        for i in range(200):
            try:
                with transaction(conn):
                    conn.execute("INSERT INTO t(who) VALUES (?)", (f"bad-{i}",))
                    raise ValueError("this request fails")
            except Exception:  # noqa: BLE001,S110 - the failure is the point
                pass

    a, b = threading.Thread(target=good), threading.Thread(target=bad)
    a.start()
    b.start()
    a.join()
    b.join()
    assert conn.execute("SELECT count(*) FROM t WHERE who LIKE 'good-%'").fetchone()[0] == 200
    assert conn.execute("SELECT count(*) FROM t WHERE who LIKE 'bad-%'").fetchone()[0] == 0


@pytest.mark.parametrize("style", ["execute", "cursor", "executemany"])
def test_a_plain_write_never_joins_another_threads_open_transaction(tmp_path, style):
    """Review R1 (2026-11-05): a plain autocommit write on the shared connection, made by one request while another
    request's transaction was open on it, joined that transaction and was rolled back with it (an un-save answered
    200 and was then lost; a guest's trial counter vanished). A plain write waits for the open transaction to end and
    then commits on its own."""
    import threading

    from joblens.db import transaction

    conn = connect(tmp_path / "p.db")
    conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, who TEXT NOT NULL)")
    opened, wrote = threading.Event(), threading.Event()

    def failing_request() -> None:
        try:
            with transaction(conn):
                conn.execute("INSERT INTO t(who) VALUES ('a')")
                opened.set()
                wrote.wait(0.5)  # the bug: b's write lands inside this transaction before it rolls back
                raise ValueError("this request fails")
        except ValueError:
            pass

    def plain_write() -> None:
        opened.wait(5)
        if style == "execute":
            conn.execute("INSERT INTO t(who) VALUES ('b')")
        elif style == "cursor":
            conn.cursor().execute("INSERT INTO t(who) VALUES ('b')")
        else:
            conn.executemany("INSERT INTO t(who) VALUES (?)", [("b",)])
        wrote.set()

    a, b = threading.Thread(target=failing_request), threading.Thread(target=plain_write)
    a.start()
    b.start()
    a.join(10)
    b.join(10)
    assert [r[0] for r in conn.execute("SELECT who FROM t ORDER BY id")] == ["b"]
    assert not conn.in_transaction


def test_closed_connections_are_freed(tmp_path):
    """Review R2 (2026-11-05): the transaction lock must not keep closed connections alive (a module-level registry
    did: one entry per resume upload or Gmail sync connection, never removed)."""
    import gc

    from joblens.db import transaction

    def live() -> int:
        gc.collect()
        return sum(1 for o in gc.get_objects() if isinstance(o, sqlite3.Connection))

    before = live()
    for i in range(40):
        c = connect(tmp_path / f"c{i}.db")
        with transaction(c):
            c.execute("CREATE TABLE IF NOT EXISTS t(x)")
        c.close()
        del c
    assert live() - before <= 1
