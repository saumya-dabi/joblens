"""QA-05: /healthz must answer quickly while other requests hold or wait on the database.

The live API stalled for minutes; one link in the chain was /healthz running a full COUNT on the app's single shared
sqlite connection, so it queued behind any other request thread busy on that connection (for instance a write
waiting up to 30 s for ingest's write lock). These tests pin the probe to its own read-only connection and a
cached open-job count.
"""

from __future__ import annotations

import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.db import connect_readonly
from joblens.health import HealthProbe, HealthUnavailable
from joblens.main import create_app


@pytest.fixture
def app_db(tmp_path):
    settings = Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_DB_PATH=tmp_path / "t.db")
    app = create_app(settings)
    with TestClient(app) as client:
        yield app, client, tmp_path / "t.db"


def _insert_job(conn: sqlite3.Connection, fp: str) -> None:
    conn.execute(
        "INSERT INTO jobs(fingerprint, title, company_name) VALUES (?, 'Fictional Analyst', 'Fictional Corp')",
        (fp,),
    )


def test_healthz_fast_while_another_connection_holds_the_write_lock(app_db):
    app, client, path = app_db
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    _insert_job(other, "fp-lock")
    try:
        t = time.perf_counter()
        r = client.get("/healthz")
        elapsed = time.perf_counter() - t
    finally:
        other.execute("ROLLBACK")
        other.close()
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert elapsed < 1.0, f"/healthz took {elapsed:.2f} s behind another connection's write lock"


def test_healthz_does_not_queue_behind_a_write_waiting_on_the_shared_connection(app_db):
    """A request thread whose write waits for the lock (busy handler) holds the shared connection's mutex for the
    whole wait. /healthz used that connection, so it waited too (30 s in production)."""
    app, client, path = app_db
    shared: sqlite3.Connection = app.state.db
    shared.execute("PRAGMA busy_timeout=4000")
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    started = threading.Event()

    def blocked_write() -> None:
        started.set()
        try:
            shared.execute("BEGIN IMMEDIATE")  # waits up to 4 s for `other`
            shared.execute("ROLLBACK")
        except sqlite3.OperationalError:
            pass

    th = threading.Thread(target=blocked_write)
    th.start()
    started.wait()
    time.sleep(0.3)  # let the write enter its busy wait
    try:
        t = time.perf_counter()
        r = client.get("/healthz")
        elapsed = time.perf_counter() - t
    finally:
        other.execute("ROLLBACK")
        other.close()
        th.join()
        shared.execute("PRAGMA busy_timeout=30000")
    assert r.status_code == 200
    assert elapsed < 1.0, f"/healthz took {elapsed:.2f} s queued behind a write on the shared connection"


def test_concurrent_probes_answer_from_cache_instead_of_serialising(app_db):
    app, client, _ = app_db
    assert client.get("/healthz").status_code == 200  # fills the cache
    probe: HealthProbe = app.state.health
    probe._lock.acquire()  # a probe stuck in a slow query
    try:
        t = time.perf_counter()
        results = []
        threads = [threading.Thread(target=lambda: results.append(client.get("/healthz"))) for _ in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        elapsed = time.perf_counter() - t
    finally:
        probe._lock.release()
    assert [r.status_code for r in results] == [200] * 8
    assert elapsed < 2.0


def test_open_jobs_count_is_cached_then_refreshed(app_db):
    app, client, _ = app_db
    assert client.get("/healthz").json()["open_jobs"] == 0
    _insert_job(app.state.db, "fp-1")
    assert client.get("/healthz").json()["open_jobs"] == 0  # cached for count_ttl_s
    app.state.health.count_ttl_s = 0
    body = client.get("/healthz").json()
    assert body["open_jobs"] == 1 and body["schema"] >= 1


def test_probe_fails_when_the_database_stops_answering_and_cache_is_stale(tmp_path):
    from joblens.db import connect, migrate

    migrate(connect(tmp_path / "p.db"))
    probe = HealthProbe(tmp_path / "p.db", lock_wait_s=0.2, stale_ok_s=0)
    probe.check()
    probe._lock.acquire()
    try:
        with pytest.raises(HealthUnavailable):
            probe.check()
    finally:
        probe._lock.release()
        probe.close()


def test_healthz_returns_503_when_probe_times_out(app_db):
    app, client, _ = app_db
    probe: HealthProbe = app.state.health
    probe.lock_wait_s, probe.stale_ok_s = 0.2, 0
    probe._lock.acquire()
    try:
        r = client.get("/healthz")
    finally:
        probe._lock.release()
    assert r.status_code == 503 and r.json()["status"] == "error"


def test_connect_readonly_reads_without_waiting_for_writers_and_cannot_write(tmp_path):
    from joblens.db import connect, migrate

    w = connect(tmp_path / "r.db")
    migrate(w)
    w.execute("BEGIN IMMEDIATE")
    _insert_job(w, "fp-w")
    try:
        ro = connect_readonly(tmp_path / "r.db")
        t = time.perf_counter()
        assert ro.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0  # snapshot before the open write
        assert time.perf_counter() - t < 0.5
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("DELETE FROM jobs")
    finally:
        w.execute("ROLLBACK")
    ro.close()
