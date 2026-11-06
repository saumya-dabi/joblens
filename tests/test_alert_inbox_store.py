"""Alerts inbox, task 1: the alert_inboxes table (migration 0021), the address lifecycle in joblens.alerts.inbox,
user_jobs.via = 'email', the three settings flags, and delete-my-data. Fictional data only."""

from __future__ import annotations

import re
import sqlite3

import pytest

from joblens import db
from joblens.alerts import inbox
from joblens.auth.store import delete_user_data
from joblens.config import Settings
from joblens.db import connect, migrate
from joblens.supa.push import TABLE_ORDER
from joblens.userjobs.store import VIA, Owner, add_user_job
from tests.test_userjobs_store import _raw

LOCAL_PART = re.compile(r"^[a-km-np-z2-9]{10}$")
KEY = "k" * 40  # fictional test secret, long enough for joblens.auth.crypto
URL = "https://mail-settings.google.com/mail/vf-fictional-123"
FROM = "asha.fictional@gmail.com"


def _db(tmp_path) -> sqlite3.Connection:
    conn = connect(tmp_path / "t.db")
    migrate(conn)
    return conn


def _user(conn: sqlite3.Connection, email: str = FROM) -> int:
    uid = conn.execute(
        "INSERT INTO users(email, display_name) VALUES (?, 'Asha Fictional')", (email,)
    ).lastrowid
    assert uid is not None
    return uid


def _settings(**kw) -> Settings:
    return Settings(**kw)


def _live(conn: sqlite3.Connection, uid: int) -> inbox.Inbox:
    box = inbox.active_for_user(conn, uid)
    assert box is not None
    return box


