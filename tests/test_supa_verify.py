"""Unit tests for Supabase backfill and verify utilities (Plan A Task A8)."""

from __future__ import annotations

import sqlite3

import pytest
from cryptography.fernet import Fernet

from joblens.db import connect, migrate
from joblens.supa import crypto
from joblens.supa.push import push_once
from joblens.supa.remote import FakeRemote
from joblens.supa.verify import backfill, verify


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


def _populate_test_data(conn: sqlite3.Connection) -> dict[str, str]:
    cur = conn.cursor()
    # 1. Signed-in user
    cur.execute("INSERT INTO users (email, display_name) VALUES ('user@example.test', 'Test User');")
    user_id = cur.lastrowid
    user_uid = cur.execute("SELECT uid FROM users WHERE id = ?;", (user_id,)).fetchone()[0]

    # 2. Identity
    cur.execute(
        "INSERT INTO identities (provider, subject, user_id) VALUES ('google', 'sub-123', ?);",
        (user_id,),
    )

    # 3. Identity unlink
    cur.execute(
        "INSERT INTO identity_unlinks (provider, subject, user_id, unlinked_at) VALUES ('github', 'gh-456', ?, '2026-10-31T12:00:00Z');",
        (user_id,),
    )

    # 4. Signed-in profile
    cur.execute(
        "INSERT INTO profiles (user_id, resume_sha256, profile_json, parser) VALUES (?, 'sha-prof', '{}', 'rules');",
        (user_id,),
    )
    prof_id = cur.lastrowid
    prof_uid = cur.execute("SELECT uid FROM profiles WHERE id = ?;", (prof_id,)).fetchone()[0]

    # 5. Saved job
    cur.execute(
        "INSERT INTO jobs (fingerprint, title, company_name) VALUES ('fp-job-1', 'Engineer', 'Tech Corp');",
    )
    job_id = cur.lastrowid
    cur.execute(
        "INSERT INTO saved_jobs (user_id, job_id, status) VALUES (?, ?, 'saved');",
        (user_id, job_id),
    )
    sj_id = cur.lastrowid
    sj_uid = cur.execute("SELECT uid FROM saved_jobs WHERE id = ?;", (sj_id,)).fetchone()[0]

    # 6. User job
    cur.execute(
        "INSERT INTO user_jobs (user_id, job_id, via, platform) VALUES (?, ?, 'extension', 'linkedin');",
        (user_id, job_id),
    )
    uj_id = cur.lastrowid
    uj_uid = cur.execute("SELECT uid FROM user_jobs WHERE id = ?;", (uj_id,)).fetchone()[0]

    # 7. Fit report (signed-in)
    cur.execute(
        "INSERT INTO fit_reports (id, user_id, resume_source, jd_text, status, title, company) VALUES ('rep-123', ?, 'profile', 'Some job description text', 'done', 'Engineer', 'Tech Corp');",
        (user_id,),
    )

    # Guest rows (must NOT be backfilled or synced)
    cur.execute(
        "INSERT INTO sessions (id, user_id, expires_at) VALUES ('sess-guest', NULL, '2026-11-02T12:00:00Z');",
    )
    # Guest profile: user_id IS NULL
    cur.execute(
        "INSERT INTO profiles (session_id, user_id, resume_sha256, profile_json, parser) VALUES ('sess-guest', NULL, 'sha-guest', '{}', 'rules');",
    )
    # Guest fit_report: user_id IS NULL
    cur.execute(
        "INSERT INTO fit_reports (id, session_id, user_id, resume_source, jd_text, status, title, company) VALUES ('rep-guest', 'sess-guest', NULL, 'profile', 'Some guest JD text', 'done', 'Guest Job', 'Corp');",
    )
    conn.commit()

    return {
        "user_uid": user_uid,
        "identity_key": "google|sub-123",
        "unlink_key": "github|gh-456",
        "prof_uid": prof_uid,
        "sj_uid": sj_uid,
        "uj_uid": uj_uid,
        "rep_id": "rep-123",
    }


