"""Unit tests for Supabase sync worker and health integration (Plan A Task A8)."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.db import connect, migrate
from joblens.health import HealthProbe
from joblens.main import create_app
from joblens.supa import canary, crypto, worker
from joblens.supa.remote import FakeRemote, RemoteError

SYNTHETIC_SECRET = "x" * 32
SYNTHETIC_URL = "postgresql://postgres.ref:[YOUR-PASSWORD]@aws-0.pooler.supabase.com:5432/postgres"
SYNTHETIC_SYNC_PW = "sync_secret_pw"


@pytest.fixture(autouse=True)
def _fake_home(tmp_path, monkeypatch) -> Path:
    """The supa CLI reads ~/.hermes/.env (cli._load_supa_env): point Path.home at an empty temp dir (audit SA-17)."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    return home


@pytest.fixture
def box() -> Fernet:
    return Fernet(Fernet.generate_key())


@pytest.fixture
def sync_settings(tmp_path) -> Settings:
    return Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / "t.db",
        JOBLENS_SECRET_KEY=SYNTHETIC_SECRET,
        SUPABASE_DB_URL=SYNTHETIC_URL,
        SUPABASE_SYNC_PASSWORD=SYNTHETIC_SYNC_PW,
    )


def _sealed(remote: FakeRemote) -> FakeRemote:
    """The key canary as `joblens supa migrate` writes it: the worker refuses to start without one (AF3 fix round 1)."""
    box = crypto.box(
        Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_SECRET_KEY=SYNTHETIC_SECRET)
    )
    assert box is not None
    canary.seal_canary(remote, box)
    return remote


def test_worker_refuses_without_secret(tmp_path):
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / "t.db",
        JOBLENS_SECRET_KEY=None,
        SUPABASE_DB_URL=SYNTHETIC_URL,
        SUPABASE_SYNC_PASSWORD=SYNTHETIC_SYNC_PW,
    )
    stop = threading.Event()
    ret = worker.run(settings, stop)
    assert ret == 2


def test_worker_refuses_without_sync_dsn(tmp_path):
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / "t.db",
        JOBLENS_SECRET_KEY=SYNTHETIC_SECRET,
        SUPABASE_DB_URL=None,
    )
    stop = threading.Event()
    ret = worker.run(settings, stop)
    assert ret == 2


def test_worker_backoff_calculation():
    assert worker.calc_backoff(1) == 5.0
    assert worker.calc_backoff(2) == 10.0
    assert worker.calc_backoff(3) == 20.0
    assert worker.calc_backoff(4) == 40.0
    assert worker.calc_backoff(5) == 80.0
    assert worker.calc_backoff(6) == 160.0
    assert worker.calc_backoff(7) == 300.0
    assert worker.calc_backoff(8) == 300.0


def test_worker_runs_push_and_records_ok_state(sync_settings):
    conn = connect(sync_settings.db_path)
    migrate(conn)
    conn.execute("INSERT INTO users (email, display_name) VALUES ('alice@example.test', 'Alice');")
    conn.commit()
    conn.close()

    remote = _sealed(FakeRemote())

    class StopAfterOne(threading.Event):
        def wait(self, timeout=None):
            self.set()
            return True

    stop = StopAfterOne()
    ret = worker.run(sync_settings, stop, remote_factory=lambda: remote)
    assert ret == 0

    assert len(remote.tables["users"]) == 1

    conn = connect(sync_settings.db_path)
    cur = conn.cursor()
    cur.execute("SELECT k, v FROM sync_state;")
    state = dict(cur.fetchall())
    conn.close()

    assert "last_ok_at" in state
    assert state["consecutive_errors"] == "0"


def test_worker_cadence_pending_vs_idle(sync_settings):
    conn = connect(sync_settings.db_path)
    migrate(conn)
    # Add multiple items
    conn.execute("INSERT INTO users (email, display_name) VALUES ('u1@test.com', 'U1');")
    conn.execute("INSERT INTO users (email, display_name) VALUES ('u2@test.com', 'U2');")
    conn.commit()
    conn.close()

    remote = _sealed(FakeRemote())
    timeouts: list[float | None] = []

    class RecordTimeout(threading.Event):
        def wait(self, timeout=None):
            timeouts.append(timeout)
            if len(timeouts) >= 2:
                self.set()
                return True
            return False

    stop = RecordTimeout()
    # Batch size 1 so first run has pending > 0, second run finishes remaining pending = 0
    worker.run(sync_settings, stop, remote_factory=lambda: remote, batch=1)
    assert len(timeouts) >= 2
    assert timeouts[0] == 3.0  # while pending > 0
    assert timeouts[1] == 15.0  # idle / pending == 0


