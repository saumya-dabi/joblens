"""Migration 0013 (Plan A, task A1): stable uids, last-seen stamps, fit reports owned by the user.

Fictional data only. A DB "at version 12" is built by the real runner with the newer migrations hidden, then
seeded, then migrated the way the live DB is at the next API restart.
"""

import re
import sqlite3

import pytest

from joblens import db
from joblens.db import connect, migrate

HEX32 = re.compile(r"[0-9a-f]{32}")
UID_TABLES = ("users", "profiles", "saved_jobs", "user_jobs", "fit_reports")
FAR = "2999-01-01T00:00:00Z"
# every fit_reports column 0012 created: the rebuild keeps them all, values unchanged
REPORT_COLS = (
    "id, session_id, profile_id, job_id, resume_source, title, company, source_url, jd_text, status, note,"
    " stage2_json, result_json, llm_keys_json, created_at, started_at, finished_at"
)


def _migrate_to(conn: sqlite3.Connection, version: int, monkeypatch) -> None:
    every = db.available_migrations()
    with monkeypatch.context() as m:
        m.setattr(db, "available_migrations", lambda: [mig for mig in every if mig[0] <= version])
        migrate(conn)
    assert db.current_version(conn) == version


def _fresh(tmp_path) -> sqlite3.Connection:
    conn = connect(tmp_path / "fresh.db")
    migrate(conn)
    return conn