def test_backfill_enqueues_all_signed_in_rows_and_no_guest_rows(local_conn: sqlite3.Connection):
    keys = _populate_test_data(local_conn)

    # Clear outbox so we can test backfill explicitly
    local_conn.execute("DELETE FROM sync_outbox;")
    local_conn.commit()

    enqueued = backfill(local_conn)
    assert enqueued == 7

    cur = local_conn.cursor()
    cur.execute("SELECT tbl, key, op FROM sync_outbox ORDER BY id ASC;")
    outbox_rows = cur.fetchall()

    assert len(outbox_rows) == 7
    expected = {
        ("users", keys["user_uid"], "upsert"),
        ("identities", keys["identity_key"], "upsert"),
        ("identity_unlinks", keys["unlink_key"], "upsert"),
        ("profiles", keys["prof_uid"], "upsert"),
        ("saved_jobs", keys["sj_uid"], "upsert"),
        ("user_jobs", keys["uj_uid"], "upsert"),
        ("fit_reports", keys["rep_id"], "upsert"),
    }
    assert {tuple(r) for r in outbox_rows} == expected

    # Verify no guest rows enqueued
    tbl_keys = {r[1] for r in outbox_rows}
    assert "rep-guest" not in tbl_keys


def test_verify_detects_match(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    _populate_test_data(local_conn)
    push_once(local_conn, remote, box)

    discrepancies = verify(local_conn, remote, box)
    assert discrepancies == {}


def test_verify_detects_changed_remote_row(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    keys = _populate_test_data(local_conn)
    push_once(local_conn, remote, box)

    # Mutate user display_name on remote
    remote.tables["users"][(keys["user_uid"],)]["display_name"] = "Tampered Name"

    discrepancies = verify(local_conn, remote, box)
    assert "users" in discrepancies
    assert keys["user_uid"] in discrepancies["users"]["hash_mismatches"]
    assert discrepancies["users"]["local_count"] == 1
    assert discrepancies["users"]["remote_count"] == 1


def test_verify_detects_changed_encrypted_data(
    local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet
):
    keys = _populate_test_data(local_conn)
    push_once(local_conn, remote, box)

    # Mutate encrypted content in profiles on remote
    tampered_enc = crypto.seal(
        box,
        {
            "resume_text": "tampered resume",
            "profile_json": "{}",
            "preferences_json": "{}",
        },
    )
    remote.tables["profiles"][(keys["prof_uid"],)]["enc"] = tampered_enc

    discrepancies = verify(local_conn, remote, box)
    assert "profiles" in discrepancies
    assert keys["prof_uid"] in discrepancies["profiles"]["hash_mismatches"]


def test_verify_detects_missing_remote_row(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    keys = _populate_test_data(local_conn)
    push_once(local_conn, remote, box)

    # Delete fit report on remote
    del remote.tables["fit_reports"][(keys["rep_id"],)]

    discrepancies = verify(local_conn, remote, box)
    assert "fit_reports" in discrepancies
    assert discrepancies["fit_reports"]["local_count"] == 1
    assert discrepancies["fit_reports"]["remote_count"] == 0
    assert keys["rep_id"] in discrepancies["fit_reports"]["missing_remote"]


def test_verify_detects_extra_remote_row(local_conn: sqlite3.Connection, remote: FakeRemote, box: Fernet):
    keys = _populate_test_data(local_conn)
    push_once(local_conn, remote, box)

    # Add extra identity row on remote
    extra_key = ("github", "extra-subject")
    remote.tables["identities"][extra_key] = {
        "provider": "github",
        "subject": "extra-subject",
        "user_uid": keys["user_uid"],
    }

    discrepancies = verify(local_conn, remote, box)
    assert "identities" in discrepancies
    assert discrepancies["identities"]["local_count"] == 1
    assert discrepancies["identities"]["remote_count"] == 2
    assert "github|extra-subject" in discrepancies["identities"]["missing_local"]