def test_worker_backoff_on_error(sync_settings):
    conn = connect(sync_settings.db_path)
    migrate(conn)
    conn.execute("INSERT INTO users (email, display_name) VALUES ('err@test.com', 'Err');")
    conn.commit()
    conn.close()

    remote = _sealed(FakeRemote())
    remote.fail_with = RemoteError("network timeout")

    timeouts: list[float | None] = []

    class RecordErrorTimeouts(threading.Event):
        def wait(self, timeout=None):
            timeouts.append(timeout)
            if len(timeouts) >= 3:
                self.set()
                return True
            return False

    stop = RecordErrorTimeouts()
    worker.run(sync_settings, stop, remote_factory=lambda: remote)

    assert timeouts == [5.0, 10.0, 20.0]

    conn = connect(sync_settings.db_path)
    cur = conn.cursor()
    cur.execute("SELECT k, v FROM sync_state;")
    state = dict(cur.fetchall())
    conn.close()

    assert state["last_error"] == "RemoteError"
    assert "last_error_at" in state
    assert state["consecutive_errors"] == "3"


def test_worker_heartbeat_cadence(sync_settings):
    conn = connect(sync_settings.db_path)
    migrate(conn)
    conn.close()

    remote = _sealed(FakeRemote())
    fake_time = [1000.0]

    def current_time() -> float:
        return fake_time[0]

    heartbeat_calls: list[float] = []
    original_hb = remote.heartbeat

    def tracked_hb():
        heartbeat_calls.append(fake_time[0])
        original_hb()

    remote.heartbeat = tracked_hb

    class AdvanceClockEvent(threading.Event):
        def wait(self, timeout=None):
            if len(heartbeat_calls) == 1:
                # Advance clock by 6 hours (21600s)
                fake_time[0] += 21600.0
            elif len(heartbeat_calls) >= 2:
                self.set()
                return True
            return False

    stop = AdvanceClockEvent()
    worker.run(sync_settings, stop, remote_factory=lambda: remote, time_fn=current_time)

    assert len(heartbeat_calls) == 2
    assert heartbeat_calls[0] == 1000.0
    assert heartbeat_calls[1] == 22600.0


def test_health_block_shape_disabled(tmp_path):
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / "t.db",
        JOBLENS_SECRET_KEY=None,
    )
    conn = connect(settings.db_path)
    migrate(conn)
    conn.close()

    probe = HealthProbe(settings.db_path, settings=settings)
    snap = probe.check()
    # Contract (audit SA-12): `enabled` = sync is actually running, `configured` = box + DSN present, `restore` =
    # JOBLENS_SUPA_RESTORE. The outbox keys keep their meaning.
    assert snap.supa == {
        "enabled": False,
        "configured": False,
        "restore": False,
        "pending": 0,
        "oldest_age_s": None,
        "last_ok_at": None,
        "dead": 0,  # dead-lettered sync ops (audit SA-6)
        "conflicts": 0,  # identity conflicts recorded in sync_conflicts (audit SA-9)
    }
    probe.close()


def test_health_block_shape_enabled(sync_settings):
    conn = connect(sync_settings.db_path)
    migrate(conn)

    # Insert outbox item and state
    two_min_ago = (datetime.now(UTC) - timedelta(seconds=120)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        "INSERT INTO sync_outbox (tbl, key, op, queued_at) VALUES ('users', 'test-uid', 'upsert', ?);",
        (two_min_ago,),
    )
    five_min_ago = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()  # the worker's format
    conn.execute("INSERT INTO sync_state (k, v) VALUES ('last_ok_at', ?);", (five_min_ago,))
    conn.commit()
    conn.close()

    probe = HealthProbe(sync_settings.db_path, settings=sync_settings)
    snap = probe.check()
    assert snap.supa["enabled"] is True
    assert snap.supa["configured"] is True
    assert snap.supa["restore"] is False
    assert snap.supa["pending"] == 1
    assert snap.supa["oldest_age_s"] is not None
    assert 115 <= snap.supa["oldest_age_s"] <= 130
    assert snap.supa["last_ok_at"] == five_min_ago
    probe.close()


def _probe_supa(settings: Settings, last_ok_at: str | None) -> dict:
    conn = connect(settings.db_path)
    migrate(conn)
    if last_ok_at is not None:
        conn.execute("INSERT INTO sync_state (k, v) VALUES ('last_ok_at', ?);", (last_ok_at,))
    conn.close()
    probe = HealthProbe(settings.db_path, settings=settings)
    try:
        return probe.check().supa
    finally:
        probe.close()


def test_health_configured_but_never_synced_is_not_enabled(sync_settings):
    """Audit SA-12: env vars present (EC2's shared env file) no longer read as "sync on"."""
    supa = _probe_supa(sync_settings, None)
    assert (supa["enabled"], supa["configured"], supa["restore"]) == (False, True, False)