def _outbox(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT tbl FROM sync_outbox ORDER BY id")]


# -- address lifecycle ---------------------------------------------------------------------------------------------


def test_get_or_create_twice_gives_the_same_live_address(tmp_path):
    conn = _db(tmp_path)
    uid = _user(conn)
    a = inbox.get_or_create(conn, uid)
    b = inbox.get_or_create(conn, uid)
    assert a.id == b.id and a.local_part == b.local_part and a.user_id == uid
    assert LOCAL_PART.match(a.local_part)
    assert inbox.active_for_user(conn, uid) == a
    assert inbox.by_local_part(conn, a.local_part) == a
    assert conn.execute("SELECT COUNT(*) FROM alert_inboxes").fetchone()[0] == 1


def test_local_part_uses_the_unambiguous_alphabet(tmp_path):
    conn = _db(tmp_path)
    parts = {inbox.get_or_create(conn, _user(conn, f"user{i}@example.test")).local_part for i in range(40)}
    assert len(parts) == 40 and all(LOCAL_PART.match(p) for p in parts)
    assert not set("lo01").intersection("".join(parts))


def test_disable_then_create_gives_a_new_local_part(tmp_path):
    conn = _db(tmp_path)
    uid = _user(conn)
    old = inbox.get_or_create(conn, uid)
    assert inbox.disable(conn, uid) is True
    assert inbox.disable(conn, uid) is False  # nothing live left
    assert inbox.active_for_user(conn, uid) is None
    assert inbox.by_local_part(conn, old.local_part) is None  # a disabled address takes no mail
    new = inbox.get_or_create(conn, uid)
    assert new.id != old.id and new.local_part != old.local_part
    # the disabled row stays (its address is never handed out again: local_part is UNIQUE)
    rows = conn.execute(
        "SELECT local_part, disabled_at IS NOT NULL FROM alert_inboxes ORDER BY id"
    ).fetchall()
    assert [tuple(r) for r in rows] == [(old.local_part, 1), (new.local_part, 0)]


def test_one_live_inbox_per_user_is_enforced_by_the_schema(tmp_path):
    conn = _db(tmp_path)
    uid = _user(conn)
    inbox.get_or_create(conn, uid)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO alert_inboxes(user_id, local_part) VALUES (?, 'k7x2m9qpa4')", (uid,))
    conn.execute(
        "INSERT INTO alert_inboxes(user_id, local_part, disabled_at) VALUES (?, 'k7x2m9qpa4', '2026-11-01T00:00:00Z')",
        (uid,),
    )


def test_unknown_local_part_and_sentinel_user(tmp_path):
    conn = _db(tmp_path)
    assert inbox.by_local_part(conn, "k7x2m9qpa4") is None
    assert inbox.active_for_user(conn, 999) is None
    with pytest.raises(ValueError):
        inbox.get_or_create(conn, 0)  # the guest-jobs sentinel is not a person


def test_address_uses_the_configured_domain(tmp_path):
    conn = _db(tmp_path)
    box = inbox.get_or_create(conn, _user(conn))
    assert inbox.address(_settings(), box) == f"{box.local_part}@alerts.joblens.club"
    assert (
        inbox.address(_settings(JOBLENS_ALERTS_DOMAIN="in.example.test"), box)
        == f"{box.local_part}@in.example.test"
    )


def test_inbox_repr_never_shows_the_address(tmp_path):
    conn = _db(tmp_path)
    box = inbox.get_or_create(conn, _user(conn))
    inbox.record_pending(conn, box.id, "123456789", URL, FROM, _settings(JOBLENS_SECRET_KEY=KEY))
    box = _live(conn, box.user_id)
    assert box.local_part not in repr(box) and FROM not in repr(box) and "123456789" not in repr(box)


# -- Gmail's forwarding confirmation -------------------------------------------------------------------------------


def test_confirm_with_nothing_pending_returns_false(tmp_path):
    conn = _db(tmp_path)
    uid = _user(conn)
    assert inbox.confirm(conn, uid) is False  # no inbox at all
    inbox.get_or_create(conn, uid)
    assert inbox.confirm(conn, uid) is False  # an inbox, nothing pending


def test_record_pending_then_confirm_moves_the_mailbox(tmp_path):
    conn = _db(tmp_path)
    settings = _settings(JOBLENS_SECRET_KEY=KEY)
    uid = _user(conn)
    box = inbox.get_or_create(conn, uid)
    inbox.record_pending(conn, box.id, "123456789", URL, FROM, settings)
    row = conn.execute("SELECT * FROM alert_inboxes WHERE id = ?", (box.id,)).fetchone()
    assert row["pending_code"] == "123456789" and row["pending_from"] == FROM and row["pending_at"]
    assert row["pending_url_enc"] and URL not in row["pending_url_enc"]  # encrypted at rest
    assert inbox.pending_url(conn, settings, box.id) == URL
    live = _live(conn, uid)
    assert (live.pending_code, live.pending_from, live.confirmed_from) == ("123456789", FROM, None)

    assert inbox.confirm(conn, uid) is True
    row = conn.execute("SELECT * FROM alert_inboxes WHERE id = ?", (box.id,)).fetchone()
    assert row["confirmed_from"] == FROM and row["confirmed_at"]
    assert [row[c] for c in ("pending_code", "pending_url_enc", "pending_from", "pending_at")] == [None] * 4
    assert inbox.confirm(conn, uid) is False  # nothing pending any more


def test_confirm_with_expected_from_confirms_only_the_mailbox_the_user_saw(tmp_path):
    # Review minor 3: a later forwarding request (an attacker's mailbox) may replace pending while the user reads the
    # page; confirming must apply only to the pending mailbox the user was shown.
    conn = _db(tmp_path)
    settings = _settings(JOBLENS_SECRET_KEY=KEY)
    uid = _user(conn)
    box = inbox.get_or_create(conn, uid)
    inbox.record_pending(conn, box.id, "123456789", URL, FROM, settings)
    inbox.record_pending(conn, box.id, "987654321", URL, "mallory.fictional@gmail.com", settings)

    assert (
        inbox.confirm(conn, uid, expected_from=FROM) is False
    )  # pending changed under the user: nothing happens
    row = conn.execute("SELECT * FROM alert_inboxes WHERE id = ?", (box.id,)).fetchone()
    assert row["confirmed_from"] is None and row["confirmed_at"] is None
    assert (row["pending_code"], row["pending_from"]) == ("987654321", "mallory.fictional@gmail.com")
    assert row["pending_url_enc"] and row["pending_at"]

    inbox.record_pending(conn, box.id, "123456789", URL, FROM, settings)
    assert inbox.confirm(conn, uid, expected_from="  Asha.Fictional@GMAIL.com ") is True  # case-insensitive
    row = conn.execute("SELECT * FROM alert_inboxes WHERE id = ?", (box.id,)).fetchone()
    assert row["confirmed_from"] == FROM and row["pending_from"] is None
    assert inbox.confirm(conn, uid, expected_from=FROM) is False  # nothing pending any more


def test_confirm_with_expected_from_and_nothing_pending_returns_false(tmp_path):
    conn = _db(tmp_path)
    uid = _user(conn)
    assert inbox.confirm(conn, uid, expected_from=FROM) is False
    inbox.get_or_create(conn, uid)
    assert inbox.confirm(conn, uid, expected_from=FROM) is False
    assert inbox.confirm(conn, uid, expected_from="") is False  # an empty expectation never matches


def test_record_pending_without_a_secret_key_stores_no_url(tmp_path):
    conn = _db(tmp_path)
    box = inbox.get_or_create(conn, _user(conn))
    inbox.record_pending(conn, box.id, "123456789", URL, FROM, _settings())
    row = conn.execute(
        "SELECT pending_code, pending_url_enc FROM alert_inboxes WHERE id = ?", (box.id,)
    ).fetchone()
    assert tuple(row) == ("123456789", None)  # never plaintext; the code alone is enough to confirm
    assert inbox.pending_url(conn, _settings(), box.id) is None


def test_disable_clears_the_pending_confirmation(tmp_path):
    conn = _db(tmp_path)
    uid = _user(conn)
    box = inbox.get_or_create(conn, uid)
    inbox.record_pending(conn, box.id, "123456789", URL, FROM, _settings(JOBLENS_SECRET_KEY=KEY))
    assert inbox.disable(conn, uid) is True
    row = conn.execute(
        "SELECT pending_code, pending_url_enc FROM alert_inboxes WHERE id = ?", (box.id,)
    ).fetchone()
    assert tuple(row) == (None, None)


# -- counters and quota --------------------------------------------------------------------------------------------


def test_record_mail_updates_the_counters(tmp_path):
    conn = _db(tmp_path)
    uid = _user(conn)
    box = inbox.get_or_create(conn, uid)
    assert (box.last_mail_at, box.last_seen, box.last_new) == (None, 0, 0)
    inbox.record_mail(conn, box.id, "linkedin", 7, 3)
    live = _live(conn, uid)
    assert live.last_mail_at and (live.last_platform, live.last_seen, live.last_new) == ("linkedin", 7, 3)


def test_take_quota_allows_200_a_day_then_resets_next_day(tmp_path):
    conn = _db(tmp_path)
    box = inbox.get_or_create(conn, _user(conn))
    assert inbox.DAILY_LIMIT == 200
    assert all(inbox.take_quota(conn, box.id, "2026-11-06") for _ in range(200))
    assert inbox.take_quota(conn, box.id, "2026-11-06") is False
    assert inbox.take_quota(conn, box.id, "2026-11-06") is False
    assert inbox.take_quota(conn, box.id, "2026-11-07") is True
    row = conn.execute("SELECT day, day_count FROM alert_inboxes WHERE id = ?", (box.id,)).fetchone()
    assert tuple(row) == ("2026-11-07", 1)


# -- no Supabase copy ----------------------------------------------------------------------------------------------


def test_alert_inboxes_are_never_synced_to_supabase(tmp_path):
    """Controller ruling: the address is a secret, so alert_inboxes has no outbox trigger and no TABLE_ORDER slot."""
    conn = _db(tmp_path)
    assert "alert_inboxes" not in TABLE_ORDER
    triggers = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'alert_inboxes'"
    )
    assert triggers.fetchall() == []
    uid = _user(conn)
    conn.execute("DELETE FROM sync_outbox")
    box = inbox.get_or_create(conn, uid)
    inbox.record_pending(conn, box.id, "123456789", URL, FROM, _settings(JOBLENS_SECRET_KEY=KEY))
    inbox.confirm(conn, uid)
    inbox.record_mail(conn, box.id, "linkedin", 1, 1)
    inbox.take_quota(conn, box.id, "2026-11-06")
    inbox.disable(conn, uid)
    assert _outbox(conn) == []