def _llm_keys(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT key FROM llm_cache")}


def _indexes(conn: sqlite3.Connection, table: str) -> dict[tuple[str, ...], bool]:
    """Index columns -> unique, for every index on the table."""
    return {
        tuple(c["name"] for c in conn.execute(f"PRAGMA index_info('{ix['name']}')")): bool(ix["unique"])
        for ix in conn.execute(f"PRAGMA index_list('{table}')")
    }


@pytest.fixture
def v12(tmp_path, monkeypatch):
    """Version 12 with 3 users, 2 profiles, 2 saved jobs, 1 user job and 2 fit reports: one from a guest session,
    one from a signed-in session, each with an llm_cache key of its own."""
    conn = connect(tmp_path / "v12.db")
    _migrate_to(conn, 12, monkeypatch)
    for email in ("ana@example.test", "ben@example.test", "chi@example.test"):
        conn.execute("INSERT INTO users(email, display_name) VALUES (?, 'Fictional Person')", (email,))
    conn.execute(
        "INSERT INTO sessions(id, user_id, expires_at) VALUES ('guest', NULL, ?), ('ana', 1, ?)", (FAR, FAR)
    )
    conn.execute(
        "INSERT INTO jobs(fingerprint, title, company_name) VALUES ('fp1', 'Fictional PM', 'Fictional Corp'),"
        " ('fp2', 'Fictional Engineer', 'Fictional Corp')"
    )
    conn.execute(
        "INSERT INTO profiles(session_id, user_id, resume_sha256, profile_json, parser)"
        " VALUES ('guest', NULL, 'sha-g', '{}', 'rules'), ('ana', 1, 'sha-a', '{}', 'hybrid')"
    )
    conn.execute(
        "INSERT INTO saved_jobs(session_id, user_id, job_id) VALUES ('guest', NULL, 1), (NULL, 1, 2)"
    )
    conn.execute("INSERT INTO user_jobs(user_id, job_id, via, platform) VALUES (2, 1, 'paste', 'web')")
    conn.execute(
        "INSERT INTO llm_cache(key, model, response, kind) VALUES ('k-guest', 'm', '{}', 'profile'),"
        " ('k-ana', 'm', '{}', 'profile'), ('k-other', 'm', '{}', 'profile')"
    )
    conn.execute(
        f"INSERT INTO fit_reports({REPORT_COLS}) VALUES"
        " ('rep-guest', 'guest', NULL, 1, 'sample', 'Fictional PM', 'Fictional Corp', 'https://jobs.example.test/1',"
        " 'Own the fictional roadmap.', 'fallback', 'daily budget reached', '{\"score\": 61}', NULL, '[\"k-guest\"]',"
        " '2026-10-30T10:00:00Z', NULL, '2026-10-30T10:00:00Z'),"
        " ('rep-ana', 'ana', 2, 2, 'profile', 'Fictional Engineer', NULL, NULL, 'Pasted fictional JD.', 'done', NULL,"
        " '{\"score\": 74}', '{\"fit\": {\"score\": 70}}', '[\"k-ana\"]', '2026-10-31T08:00:00Z',"
        " '2026-10-31T08:00:01Z', '2026-10-31T08:00:09Z')"
    )
    yield conn
    conn.close()


def test_fresh_db_has_continuity_columns(tmp_path):
    conn = _fresh(tmp_path)
    users = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
    assert {"uid", "last_seen_at", "prev_seen_at"} <= users
    for table in UID_TABLES:
        assert _indexes(conn, table).get(("uid",)) is True, f"{table}.uid has no unique index"
    reports = {r["name"]: r for r in conn.execute("PRAGMA table_info(fit_reports)")}
    assert "user_id" in reports and reports["session_id"]["notnull"] == 0
    fks = {
        r["from"]: (r["table"], r["on_delete"]) for r in conn.execute("PRAGMA foreign_key_list(fit_reports)")
    }
    assert fks == {
        "session_id": ("sessions", "SET NULL"),
        "user_id": ("users", "CASCADE"),
        "profile_id": ("profiles", "CASCADE"),
        "job_id": ("jobs", "SET NULL"),
    }
    # the new lookup index, plus 0012's three, recreated by the rebuild
    assert {("user_id", "job_id"), ("session_id", "created_at"), ("profile_id",), ("job_id",)} <= set(
        _indexes(conn, "fit_reports")
    )


def test_existing_rows_get_unique_uids(v12):
    migrate(v12)
    counts = {}
    for table in UID_TABLES:
        uids = [r[0] for r in v12.execute(f"SELECT uid FROM {table}")]
        assert all(isinstance(u, str) and HEX32.fullmatch(u) for u in uids), (table, uids)
        assert len(set(uids)) == len(uids), table
        counts[table] = len(uids)
    # users: the 3 seeded plus 0008's sentinel (id 0)
    assert counts == {"users": 4, "profiles": 2, "saved_jobs": 2, "user_jobs": 1, "fit_reports": 2}


def test_fit_reports_rebuilt_without_losing_rows_or_trigger(v12):
    before = [tuple(r) for r in v12.execute(f"SELECT {REPORT_COLS} FROM fit_reports ORDER BY id")]
    migrate(v12)
    assert {"uid", "user_id"} <= {r["name"] for r in v12.execute("PRAGMA table_info(fit_reports)")}
    after = [tuple(r) for r in v12.execute(f"SELECT {REPORT_COLS} FROM fit_reports ORDER BY id")]
    assert after == before and len(after) == 2
    triggers = {r[0] for r in v12.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    assert "fit_reports_drop_llm_cache" in triggers
    v12.execute("DELETE FROM fit_reports WHERE id = 'rep-ana'")
    assert _llm_keys(v12) == {"k-guest", "k-other"}


def test_reports_from_signed_in_sessions_become_the_users(v12):
    migrate(v12)
    owners = dict(v12.execute("SELECT id, user_id FROM fit_reports").fetchall())
    assert owners == {"rep-guest": None, "rep-ana": 1}


def test_new_rows_get_uids(tmp_path):
    conn = _fresh(tmp_path)
    uid = conn.execute("INSERT INTO users(email) VALUES ('dee@example.test')").lastrowid
    conn.execute("INSERT INTO sessions(id, user_id, expires_at) VALUES ('s', ?, ?)", (uid, FAR))
    conn.execute(
        "INSERT INTO jobs(fingerprint, title, company_name) VALUES ('fp', 'Fictional PM', 'Fictional Corp')"
    )
    conn.execute(
        "INSERT INTO profiles(session_id, user_id, resume_sha256, profile_json, parser) VALUES ('s', ?, 'h', '{}', 'rules')",
        (uid,),
    )
    conn.execute("INSERT INTO saved_jobs(user_id, job_id) VALUES (?, 1)", (uid,))
    conn.execute("INSERT INTO user_jobs(user_id, job_id, via) VALUES (?, 1, 'extension')", (uid,))
    conn.execute(
        "INSERT INTO fit_reports(id, session_id, user_id, resume_source, jd_text, status)"
        " VALUES ('r', 's', ?, 'sample', 'Fictional JD.', 'queued')",
        (uid,),
    )
    for table in UID_TABLES:
        new = conn.execute(f"SELECT uid FROM {table} ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        assert isinstance(new, str) and HEX32.fullmatch(new), (table, new)
    # a uid given on insert is kept (a restore re-creates rows under their old uids), and stays unique
    given = "ab" * 16
    conn.execute("INSERT INTO users(email, uid) VALUES ('eve@example.test', ?)", (given,))
    assert conn.execute("SELECT uid FROM users WHERE email = 'eve@example.test'").fetchone()[0] == given
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO users(email, uid) VALUES ('fay@example.test', ?)", (given,))


def test_fit_report_needs_session_or_user(tmp_path):
    conn = _fresh(tmp_path)
    conn.execute("INSERT INTO users(id, email) VALUES (1, 'ana@example.test')")
    conn.execute("INSERT INTO sessions(id, expires_at) VALUES ('g', ?)", (FAR,))
    sql = (
        "INSERT INTO fit_reports(id, session_id, user_id, resume_source, jd_text, status)"
        " VALUES (?, ?, ?, 'sample', 'Fictional JD.', 'queued')"
    )
    conn.execute(sql, ("by-session", "g", None))
    conn.execute(sql, ("by-user", None, 1))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql, ("by-nobody", None, None))


def test_session_end_drops_guest_reports_and_keeps_user_reports(tmp_path):
    """Guest reports still go with their session (24 h purge, delete-my-data, sign-in upgrade); a signed-in
    user's report only loses the session link (sign-out, expiry) and goes with the user."""
    conn = _fresh(tmp_path)
    conn.execute("INSERT INTO users(id, email) VALUES (1, 'ana@example.test')")
    conn.execute(
        "INSERT INTO sessions(id, user_id, expires_at) VALUES ('g', NULL, ?), ('s', 1, ?)", (FAR, FAR)
    )
    conn.execute(
        "INSERT INTO llm_cache(key, model, response, kind) VALUES ('k-g', 'm', '{}', 'profile'),"
        " ('k-s', 'm', '{}', 'profile')"
    )
    sql = (
        "INSERT INTO fit_reports(id, session_id, user_id, resume_source, jd_text, status, llm_keys_json)"
        " VALUES (?, ?, ?, 'sample', 'Fictional JD.', 'done', ?)"
    )
    conn.execute(sql, ("guest-rep", "g", None, '["k-g"]'))
    conn.execute(sql, ("user-rep", "s", 1, '["k-s"]'))
    conn.execute("DELETE FROM sessions WHERE id = 'g'")
    conn.execute("DELETE FROM sessions WHERE id = 's'")
    rows = [tuple(r) for r in conn.execute("SELECT id, session_id, user_id FROM fit_reports")]
    assert rows == [("user-rep", None, 1)]
    assert _llm_keys(conn) == {"k-s"}
    conn.execute("DELETE FROM users WHERE id = 1")
    assert conn.execute("SELECT COUNT(*) FROM fit_reports").fetchone()[0] == 0
    assert _llm_keys(conn) == set()
