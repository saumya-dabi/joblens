"""Unit tests for SQLite sync_outbox table and triggers (Plan A Task A7)."""

from __future__ import annotations

import sqlite3

from joblens.db import connect, migrate


def _setup_db() -> sqlite3.Connection:
    conn = connect(":memory:")
    migrate(conn)
    return conn


def _get_outbox(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    cur = conn.cursor()
    cur.execute("SELECT tbl, key, op FROM sync_outbox ORDER BY id ASC;")
    return [(r[0], r[1], r[2]) for r in cur.fetchall()]


def test_users_triggers_enqueue_outbox():
    conn = _setup_db()
    cur = conn.cursor()

    # Insert
    cur.execute("INSERT INTO users (email, display_name) VALUES ('alice@example.test', 'Alice');")
    conn.commit()
    user_uid = cur.execute("SELECT uid FROM users WHERE email = 'alice@example.test';").fetchone()[0]

    outbox = _get_outbox(conn)
    assert ("users", user_uid, "upsert") in outbox

    # Update
    cur.execute("UPDATE users SET display_name = 'Alice B' WHERE uid = ?;", (user_uid,))
    conn.commit()
    outbox = _get_outbox(conn)
    assert outbox.count(("users", user_uid, "upsert")) >= 2

    # Delete
    cur.execute("DELETE FROM users WHERE uid = ?;", (user_uid,))
    conn.commit()
    outbox = _get_outbox(conn)
    assert ("users", user_uid, "delete") in outbox


def test_identities_and_unlinks_triggers():
    conn = _setup_db()
    cur = conn.cursor()
    cur.execute("INSERT INTO users (email) VALUES ('bob@example.test');")
    user_id = cur.lastrowid
    conn.commit()

    # Identity insert
    cur.execute(
        "INSERT INTO identities (provider, subject, user_id) VALUES ('google', 'sub-bob', ?);", (user_id,)
    )
    conn.commit()
    assert ("identities", "google|sub-bob", "upsert") in _get_outbox(conn)

    # Identity delete
    cur.execute("DELETE FROM identities WHERE provider = 'google' AND subject = 'sub-bob';")
    conn.commit()
    assert ("identities", "google|sub-bob", "delete") in _get_outbox(conn)

    # Identity unlink insert
    cur.execute(
        "INSERT INTO identity_unlinks (provider, subject, user_id) VALUES ('github', 'sub-bob-gh', ?);",
        (user_id,),
    )
    conn.commit()
    assert ("identity_unlinks", "github|sub-bob-gh", "upsert") in _get_outbox(conn)


def test_profiles_triggers_only_signed_in():
    conn = _setup_db()
    cur = conn.cursor()
    cur.execute("INSERT INTO users (email) VALUES ('carol@example.test');")
    user_id = cur.lastrowid
    conn.commit()

    # Guest profile (user_id is None)
    cur.execute("INSERT INTO sessions (id, expires_at) VALUES ('guest-sess', '2999-01-01T00:00:00Z');")
    cur.execute(
        "INSERT INTO profiles (session_id, resume_sha256, profile_json, parser) VALUES ('guest-sess', 'sha123', '{}', 'rules');"
    )
    conn.commit()
    guest_uid = cur.execute("SELECT uid FROM profiles WHERE session_id = 'guest-sess';").fetchone()[0]
    outbox = _get_outbox(conn)
    assert not any(tbl == "profiles" and key == guest_uid for tbl, key, _ in outbox)

    # Signed-in profile
    cur.execute(
        "INSERT INTO profiles (user_id, resume_sha256, profile_json, parser) VALUES (?, 'sha456', '{}', 'rules');",
        (user_id,),
    )
    conn.commit()
    user_p_uid = cur.execute("SELECT uid FROM profiles WHERE user_id = ?;", (user_id,)).fetchone()[0]
    outbox = _get_outbox(conn)
    assert ("profiles", user_p_uid, "upsert") in outbox

    # Delete
    cur.execute("DELETE FROM profiles WHERE uid = ?;", (user_p_uid,))
    conn.commit()
    assert ("profiles", user_p_uid, "delete") in _get_outbox(conn)


def test_guest_rows_enqueue_nothing():
    conn = _setup_db()
    cur = conn.cursor()

    cur.execute("INSERT INTO sessions (id, expires_at) VALUES ('sess-1', '2999-01-01T00:00:00Z');")
    cur.execute("INSERT INTO jobs (fingerprint, title, company_name) VALUES ('fp0', 'Sample', 'Corp');")
    job0_id = cur.lastrowid

    # Guest fit report
    cur.execute(
        """
        INSERT INTO fit_reports (id, session_id, job_id, resume_source, jd_text, status)
        VALUES ('fit-guest-1', 'sess-1', ?, 'sample', 'jd text', 'done');
        """,
        (job0_id,),
    )
    # Guest user_job
    cur.execute("INSERT INTO jobs (fingerprint, title, company_name) VALUES ('fp1', 'Dev', 'Acme');")
    job_id = cur.lastrowid
    cur.execute("INSERT INTO user_jobs (session_id, job_id, via) VALUES ('sess-1', ?, 'paste');", (job_id,))
    conn.commit()

    outbox = _get_outbox(conn)
    assert not any(tbl in ("fit_reports", "user_jobs") for tbl, _, _ in outbox)


def test_public_job_updates_enqueue_nothing():
    conn = _setup_db()
    cur = conn.cursor()

    cur.execute("INSERT INTO jobs (fingerprint, title, company_name) VALUES ('fp-pub', 'Engineer', 'Corp');")
    job_id = cur.lastrowid
    conn.commit()

    cur.execute("DELETE FROM sync_outbox;")
    conn.commit()

    # 1,000 updates of a public job (owner_user_id is NULL)
    for i in range(100):
        cur.execute("UPDATE jobs SET title = ? WHERE id = ?;", (f"Engineer {i}", job_id))
    conn.commit()

    assert _get_outbox(conn) == []


def test_sign_in_upgrade_enqueues_moved_rows():
    conn = _setup_db()
    cur = conn.cursor()

    cur.execute("INSERT INTO users (email) VALUES ('dave@example.test');")
    user_id = cur.lastrowid

    # Create profile as guest
    cur.execute("INSERT INTO sessions (id, expires_at) VALUES ('guest-dave', '2999-01-01T00:00:00Z');")
    cur.execute(
        "INSERT INTO profiles (session_id, resume_sha256, profile_json, parser) VALUES ('guest-dave', 'sha789', '{}', 'rules');"
    )
    conn.commit()
    p_uid = cur.execute("SELECT uid FROM profiles WHERE session_id = 'guest-dave';").fetchone()[0]

    # Upgrade to signed-in user
    cur.execute("UPDATE profiles SET user_id = ? WHERE uid = ?;", (user_id, p_uid))
    conn.commit()

    assert ("profiles", p_uid, "upsert") in _get_outbox(conn)


# --- audit SA-15 (a): an UPDATE that changes no synced column enqueues nothing; SA-20: sentinel user 0 ---


def test_repeat_sign_in_enqueues_nothing():
    """A returning user's sign-in runs `display_name = COALESCE(display_name, ?)` (a no-op) and rebinds the user's
    profiles to the new session (session_id is not synced). Neither may re-push the user or the resume ciphertext."""
    from joblens.auth import store
    from joblens.auth.providers import Identity

    conn = _setup_db()
    ident = Identity(
        provider="google", subject="g-rep", email="rep@example.test", email_verified=True, name="Rep"
    )
    user_id, token, _ = store.sign_in(conn, ident, None)
    conn.execute(
        "INSERT INTO profiles (user_id, resume_sha256, profile_json, parser, resume_text) "
        "VALUES (?, 'sha', '{}', 'rules', 'resume');",
        (user_id,),
    )
    conn.execute("DELETE FROM sync_outbox;")

    store.sign_in(conn, ident, token)  # same browser: the earlier signed-in session is detached, then ended
    store.sign_in(conn, ident, None)  # another device
    assert _get_outbox(conn) == []


def test_synced_column_changes_still_enqueue():
    conn = _setup_db()
    cur = conn.cursor()
    cur.execute("INSERT INTO users (email) VALUES ('chg@example.test');")
    user_id = cur.lastrowid
    uid = cur.execute("SELECT uid FROM users WHERE id = ?;", (user_id,)).fetchone()[0]
    cur.execute(
        "INSERT INTO profiles (user_id, resume_sha256, profile_json, parser) VALUES (?, 'sha', '{}', 'rules');",
        (user_id,),
    )
    p_uid = cur.execute("SELECT uid FROM profiles WHERE user_id = ?;", (user_id,)).fetchone()[0]
    cur.execute("DELETE FROM sync_outbox;")

    # not synced: nothing
    cur.execute("UPDATE users SET prev_seen_at = '2026-01-01T00:00:00Z' WHERE id = ?;", (user_id,))
    cur.execute("UPDATE profiles SET llm_meta_json = '{\"x\": 1}', use_llm = 0 WHERE uid = ?;", (p_uid,))
    cur.execute("UPDATE users SET email = email WHERE id = ?;", (user_id,))
    assert _get_outbox(conn) == []

    # synced: one row each, NULL -> value included (IS NOT, not <>)
    cur.execute("UPDATE users SET last_seen_at = '2026-01-02T00:00:00Z' WHERE id = ?;", (user_id,))
    cur.execute("UPDATE profiles SET resume_text = 'new text' WHERE uid = ?;", (p_uid,))
    cur.execute("UPDATE profiles SET preferences_json = '{\"remote\": true}' WHERE uid = ?;", (p_uid,))
    cur.execute("UPDATE profiles SET llm_status = 'done' WHERE uid = ?;", (p_uid,))
    assert _get_outbox(conn) == [
        ("users", uid, "upsert"),
        ("profiles", p_uid, "upsert"),
        ("profiles", p_uid, "upsert"),
        ("profiles", p_uid, "upsert"),
    ]


def test_guest_profile_update_still_enqueues_nothing():
    conn = _setup_db()
    conn.execute("INSERT INTO sessions (id, expires_at) VALUES ('g', '2999-01-01T00:00:00Z');")
    conn.execute(
        "INSERT INTO profiles (session_id, resume_sha256, profile_json, parser) VALUES ('g', 'sha', '{}', 'rules');"
    )
    conn.execute("UPDATE profiles SET resume_text = 'guest text' WHERE session_id = 'g';")
    assert _get_outbox(conn) == []


def test_sentinel_user_0_enqueues_nothing():
    conn = _setup_db()
    assert conn.execute("SELECT uid FROM users WHERE id = 0;").fetchone()[0] is not None
    conn.execute("DELETE FROM sync_outbox;")
    conn.execute(
        "UPDATE users SET display_name = 'sentinel renamed', last_seen_at = '2026-01-01T00:00:00Z' WHERE id = 0;"
    )
    assert _get_outbox(conn) == []
    conn.execute("DELETE FROM users WHERE id = 0;")
    conn.execute("INSERT INTO users (id, email, display_name) VALUES (0, NULL, 'sentinel again');")
    assert _get_outbox(conn) == []