# -- delete my data ------------------------------------------------------------------------------------------------


def test_delete_user_data_removes_the_inbox_and_counts_it(tmp_path):
    conn = _db(tmp_path)
    uid = _user(conn)
    other = _user(conn, "ravi.fictional@gmail.com")
    inbox.get_or_create(conn, uid)
    kept = inbox.get_or_create(conn, other)
    deleted = delete_user_data(conn, uid)
    assert deleted["alert_inboxes"] == 1
    assert [r[0] for r in conn.execute("SELECT user_id FROM alert_inboxes")] == [other]
    assert inbox.active_for_user(conn, other) == kept


# -- user_jobs.via = 'email' and migration 0021 --------------------------------------------------------------------


def test_via_email_is_accepted(tmp_path):
    conn = _db(tmp_path)
    assert VIA == ("gmail", "extension", "paste", "email")
    uid = _user(conn)
    res = add_user_job(conn, Owner(user_id=uid), _raw(), via="email", platform="linkedin", external_ref="m-1")
    row = conn.execute("SELECT via, platform FROM user_jobs WHERE job_id = ?", (res.job_id,)).fetchone()
    assert tuple(row) == ("email", "linkedin")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO user_jobs(user_id, job_id, via) VALUES (?, ?, 'fax')", (uid, res.job_id))


def _migrate_to(conn: sqlite3.Connection, version: int, monkeypatch) -> None:
    every = db.available_migrations()
    with monkeypatch.context() as m:
        m.setattr(db, "available_migrations", lambda: [mig for mig in every if mig[0] <= version])
        migrate(conn)
    assert db.current_version(conn) == version


