"""Unit tests for Supabase sync push runner (Plan A Task A7)."""

from __future__ import annotations

import sqlite3

import pytest
from cryptography.fernet import Fernet

from joblens.db import connect, migrate
from joblens.supa import crypto
from joblens.supa.push import push_once
from joblens.supa.remote import FakeRemote, RemoteError


@pytest.fixture
def box() -> Fernet:
    return Fernet(Fernet.generate_key())


@pytest.fixture
def local_conn() -> sqlite3.Connection:
    conn = connect(":memory:")
    migrate(conn)
    return conn


@pytest.fixture
def remote() -> FakeRemote:
    return FakeRemote()


def test_create_update_delete(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    # 1. Create user
    cur.execute("INSERT INTO users (email, display_name) VALUES ('alice@example.test', 'Alice');")
    local_conn.commit()
    user_uid = cur.execute("SELECT uid FROM users WHERE email = 'alice@example.test';").fetchone()[0]

    res = push_once(local_conn, remote, box)
    assert res["pushed"] == 1
    assert res["deleted"] == 0
    assert res["pending"] == 0
    assert remote.tables["users"][(user_uid,)]["email"] == "alice@example.test"
    assert remote.tables["users"][(user_uid,)]["display_name"] == "Alice"

    # 2. Update user
    cur.execute("UPDATE users SET display_name = 'Alice Smith' WHERE uid = ?;", (user_uid,))
    local_conn.commit()

    res = push_once(local_conn, remote, box)
    assert res["pushed"] == 1
    assert res["deleted"] == 0
    assert res["pending"] == 0
    assert remote.tables["users"][(user_uid,)]["display_name"] == "Alice Smith"

    # 3. Delete user
    cur.execute("DELETE FROM users WHERE uid = ?;", (user_uid,))
    local_conn.commit()

    res = push_once(local_conn, remote, box)
    assert res["pushed"] == 0
    assert res["deleted"] == 1
    assert res["pending"] == 0
    assert (user_uid,) not in remote.tables["users"]


def test_coalesces_repeated_updates(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('bob@example.test', 'Bob');")
    local_conn.commit()
    user_uid = cur.execute("SELECT uid FROM users WHERE email = 'bob@example.test';").fetchone()[0]

    # Multiple updates in same batch
    for name in ["Bob 1", "Bob 2", "Bob Final"]:
        cur.execute("UPDATE users SET display_name = ? WHERE uid = ?;", (name, user_uid))
    local_conn.commit()

    cur.execute("SELECT count(*) FROM sync_outbox;")
    assert cur.fetchone()[0] >= 4  # 1 insert + 3 updates

    res = push_once(local_conn, remote, box)
    # Coalesced down to 1 upsert
    assert res["pushed"] == 1
    assert res["pending"] == 0
    assert remote.tables["users"][(user_uid,)]["display_name"] == "Bob Final"


def test_delete_after_update_does_not_resurrect(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('charlie@example.test', 'Charlie');")
    local_conn.commit()
    user_uid = cur.execute("SELECT uid FROM users WHERE email = 'charlie@example.test';").fetchone()[0]

    # Push user first
    push_once(local_conn, remote, box)
    assert (user_uid,) in remote.tables["users"]

    # In single batch: update, then delete
    cur.execute("UPDATE users SET display_name = 'Charlie Updated' WHERE uid = ?;", (user_uid,))
    cur.execute("DELETE FROM users WHERE uid = ?;", (user_uid,))
    local_conn.commit()

    res = push_once(local_conn, remote, box)
    assert res["deleted"] == 1
    assert (user_uid,) not in remote.tables["users"]


def test_user_delete_removes_everything_remote(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('dave@example.test', 'Dave');")
    user_id = cur.lastrowid

    cur.execute(
        "INSERT INTO identities (provider, subject, user_id) VALUES ('google', 'sub-dave', ?);", (user_id,)
    )
    cur.execute(
        "INSERT INTO profiles (user_id, resume_sha256, profile_json, parser) VALUES (?, 'sha-dave', '{}', 'rules');",
        (user_id,),
    )
    local_conn.commit()

    # Push all rows
    res = push_once(local_conn, remote, box)
    assert res["pushed"] == 3
    assert len(remote.tables["users"]) == 1
    assert len(remote.tables["identities"]) == 1
    assert len(remote.tables["profiles"]) == 1

    # Now delete user in SQLite
    cur.execute("DELETE FROM users WHERE id = ?;", (user_id,))
    local_conn.commit()

    push_once(local_conn, remote, box)
    assert len(remote.tables["users"]) == 0
    assert len(remote.tables["identities"]) == 0
    assert len(remote.tables["profiles"]) == 0


def test_remote_error_keeps_outbox(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('eve@example.test', 'Eve');")
    local_conn.commit()

    remote.fail_with = RemoteError("database connection lost")

    with pytest.raises(RemoteError):
        push_once(local_conn, remote, box)

    # Outbox rows must NOT be deleted
    cur.execute("SELECT count(*) FROM sync_outbox;")
    assert cur.fetchone()[0] == 1


def test_rows_added_during_push_stay_queued(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    # Batch limit 1 to simulate partial drain while new rows are added
    cur.execute("INSERT INTO users (email, display_name) VALUES ('frank@example.test', 'Frank');")
    cur.execute("INSERT INTO users (email, display_name) VALUES ('grace@example.test', 'Grace');")
    local_conn.commit()

    res = push_once(local_conn, remote, box, batch=1)
    assert res["pushed"] == 1
    assert res["pending"] == 1

    # Second row remains queued
    cur.execute("SELECT tbl, op FROM sync_outbox;")
    assert [(r[0], r[1]) for r in cur.fetchall()] == [("users", "upsert")]


def test_sealed_fields_not_plaintext(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('heidi@example.test', 'Heidi');")
    user_id = cur.lastrowid

    secret_profile = '{"skills": ["secret_quantum_ai", "top_secret_patent"]}'
    cur.execute(
        """
        INSERT INTO profiles (user_id, resume_sha256, profile_json, parser, resume_text)
        VALUES (?, 'sha-heidi', ?, 'rules', 'Secret resume text content');
        """,
        (user_id, secret_profile),
    )
    local_conn.commit()

    push_once(local_conn, remote, box)

    remote_profile = next(iter(remote.tables["profiles"].values()))
    enc_payload = remote_profile["enc"]
    assert "secret_quantum_ai" not in enc_payload
    assert "Secret resume text" not in enc_payload

    # Decrypt with crypto box verifies round-trip
    decrypted = crypto.unseal(box, enc_payload)
    assert "secret_quantum_ai" in decrypted["profile_json"]
    assert decrypted["resume_text"] == "Secret resume text content"


def test_large_unicode_text_round_trips(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    cur = local_conn.cursor()
    cur.execute("INSERT INTO users (email, display_name) VALUES ('ivan@example.test', 'Ivan');")
    user_id = cur.lastrowid

    # 20,000-char JD with Devanagari and emoji
    chunk = "वरिष्ठ सॉफ्टवेयर इंजीनियर (Senior Software Engineer) 🚀 💻 High throughput microservices and distributed databases. "
    large_jd = (chunk * (20000 // len(chunk) + 1))[:20000]
    assert len(large_jd) == 20000
    assert "वरिष्ठ" in large_jd
    assert "🚀" in large_jd

    cur.execute(
        """
        INSERT INTO fit_reports (id, user_id, resume_source, jd_text, status, title, company)
        VALUES ('fit-ivan-1', ?, 'sample', ?, 'done', 'Devanagari Lead', 'Mascot Corp');
        """,
        (user_id, large_jd),
    )
    local_conn.commit()

    push_once(local_conn, remote, box)

    remote_rep = remote.tables["fit_reports"][("fit-ivan-1",)]
    assert remote_rep["status"] == "done"

    decrypted = crypto.unseal(box, remote_rep["enc"])
    assert decrypted["jd_text"] == large_jd
    assert len(decrypted["jd_text"]) == 20000
    assert "वरिष्ठ" in decrypted["jd_text"]
    assert "🚀" in decrypted["jd_text"]


def test_pre_0013_user_with_null_last_seen_at_pushes(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    """Audit SA-5: users created before 0013 (or never touched since) have last_seen_at NULL locally, and the remote
    column is NOT NULL. The snapshot sends COALESCE(last_seen_at, created_at)."""
    cur = local_conn.cursor()
    cur.execute(
        "INSERT INTO users (email, display_name, created_at) VALUES ('old@example.test', 'Old', '2025-01-02T03:04:05Z');"
    )
    local_conn.commit()
    uid, seen = cur.execute(
        "SELECT uid, last_seen_at FROM users WHERE email = 'old@example.test';"
    ).fetchone()
    assert seen is None

    res = push_once(local_conn, remote, box)
    assert res["pending"] == 0
    assert remote.tables["users"][(uid,)]["last_seen_at"] == "2025-01-02T03:04:05Z"
