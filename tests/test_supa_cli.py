"""`joblens supa backfill [--reset]`, `push-once`, `verify` CLI output (audit SA-13, SA-15 b). FakeRemote only."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from joblens import cli
from joblens.config import get_settings
from joblens.db import connect, migrate
from joblens.supa import canary, crypto
from joblens.supa.remote import FakeRemote

SYNTHETIC_SECRET = "y" * 40
SYNTHETIC_URL = "postgresql://postgres.ref:[YOUR-PASSWORD]@aws-0.pooler.supabase.com:5432/postgres"
TABLES = ("users", "identities", "identity_unlinks", "profiles", "saved_jobs", "user_jobs", "fit_reports")


class CliFakeRemote(FakeRemote):
    def close(self) -> None:
        return None


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)  # cli._load_supa_env never reads the real ~/.hermes/.env
    db = tmp_path / "cli.db"
    monkeypatch.setenv("JOBLENS_DB_PATH", str(db))
    monkeypatch.setenv("JOBLENS_SECRET_KEY", SYNTHETIC_SECRET)
    monkeypatch.setenv("SUPABASE_DB_URL", SYNTHETIC_URL)
    monkeypatch.setenv("SUPABASE_SYNC_PASSWORD", "sync-pw-synthetic-123")
    remote = CliFakeRemote()
    get_settings.cache_clear()
    box = crypto.box(get_settings())
    assert box is not None
    canary.seal_canary(
        remote, box
    )  # as `joblens supa migrate` does; push-once refuses without it (AF3 fix round 1)
    get_settings.cache_clear()
    import joblens.supa.pg as pg

    monkeypatch.setattr(pg, "PgRemote", lambda *a, **k: remote)
    conn = connect(db)
    migrate(conn)
    conn.close()
    return {"db": db, "remote": remote}


def _seed(db: Path) -> None:
    conn = connect(db)
    cur = conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('cli@example.test', 'CLI');")
    uid = cur.lastrowid
    cur.execute("INSERT INTO identities (provider, subject, user_id) VALUES ('google', 'g-cli', ?);", (uid,))
    cur.execute(
        "INSERT INTO profiles (user_id, resume_sha256, profile_json, parser) VALUES (?, 'sha', '{}', 'rules');",
        (uid,),
    )
    cur.execute("INSERT INTO jobs (fingerprint, title, company_name) VALUES ('fp-cli', 'Eng', 'Co');")
    cur.execute("INSERT INTO saved_jobs (user_id, job_id) VALUES (?, ?);", (uid, cur.lastrowid))
    conn.close()


def _run(capsys, *args: str) -> tuple[int, dict, str]:
    rc = cli.main(["supa", *args])
    out, err = capsys.readouterr()
    return rc, json.loads(out) if out.strip() else {}, err


def _count(db: Path, sql: str) -> int:
    conn = connect(db)
    try:
        return int(conn.execute(sql).fetchone()[0])
    finally:
        conn.close()


def test_verify_always_prints_per_table_counts(env, capsys):
    _seed(env["db"])
    rc, out, _ = _run(capsys, "push-once")
    assert rc == 0 and out["pending"] == 0 and out["pushed"] == 4

    rc, out, _ = _run(capsys, "verify")
    assert rc == 0
    assert out["status"] == "ok" and out["tables_verified"] == 7
    expected = {"users": 1, "identities": 1, "identity_unlinks": 0, "profiles": 1, "saved_jobs": 1}
    assert out["tables"] == {t: {"local": expected.get(t, 0), "remote": expected.get(t, 0)} for t in TABLES}

    env["remote"].tables["saved_jobs"].clear()
    rc, out, _ = _run(capsys, "verify")
    assert rc == 1
    assert out["status"] == "mismatch"
    assert out["tables"]["saved_jobs"] == {"local": 1, "remote": 0}
    assert out["tables"]["users"] == {"local": 1, "remote": 1}
    assert list(out["discrepancies"]) == ["saved_jobs"]


def test_backfill_reset_empties_only_the_outbox_then_backfills(env, capsys):
    _seed(env["db"])  # 4 trigger rows queued
    conn = connect(env["db"])
    conn.execute("INSERT INTO sync_outbox (tbl, key, op) VALUES ('users', 'stale-uid', 'delete');")
    conn.execute(
        "INSERT INTO sync_dead (id, tbl, key, op, queued_at, attempts) VALUES (999, 'users', 'x', 'upsert', 'q', 5);"
    )
    old = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    conn.execute("INSERT INTO sync_state (k, v) VALUES ('worker_seen_at', ?), ('last_ok_at', ?);", (old, old))
    conn.close()

    rc, out, _ = _run(capsys, "backfill", "--reset")
    assert rc == 0
    assert out == {"reset": 5, "enqueued": 4}
    conn = connect(env["db"])
    assert sorted(r[0] for r in conn.execute("SELECT tbl FROM sync_outbox;")) == sorted(
        ["users", "identities", "profiles", "saved_jobs"]
    )
    assert conn.execute("SELECT count(*) FROM sync_dead;").fetchone()[0] == 1  # nothing else touched
    assert dict(conn.execute("SELECT k, v FROM sync_state;").fetchall()) == {
        "worker_seen_at": old,
        "last_ok_at": old,
    }
    conn.close()

    rc, out, _ = _run(capsys, "backfill")  # plain backfill keeps its output
    assert (rc, out) == (0, {"enqueued": 4})


@pytest.mark.parametrize("key", ["worker_seen_at", "last_ok_at", "last_heartbeat_at", "last_error_at"])
def test_backfill_reset_refuses_while_the_worker_is_running(env, capsys, key):
    _seed(env["db"])
    fresh = (datetime.now(UTC) - timedelta(seconds=30)).isoformat()
    conn = connect(env["db"])
    conn.execute("INSERT INTO sync_state (k, v) VALUES (?, ?);", (key, fresh))
    conn.close()
    before = _count(env["db"], "SELECT count(*) FROM sync_outbox;")

    rc, out, err = _run(capsys, "backfill", "--reset")
    assert rc == 2
    assert out == {}
    assert "joblens-supa" in err and "stop" in err
    assert _count(env["db"], "SELECT count(*) FROM sync_outbox;") == before


def test_backfill_reset_is_one_transaction(env, monkeypatch):
    """If the backfill half fails, the reset is rolled back: the outbox is never left empty."""
    from joblens.supa import verify

    _seed(env["db"])
    before = _count(env["db"], "SELECT count(*) FROM sync_outbox;")

    def boom(_conn):
        raise RuntimeError("disk full")

    monkeypatch.setattr(verify, "_enqueue_all", boom)
    conn = connect(env["db"])
    with pytest.raises(RuntimeError):
        verify.reset_and_backfill(conn)
    conn.close()
    assert _count(env["db"], "SELECT count(*) FROM sync_outbox;") == before


def test_requeue_dead_cli_moves_dead_rows_back(env, capsys):
    """Review AF2 Important 2: `joblens supa requeue-dead` moves every sync_dead row (deletes included) back to the
    outbox in one transaction and prints {"requeued": n}."""
    conn = connect(env["db"])
    conn.execute("DELETE FROM sync_outbox;")
    conn.execute(
        "INSERT INTO sync_dead (id, tbl, key, op, queued_at, attempts, last_error) VALUES"
        " (7, 'users', 'gone-uid', 'delete', '2026-11-01T00:00:00Z', 5, 'RemoteError'),"
        " (9, 'profiles', 'p-uid', 'upsert', '2026-11-01T00:00:01Z', 5, 'RemoteError');"
    )
    conn.commit()
    conn.close()
    rc, out, _ = _run(capsys, "requeue-dead")
    assert (rc, out) == (0, {"requeued": 2})
    conn = connect(env["db"])
    rows = [tuple(r) for r in conn.execute("SELECT tbl, key, op, queued_at FROM sync_outbox ORDER BY id;")]
    # every dead row comes back as an upsert (AF3 item 7): push turns it into a remote delete if the row is gone
    assert rows == [
        ("users", "gone-uid", "upsert", "2026-11-01T00:00:00Z"),
        ("profiles", "p-uid", "upsert", "2026-11-01T00:00:01Z"),
    ]
    assert conn.execute("SELECT count(*) FROM sync_dead;").fetchone()[0] == 0
    conn.close()
    rc, out, _ = _run(capsys, "requeue-dead")
    assert (rc, out) == (0, {"requeued": 0})


# --- AF3 item 7 (AF2 re-review Minors) ---


def test_requeued_old_delete_never_wipes_a_row_recreated_since(env, capsys):
    """A dead-lettered identity delete is requeued after the identity was linked again locally: the push sends the
    current row (an upsert), so the remote keeps the identity instead of losing it to the old delete."""
    _seed(env["db"])
    rc, _, _ = _run(capsys, "push-once")
    assert rc == 0 and ("google", "g-cli") in env["remote"].tables["identities"]
    conn = connect(env["db"])
    conn.execute(
        "INSERT INTO sync_dead (id, tbl, key, op, queued_at, attempts, last_error)"
        " VALUES (3, 'identities', 'google|g-cli', 'delete', '2026-11-01T00:00:00Z', 5, 'RemoteError');"
    )
    conn.commit()
    conn.close()

    rc, out, _ = _run(capsys, "requeue-dead")
    assert (rc, out) == (0, {"requeued": 1})
    rc, out, _ = _run(capsys, "push-once")
    assert rc == 0 and out["deleted"] == 0
    assert ("google", "g-cli") in env["remote"].tables[
        "identities"
    ]  # still there: the identity exists locally


def test_requeued_delete_of_a_gone_row_still_deletes_remotely(env, capsys):
    _seed(env["db"])
    _run(capsys, "push-once")
    conn = connect(env["db"])
    uid = conn.execute("SELECT uid FROM users WHERE id > 0;").fetchone()[0]
    conn.execute("DELETE FROM sync_outbox;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("DELETE FROM identities;")
    conn.execute("DELETE FROM saved_jobs;")
    conn.execute("DELETE FROM profiles;")
    conn.execute("DELETE FROM users WHERE id > 0;")
    conn.execute("DELETE FROM sync_outbox;")  # the delete never got through: it sits in sync_dead
    conn.execute(
        "INSERT INTO sync_dead (id, tbl, key, op, queued_at, attempts) VALUES (1, 'users', ?, 'delete', 'q', 5);",
        (uid,),
    )
    conn.commit()
    conn.close()
    _run(capsys, "requeue-dead")
    rc, out, _ = _run(capsys, "push-once")
    assert rc == 0 and out["deleted"] == 1
    assert env["remote"].tables["users"] == {} and env["remote"].tables["profiles"] == {}


def test_backfill_reset_window_covers_the_workers_longest_backoff(env, capsys):
    """The worker writes worker_seen_at once per loop, and a loop can sleep MAX_BACKOFF_S: a 120 s window would let
    --reset run while a backing-off worker is alive."""
    from joblens.supa import verify, worker

    assert max(120.0, worker.MAX_BACKOFF_S + 60.0) == verify.WORKER_ACTIVE_WINDOW_S
    _seed(env["db"])
    mid_backoff = (datetime.now(UTC) - timedelta(seconds=worker.MAX_BACKOFF_S - 10)).isoformat()
    conn = connect(env["db"])
    conn.execute("INSERT INTO sync_state (k, v) VALUES ('worker_seen_at', ?);", (mid_backoff,))
    conn.close()
    before = _count(env["db"], "SELECT count(*) FROM sync_outbox;")
    rc, out, err = _run(capsys, "backfill", "--reset")
    assert rc == 2 and out == {} and "joblens-supa" in err
    assert _count(env["db"], "SELECT count(*) FROM sync_outbox;") == before


def test_restore_drill_on_a_fresh_scratch_db_then_verify_is_ok(env, tmp_path, monkeypatch, capsys):
    """Runbook step 6 (audit §6 C.6): `JOBLENS_DB_PATH=/tmp/jl-drill.db joblens supa restore --all` on a file that does
    not exist yet must create the schema, import every remote user, and `supa verify` on it must say ok."""
    _seed(env["db"])
    rc, out, _ = _run(capsys, "push-once")
    assert rc == 0 and out["pending"] == 0

    drill = tmp_path / "drill" / "jl-drill.db"
    assert not drill.exists()
    monkeypatch.setenv("JOBLENS_DB_PATH", str(drill))
    get_settings.cache_clear()
    rc, out, err = _run(capsys, "restore", "--all")
    assert rc == 0, err
    assert out["users"] == 1 and out["orphans"]["count"] == 0
    assert _count(drill, "SELECT COUNT(*) FROM users WHERE id > 0") == 1

    rc, out, err = _run(capsys, "verify")
    assert rc == 0, (out, err)
    assert out["status"] == "ok"
    assert out["tables"]["users"] == {"local": 1, "remote": 1}


def test_verify_on_a_fresh_db_reports_counts_instead_of_crashing(env, tmp_path, monkeypatch, capsys):
    fresh = tmp_path / "fresh.db"
    monkeypatch.setenv("JOBLENS_DB_PATH", str(fresh))
    get_settings.cache_clear()
    rc, out, err = _run(capsys, "verify")
    assert rc == 0, err
    assert out["status"] == "ok" and out["tables"]["users"] == {"local": 0, "remote": 0}