def _schema_of_user_jobs(conn: sqlite3.Connection) -> dict[str, str]:
    """Every index and trigger that is on user_jobs or mentions it (sync_jobs_update lives on jobs), by name."""
    rows = conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type IN ('index', 'trigger') AND sql IS NOT NULL"
        " AND (tbl_name = 'user_jobs' OR sql LIKE '%user_jobs%')"
    )
    return {r[0]: r[1] for r in rows}


def _columns(conn: sqlite3.Connection, table: str) -> list[tuple]:
    return [tuple(r) for r in conn.execute(f"PRAGMA table_info('{table}')")]


def test_migration_0021_keeps_user_jobs_rows_indexes_and_triggers(tmp_path, monkeypatch):
    conn = connect(tmp_path / "v20.db")
    _migrate_to(conn, 20, monkeypatch)
    uid = _user(conn)
    conn.execute("INSERT INTO sessions(id, user_id, expires_at) VALUES ('g', NULL, '2999-01-01T00:00:00Z')")
    conn.execute(
        "INSERT INTO jobs(fingerprint, title, company_name, owner_user_id) VALUES ('fp1', 'Fictional PM',"
        " 'Fictional Corp', ?), ('fp2', 'Fictional Engineer', 'Fictional Corp', NULL)",
        (uid,),
    )
    conn.execute(
        "INSERT INTO user_jobs(user_id, session_id, job_id, via, platform, external_ref, added_at) VALUES"
        " (?, NULL, 1, 'gmail', 'linkedin', 'm-1', '2026-11-01T00:00:00Z'),"
        " (NULL, 'g', 2, 'paste', 'web', NULL, '2026-11-02T00:00:00Z')",
        (uid,),
    )
    before_rows = [tuple(r) for r in conn.execute("SELECT * FROM user_jobs ORDER BY id")]
    before_schema = _schema_of_user_jobs(conn)
    before_cols = _columns(conn, "user_jobs")
    conn.execute("DELETE FROM sync_outbox")

    migrate(conn)

    assert db.current_version(conn) >= 21
    assert [tuple(r) for r in conn.execute("SELECT * FROM user_jobs ORDER BY id")] == before_rows  # uids kept
    assert _schema_of_user_jobs(conn) == before_schema  # every index and trigger, same SQL text
    assert _columns(conn, "user_jobs") == before_cols
    assert _outbox(conn) == []  # the rebuild itself queues nothing
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"

    # the new value is accepted; the old triggers still work on the rebuilt table
    conn.execute(
        "INSERT INTO user_jobs(user_id, job_id, via, platform) VALUES (?, 2, 'email', 'naukri')", (uid,)
    )
    new_uid = conn.execute("SELECT uid FROM user_jobs WHERE via = 'email'").fetchone()[0]
    assert re.fullmatch(r"[0-9a-f]{32}", new_uid)
    conn.execute("UPDATE jobs SET title = 'Fictional Senior PM' WHERE id = 1")  # sync_jobs_update
    assert _outbox(conn) == ["user_jobs", "user_jobs"]
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO user_jobs(user_id, job_id, via) VALUES (?, 1, 'gmail')", (uid,))  # unique
    # cascades still hang off the parents
    conn.execute("DELETE FROM sessions WHERE id = 'g'")
    assert conn.execute("SELECT COUNT(*) FROM user_jobs WHERE session_id = 'g'").fetchone()[0] == 0


# -- settings ------------------------------------------------------------------------------------------------------


def test_settings_flags_defaults_and_blank(monkeypatch):
    s = Settings()
    assert (s.alerts_inbox, s.alerts_domain, s.inbound_bucket) == (
        False,
        "alerts.joblens.club",
        "joblens-inbound-788575282739",
    )
    monkeypatch.setenv("JOBLENS_ALERTS_INBOX", "")
    monkeypatch.setenv("JOBLENS_ALERTS_DOMAIN", " ")
    monkeypatch.setenv("JOBLENS_INBOUND_BUCKET", "")
    s = Settings()
    assert (s.alerts_inbox, s.alerts_domain, s.inbound_bucket) == (
        False,
        "alerts.joblens.club",
        "joblens-inbound-788575282739",
    )
    monkeypatch.setenv("JOBLENS_ALERTS_INBOX", "1")
    monkeypatch.setenv("JOBLENS_ALERTS_DOMAIN", "in.example.test")
    monkeypatch.setenv("JOBLENS_INBOUND_BUCKET", "fictional-bucket")
    s = Settings()
    assert (s.alerts_inbox, s.alerts_domain, s.inbound_bucket) == (
        True,
        "in.example.test",
        "fictional-bucket",
    )


def test_new_flags_are_isolated_in_tests():
    from tests.conftest import ISOLATED_ENV

    assert {"JOBLENS_ALERTS_INBOX", "JOBLENS_ALERTS_DOMAIN", "JOBLENS_INBOUND_BUCKET"} <= set(ISOLATED_ENV)