def test_health_stale_last_ok_is_not_enabled(sync_settings):
    """`enabled` needs a worker success in the last 30 minutes; an old one means the worker stopped."""
    stale = (datetime.now(UTC) - timedelta(minutes=31)).isoformat()
    supa = _probe_supa(sync_settings, stale)
    assert (supa["enabled"], supa["configured"], supa["last_ok_at"]) == (False, True, stale)
    fresh = (datetime.now(UTC) - timedelta(minutes=29)).strftime("%Y-%m-%dT%H:%M:%SZ")
    sync_settings2 = sync_settings.model_copy(update={"db_path": sync_settings.db_path.with_name("t2.db")})
    assert _probe_supa(sync_settings2, fresh)["enabled"] is True


def test_health_recent_ok_without_config_is_not_enabled(tmp_path):
    """A leftover last_ok_at on a box whose worker config was removed is not "running"."""
    settings = Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_DB_PATH=tmp_path / "t.db")
    supa = _probe_supa(settings, datetime.now(UTC).isoformat())
    assert (supa["enabled"], supa["configured"]) == (False, False)


def test_health_reports_restore_flag(tmp_path):
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / "t.db",
        JOBLENS_SECRET_KEY=SYNTHETIC_SECRET,
        SUPABASE_DB_URL=SYNTHETIC_URL,
        SUPABASE_SYNC_PASSWORD=SYNTHETIC_SYNC_PW,
        JOBLENS_SUPA_RESTORE="1",
    )
    assert _probe_supa(settings, None)["restore"] is True


def test_healthz_endpoint_includes_supa(sync_settings):
    with TestClient(create_app(sync_settings)) as client:
        r = client.get("/healthz")
        assert r.status_code == 200
        data = r.json()
        assert data["supa"] == {
            "enabled": False,  # configured, but the worker has never reported success
            "configured": True,
            "restore": False,
            "pending": 0,
            "oldest_age_s": None,
            "last_ok_at": None,
            "dead": 0,
            "conflicts": 0,
        }
        for secret in (SYNTHETIC_SYNC_PW, SYNTHETIC_SECRET, "pooler.supabase.com", "postgres"):
            assert secret not in r.text


def test_cli_supa_subcommands(tmp_path, monkeypatch, capsys):
    from joblens import cli

    db_path = tmp_path / "cli.db"
    conn = connect(db_path)
    migrate(conn)
    conn.execute("INSERT INTO users (email, display_name) VALUES ('cli@example.test', 'CLI');")
    conn.commit()
    conn.close()

    monkeypatch.setenv("JOBLENS_DB_PATH", str(db_path))
    monkeypatch.setenv("JOBLENS_SECRET_KEY", "")
    assert Path.home().is_relative_to(tmp_path)  # cli._load_supa_env never reads the real ~/.hermes/.env

    # backfill works without Supabase secret (only local SQLite)
    ret_backfill = cli.main(["supa", "backfill"])
    assert ret_backfill == 0
    out = capsys.readouterr().out
    assert '"enqueued": 1' in out

    # run refuses without secret
    assert cli.main(["supa", "run"]) == 2

    # push-once refuses without secret
    assert cli.main(["supa", "push-once"]) == 2

    # verify refuses without secret
    assert cli.main(["supa", "verify"]) == 2


# --- audit SA-10: heartbeat decoupled from push; SA-14: honest last_ok_at ---


def _state(settings: Settings) -> dict[str, str]:
    conn = connect(settings.db_path)
    try:
        return {r[0]: r[1] for r in conn.execute("SELECT k, v FROM sync_state;")}
    finally:
        conn.close()


def test_failing_heartbeat_never_blocks_push(sync_settings):
    conn = connect(sync_settings.db_path)
    migrate(conn)
    for i in range(3):
        conn.execute("INSERT INTO users (email, display_name) VALUES (?, 'U');", (f"hb{i}@example.test",))
    conn.commit()
    conn.close()

    remote = _sealed(FakeRemote())
    hb_calls: list[int] = []

    def broken_heartbeat() -> None:
        hb_calls.append(1)
        raise RemoteError("heartbeat upsert: InsufficientPrivilege")

    remote.heartbeat = broken_heartbeat  # type: ignore[method-assign]

    class StopAfter(threading.Event):
        n = 0

        def wait(self, timeout=None):
            self.n += 1
            if self.n >= 5:
                self.set()
                return True
            return False

    worker.run(sync_settings, StopAfter(), remote_factory=lambda: remote, batch=1, time_fn=lambda: 1000.0)
    assert len(remote.tables["users"]) == 3  # the outbox drained although every heartbeat failed
    conn = connect(sync_settings.db_path)
    assert conn.execute("SELECT count(*) FROM sync_outbox;").fetchone()[0] == 0
    conn.close()
    assert len(hb_calls) == 1  # its own schedule: a failed heartbeat is not retried on every loop
    state = _state(sync_settings)
    assert state["consecutive_errors"] == "0"  # push errors only
    assert state["last_heartbeat_error"] == "RemoteError"


def test_failed_heartbeat_retries_on_its_own_interval(sync_settings):
    conn = connect(sync_settings.db_path)
    migrate(conn)
    conn.close()
    remote = _sealed(FakeRemote())
    clock = [1000.0]
    hb_at: list[float] = []

    def flaky() -> None:
        hb_at.append(clock[0])
        raise RemoteError("x")

    remote.heartbeat = flaky  # type: ignore[method-assign]

    class Tick(threading.Event):
        n = 0

        def wait(self, timeout=None):
            self.n += 1
            clock[0] += 60.0
            if self.n >= 12:
                self.set()
                return True
            return False

    worker.run(sync_settings, Tick(), remote_factory=lambda: remote, time_fn=lambda: clock[0])
    # 12 loops 60 s apart (720 s): attempts at start, +300 s, +600 s; never once per loop
    assert hb_at == [1000.0 + i * worker.HEARTBEAT_RETRY_S for i in range(3)]


def test_idle_loops_with_unreachable_remote_leave_last_ok_at_unchanged(sync_settings):
    conn = connect(sync_settings.db_path)
    migrate(conn)
    conn.close()
    remote = _sealed(FakeRemote())
    seen: list[str | None] = []

    class GoDark(threading.Event):
        n = 0

        def wait(self, timeout=None):
            self.n += 1
            seen.append(_state(sync_settings).get("last_ok_at"))
            remote.fail_with = RemoteError("connect failed: OperationalError")  # Supabase gone after loop 1
            if self.n >= 4:
                self.set()
                return True
            return False

    worker.run(sync_settings, GoDark(), remote_factory=lambda: remote, time_fn=lambda: 1000.0)
    assert seen[0] is not None  # loop 1: the heartbeat reached Supabase
    assert seen == [seen[0]] * 4  # idle loops (empty outbox, no heartbeat due) are not "ok"
    assert _state(sync_settings)["last_ok_at"] == seen[0]


def test_idle_loop_without_heartbeat_sets_no_last_ok_at(sync_settings):
    """A worker that never reached Supabase (heartbeat failing, nothing to push) never reports ok."""
    conn = connect(sync_settings.db_path)
    migrate(conn)
    conn.close()
    remote = _sealed(FakeRemote())
    remote.fail_with = RemoteError("connect failed: OperationalError")

    class Three(threading.Event):
        n = 0

        def wait(self, timeout=None):
            self.n += 1
            if self.n >= 3:
                self.set()
                return True
            return False

    worker.run(sync_settings, Three(), remote_factory=lambda: remote, time_fn=lambda: 1000.0)
    state = _state(sync_settings)
    assert "last_ok_at" not in state
    assert "worker_seen_at" in state  # liveness is recorded separately (backfill --reset refuses on it)


# --- review AF2 Important 2: failed ops back the worker off, so N=5 attempts take minutes, not ~15 s ---


def test_systemic_row_error_backs_off_before_each_counted_attempt(sync_settings):
    """A reachable Supabase that rejects every users row (schema drift: UndefinedColumn). Each pass with a failed op
    backs off on the push-error schedule, so the 5 attempts that dead-letter a row need 5 backoff steps
    (5 + 10 + 20 + 40 s before the 5th attempt, 80 s after it) instead of 5 x 3 s."""
    conn = connect(sync_settings.db_path)
    migrate(conn)
    conn.execute("INSERT INTO users (email, display_name) VALUES ('drift@example.test', 'D');")
    conn.commit()
    conn.close()

    class DriftRemote(FakeRemote):
        def upsert(self, table: str, row: dict) -> None:
            if table == "users":
                raise RemoteError("users upsert: UndefinedColumn")
            super().upsert(table, row)  # the heartbeat still works: Supabase is reachable

    remote = _sealed(DriftRemote())
    waits: list[float | None] = []

    class UntilDead(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            c = connect(sync_settings.db_path)
            dead = c.execute("SELECT count(*) FROM sync_dead;").fetchone()[0]
            c.close()
            if dead or len(waits) >= 20:
                self.set()
                return True
            return False

    worker.run(sync_settings, UntilDead(), remote_factory=lambda: remote, time_fn=lambda: 1000.0)
    assert waits == [5.0, 10.0, 20.0, 40.0, 80.0]
    state = _state(sync_settings)
    assert (state["last_error"], state["consecutive_errors"]) == ("SyncOpFailed", "5")
