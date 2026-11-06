"""Alerts inbox, task 2: joblens.alerts.inbound.process_message, the processor the S3 poller hands each SES object to.

Every fixture is fictional (tests/fixtures/inbound/make_fixtures.py): the inbox `k7x2m9qpa4@alerts.joblens.club`
belongs to a user whose confirmed Gmail mailbox is `asha.fictional@gmail.com`. No AWS, no network.
"""

from __future__ import annotations

import dataclasses
import logging
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from joblens import analytics
from joblens.alerts import inbound, inbox
from joblens.alerts.parse import AlertParse, parse_alert_email
from joblens.auth.store import delete_user_data
from joblens.config import Settings
from joblens.db import connect, migrate
from joblens.ingest.models import RawJob

FIX = Path(__file__).parent / "fixtures" / "inbound"
LOCAL = "k7x2m9qpa4"
ADDR = f"{LOCAL}@alerts.joblens.club"
MAILBOX = "asha.fictional@gmail.com"
KEY = "k" * 40  # fictional test secret, long enough for joblens.auth.crypto
NOW = datetime(2026, 10, 29, 6, 32, tzinfo=UTC)
CONFIRM_URL = "https://mail-settings.google.com/mail/vf-%5BANGjdJFictional1%5D-fictional"


def eml(name: str) -> bytes:
    return (FIX / f"{name}.eml").read_bytes()


@pytest.fixture
def settings() -> Settings:
    return Settings(JOBLENS_SECRET_KEY=KEY)


@pytest.fixture
def conn(tmp_path) -> sqlite3.Connection:
    c = connect(tmp_path / "t.db")
    migrate(c)
    return c


def _user(conn: sqlite3.Connection, email: str = MAILBOX) -> int:
    uid = conn.execute(
        "INSERT INTO users(email, display_name) VALUES (?, 'Asha Fictional')", (email,)
    ).lastrowid
    assert uid is not None
    return uid


def _inbox(conn: sqlite3.Connection, settings: Settings, confirmed: str | None = MAILBOX) -> tuple[int, int]:
    """(user id, inbox id) for a user whose live inbox has the fixtures' local part, confirmed for `confirmed`."""
    uid = _user(conn)
    box = inbox.get_or_create(conn, uid)
    conn.execute("UPDATE alert_inboxes SET local_part = ? WHERE id = ?", (LOCAL, box.id))
    if confirmed:
        inbox.record_pending(conn, box.id, "111111111", "", confirmed, settings)
        assert inbox.confirm(conn, uid)
    return uid, box.id


def _row(conn: sqlite3.Connection, inbox_id: int) -> sqlite3.Row:
    return conn.execute("SELECT * FROM alert_inboxes WHERE id = ?", (inbox_id,)).fetchone()


def _user_jobs(conn: sqlite3.Connection, uid: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM user_jobs WHERE user_id = ? ORDER BY id", (uid,)).fetchall()


def _sync_runs(conn: sqlite3.Connection, uid: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM sync_runs WHERE user_id = ? ORDER BY id", (uid,)).fetchall()


def _process(conn, settings, raw: bytes, recipients=(ADDR,)) -> inbound.Outcome:
    return inbound.process_message(conn, settings, raw, list(recipients), NOW)


def _no_parse(monkeypatch) -> None:
    """Fail the test if the alert parser runs at all (the message must be dropped before it is read)."""

    def boom(*_a, **_k):
        raise AssertionError("parse_alert_email must not run for this message")

    monkeypatch.setattr(inbound, "parse_alert_email", boom)


def _rejected(out: inbound.Outcome, reason: str) -> None:
    assert (out.status, out.reason) == ("rejected", reason), out
    assert out.new == 0


# -- the Outcome -------------------------------------------------------------------------------------------------


def test_outcome_is_a_frozen_record_with_the_agreed_fields():
    out = inbound.Outcome("rejected", "too_large", None, None, 0, 0)
    assert [f.name for f in dataclasses.fields(out)] == [
        "status",
        "reason",
        "inbox_id",
        "platform",
        "seen",
        "new",
    ]
    with pytest.raises(dataclasses.FrozenInstanceError):
        out.status = "jobs"  # type: ignore[misc]


# -- happy path ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fixture", "platform", "seen"),
    [
        ("linkedin_forwarded", "linkedin", 4),
        ("naukri_forwarded", "naukri", 3),
        ("indeed_forwarded", "indeed", 2),
    ],
)
def test_forwarded_alert_adds_the_jobs_to_the_users_feed(conn, settings, ph_events, fixture, platform, seen):
    uid, box_id = _inbox(conn, settings)
    out = _process(conn, settings, eml(fixture))
    assert out == inbound.Outcome("jobs", None, box_id, platform, seen, seen)
    rows = _user_jobs(conn, uid)
    assert len(rows) == seen
    assert {(r["via"], r["platform"]) for r in rows} == {("email", platform)}
    assert all(r["external_ref"] for r in rows)
    # every job is a private row owned by this user (none of these is an open public job)
    owners = {
        r[0]
        for r in conn.execute("SELECT owner_user_id FROM jobs WHERE id IN (SELECT job_id FROM user_jobs)")
    }
    assert owners == {uid}
    runs = _sync_runs(conn, uid)
    assert [(r["via"], r["platform"], r["status"], r["items_seen"], r["items_new"]) for r in runs] == [
        ("email", platform, "ok", seen, seen)
    ]
    assert runs[0]["finished_at"]
    row = _row(conn, box_id)
    assert (row["last_platform"], row["last_seen"], row["last_new"]) == (platform, seen, seen)
    assert row["last_mail_at"]
    assert row["day_count"] == 1
    uid_hex = conn.execute("SELECT uid FROM users WHERE id = ?", (uid,)).fetchone()[0]
    [ev] = ph_events.by("alerts_forwarded")
    assert ev["distinct_id"] == f"u_{uid_hex}"
    assert {k: ev["properties"][k] for k in ("platform", "seen", "added")} == {
        "platform": platform,
        "seen": seen,
        "added": seen,
    }
    assert LOCAL not in repr(ph_events.events) and MAILBOX not in repr(ph_events.events)
    assert ph_events.by("alerts_inbox_rejected") == []


def test_same_message_twice_adds_nothing_the_second_time(conn, settings):
    uid, box_id = _inbox(conn, settings)
    first = _process(conn, settings, eml("linkedin_forwarded"))
    second = _process(conn, settings, eml("linkedin_forwarded"))
    assert (first.status, first.seen, first.new) == ("jobs", 4, 4)
    assert (second.status, second.seen, second.new) == ("jobs", 4, 0)
    assert len(_user_jobs(conn, uid)) == 4
    assert [r["items_new"] for r in _sync_runs(conn, uid)] == [4, 0]
    assert (_row(conn, box_id)["last_seen"], _row(conn, box_id)["last_new"]) == (4, 0)


def test_only_jobs_with_a_company_are_added(conn, settings, monkeypatch):
    uid, _ = _inbox(conn, settings)
    real = parse_alert_email(eml("linkedin_forwarded"))
    real.jobs[0].company_name = ""
    monkeypatch.setattr(inbound, "parse_alert_email", lambda _raw: real)
    out = _process(conn, settings, eml("linkedin_forwarded"))
    assert (out.status, out.seen, out.new) == ("jobs", 4, 3)
    assert len(_user_jobs(conn, uid)) == 3


def test_a_job_that_is_already_public_links_to_the_public_row(conn, settings):
    uid, _ = _inbox(conn, settings)
    conn.execute(
        "INSERT INTO jobs(fingerprint, canonical_url, title, company_name, first_seen_at, last_seen_at)"
        " VALUES ('fp-public', 'https://www.linkedin.com/jobs/view/4012345678', 'Senior Product Manager',"
        " 'Fictionix Labs', '2026-10-28T00:00:00Z', '2026-10-28T00:00:00Z')"
    )
    out = _process(conn, settings, eml("linkedin_forwarded"))
    assert (out.status, out.new) == ("jobs", 4)
    assert len(_user_jobs(conn, uid)) == 4


# -- size, recipient, SES verdicts, bad objects (review focus 2 and 3) ---------------------------------------------


def test_over_2_mb_is_dropped_without_parsing(conn, settings, monkeypatch, ph_events):
    _, box_id = _inbox(conn, settings)
    _no_parse(monkeypatch)

    def no_mime(_raw):
        raise AssertionError("the MIME parser must not run for an oversized object")

    monkeypatch.setattr(inbound, "_message", no_mime)
    raw = eml("linkedin_forwarded") + b"x" * (2 * 1024 * 1024)
    out = _process(conn, settings, raw)
    _rejected(out, "too_large")
    assert out.inbox_id == box_id
    assert [e["properties"]["reason"] for e in ph_events.by("alerts_inbox_rejected")] == ["too_large"]
    # exactly 2 MB is still read
    assert (
        _process(conn, settings, eml("linkedin_forwarded").ljust(2 * 1024 * 1024, b" ")).reason != "too_large"
    )


@pytest.mark.parametrize(
    "recipients",
    [
        ["zz9zz9zz9z@alerts.joblens.club"],  # well-formed, nobody has it
        ["K7X2M9QPA4@other.example"],  # right local part, wrong domain
        ["not-an-address"],
        [],
    ],
)
def test_unknown_recipient_is_dropped_unread_without_logging_the_address(
    conn, settings, monkeypatch, caplog, ph_events, recipients
):
    _inbox(conn, settings)
    _no_parse(monkeypatch)
    caplog.set_level(logging.DEBUG)
    out = _process(conn, settings, eml("linkedin_forwarded"), recipients)
    assert out == inbound.Outcome("rejected", "unknown_recipient", None, None, 0, 0)
    assert ph_events.events == []  # no user to attribute it to
    for r in recipients:
        assert r.split("@")[0].lower() not in caplog.text.lower()


def test_turned_off_address_is_dropped_unread(conn, settings, monkeypatch, caplog, ph_events):
    uid, _ = _inbox(conn, settings)
    assert inbox.disable(conn, uid)
    _no_parse(monkeypatch)
    caplog.set_level(logging.DEBUG)
    out = _process(conn, settings, eml("linkedin_forwarded"))
    assert out == inbound.Outcome("rejected", "unknown_recipient", None, None, 0, 0)
    assert _user_jobs(conn, uid) == []
    assert LOCAL not in caplog.text and ph_events.events == []


def test_recipient_domain_and_local_part_match_case_insensitively(conn, settings):
    _, box_id = _inbox(conn, settings)
    out = _process(conn, settings, eml("linkedin_forwarded"), ["someone@else.example", ADDR.upper()])
    assert (out.status, out.inbox_id) == ("jobs", box_id)


@pytest.mark.parametrize("header", [b"X-SES-Spam-Verdict", b"X-SES-Virus-Verdict"])
def test_ses_spam_or_virus_fail_is_dropped(conn, settings, monkeypatch, header):
    uid, box_id = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = eml("linkedin_forwarded").replace(header + b": PASS", header + b": FAIL", 1)
    out = _process(conn, settings, raw)
    _rejected(out, "ses_verdict")
    assert out.inbox_id == box_id and _user_jobs(conn, uid) == []


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\x00\xff\xfe garbage that is not a mail at all \x00" * 50,
        b"Subject: no sender\r\n\r\nhello",  # no From header
        (  # a From, but only an image part: no text or html to read
            b"From: LinkedIn <jobalerts-noreply@linkedin.com>\r\nMIME-Version: 1.0\r\n"
            b"Content-Type: image/png\r\nContent-Transfer-Encoding: base64\r\n\r\niVBORw0KGgo=\r\n"
        ),
    ],
    ids=["empty", "garbage", "no-from", "no-text-part"],
)
def test_bad_object_is_dropped_with_a_reason_and_never_raises(conn, settings, ph_events, raw):
    uid, box_id = _inbox(conn, settings)
    out = _process(conn, settings, raw)
    _rejected(out, "bad_message")
    assert out.inbox_id == box_id and _user_jobs(conn, uid) == []
    assert [e["properties"]["reason"] for e in ph_events.by("alerts_inbox_rejected")] == ["bad_message"]


def test_one_bad_object_does_not_block_the_next(conn, settings):
    uid, _ = _inbox(conn, settings)
    outs = [
        _process(conn, settings, raw)
        for raw in (
            b"\x00garbage",
            eml("linkedin_forwarded") + b"x" * (3 * 1024 * 1024),
            eml("naukri_forwarded"),
        )
    ]
    assert [o.reason for o in outs] == ["bad_message", "too_large", None]
    assert outs[-1].status == "jobs" and len(_user_jobs(conn, uid)) == 3


def test_unexpected_exception_returns_error_and_logs_only_its_type(
    conn, settings, monkeypatch, caplog, ph_events
):
    _, box_id = _inbox(conn, settings)

    def boom(_raw):
        raise RuntimeError(f"leaky detail {ADDR} {MAILBOX}")

    monkeypatch.setattr(inbound, "parse_alert_email", boom)
    caplog.set_level(logging.DEBUG)
    out = _process(conn, settings, eml("linkedin_forwarded"))
    _rejected(out, "error")
    assert out.inbox_id == box_id
    assert "RuntimeError" in caplog.text
    assert "leaky detail" not in caplog.text and LOCAL not in caplog.text and MAILBOX not in caplog.text
    assert all(r.exc_info is None for r in caplog.records)
    assert [e["properties"]["reason"] for e in ph_events.by("alerts_inbox_rejected")] == ["error"]


def test_failure_while_writing_rolls_the_whole_message_back(conn, settings, monkeypatch):
    uid, box_id = _inbox(conn, settings)
    real = inbound.add_user_job_in_tx
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 3:
            raise sqlite3.OperationalError("disk I/O error")
        return real(*a, **k)

    monkeypatch.setattr(inbound, "add_user_job_in_tx", flaky)
    out = _process(conn, settings, eml("linkedin_forwarded"))
    _rejected(out, "error")
    assert _user_jobs(conn, uid) == [] and _sync_runs(conn, uid) == []
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE owner_user_id = ?", (uid,)).fetchone()[0] == 0
    assert _row(conn, box_id)["last_mail_at"] is None
    assert not conn.in_transaction
    # the poller retries the object later and it goes through
    monkeypatch.setattr(inbound, "add_user_job_in_tx", real)
    assert _process(conn, settings, eml("linkedin_forwarded")).new == 4


# -- Gmail's forwarding confirmation (review focus 5) --------------------------------------------------------------


def test_confirmation_mail_stores_code_encrypted_link_and_mailbox(conn, settings, ph_events):
    uid, box_id = _inbox(conn, settings, confirmed=None)
    out = _process(conn, settings, eml("gmail_confirmation"))
    assert out == inbound.Outcome("confirmation", None, box_id, None, 0, 0)
    row = _row(conn, box_id)
    assert (row["pending_code"], row["pending_from"]) == ("123456789", MAILBOX)
    assert row["pending_url_enc"] and CONFIRM_URL not in row["pending_url_enc"]
    assert inbox.pending_url(conn, settings, box_id) == CONFIRM_URL
    assert row["confirmed_from"] is None and _user_jobs(conn, uid) == []
    assert ph_events.by("alerts_inbox_rejected") == []


def test_second_confirmation_replaces_the_first(conn, settings):
    _, box_id = _inbox(conn, settings, confirmed=None)
    assert _process(conn, settings, eml("gmail_confirmation")).status == "confirmation"
    assert _process(conn, settings, eml("gmail_confirmation_second")).status == "confirmation"
    row = _row(conn, box_id)
    assert row["pending_code"] == "987654321"
    assert inbox.pending_url(conn, settings, box_id) == CONFIRM_URL.replace("Fictional1", "Fictional2")


def test_the_same_confirmation_twice_keeps_one_pending_request(conn, settings):
    _, box_id = _inbox(conn, settings, confirmed=None)
    for _ in range(2):
        assert _process(conn, settings, eml("gmail_confirmation")).status == "confirmation"
    assert _row(conn, box_id)["pending_code"] == "123456789"


def test_confirmation_after_the_user_confirmed_is_ignored(conn, settings, ph_events):
    uid, box_id = _inbox(conn, settings, confirmed=None)
    _process(conn, settings, eml("gmail_confirmation"))
    assert inbox.confirm(conn, uid)
    out = _process(conn, settings, eml("gmail_confirmation_second"))
    _rejected(out, "already_confirmed")
    row = _row(conn, box_id)
    assert row["confirmed_from"] == MAILBOX
    assert [row[c] for c in ("pending_code", "pending_url_enc", "pending_from")] == [None] * 3
    assert [e["properties"]["reason"] for e in ph_events.by("alerts_inbox_rejected")] == ["already_confirmed"]
    # decided before the mail is read: even a confirmation with a broken subject is "already_confirmed"
    broken = eml("gmail_confirmation").replace(b"(#123456789) ", b"", 1)
    _rejected(_process(conn, settings, broken), "already_confirmed")


def test_confirmation_without_googles_dkim_pass_is_not_recorded(conn, settings):
    _, box_id = _inbox(conn, settings, confirmed=None)
    out = _process(conn, settings, eml("gmail_confirmation_forged"))
    _rejected(out, "not_an_alert")
    assert _row(conn, box_id)["pending_code"] is None


def test_confirmation_without_a_code_in_the_subject_is_dropped(conn, settings):
    _, box_id = _inbox(conn, settings, confirmed=None)
    raw = eml("gmail_confirmation").replace(b"(#123456789) ", b"", 1)
    _rejected(_process(conn, settings, raw), "bad_confirmation")
    assert _row(conn, box_id)["pending_code"] is None


# -- whose mail may add jobs (review focus 1) ----------------------------------------------------------------------


def test_job_mail_before_any_confirmation_is_dropped(conn, settings, monkeypatch):
    uid, box_id = _inbox(conn, settings, confirmed=None)
    _no_parse(monkeypatch)
    out = _process(conn, settings, eml("linkedin_forwarded"))
    _rejected(out, "not_confirmed")
    assert _user_jobs(conn, uid) == []


def test_mail_forwarded_by_another_mailbox_never_reaches_the_feed(
    conn, settings, monkeypatch, ph_events, caplog
):
    uid, box_id = _inbox(conn, settings)
    other_uid = _user(conn, "ravi.fictional@gmail.com")
    _no_parse(monkeypatch)
    caplog.set_level(logging.DEBUG)
    out = _process(conn, settings, eml("linkedin_other_mailbox"))
    _rejected(out, "not_confirmed_mailbox")
    assert out.inbox_id == box_id
    assert conn.execute("SELECT COUNT(*) FROM user_jobs").fetchone()[0] == 0
    assert _user_jobs(conn, other_uid) == [] and _sync_runs(conn, uid) == []
    assert _row(conn, box_id)["last_mail_at"] is None
    assert "ravi.fictional" not in caplog.text
    [ev] = ph_events.by("alerts_inbox_rejected")
    assert ev["properties"]["reason"] == "not_confirmed_mailbox"
    assert "ravi" not in repr(ev)


def test_mail_without_a_forwarding_stamp_is_dropped(conn, settings, monkeypatch):
    _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = (
        eml("linkedin_forwarded")
        .replace(
            b"Return-Path: <asha.fictional+caf_=k7x2m9qpa4=alerts.joblens.club@gmail.com>", b"Return-Path: <>"
        )
        .replace(b"X-Forwarded-For: ", b"X-Was-Forwarded-For: ")
    )
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")


def test_x_forwarded_for_is_used_when_return_path_has_no_caf_stamp(conn, settings):
    _inbox(conn, settings)
    raw = eml("linkedin_forwarded").replace(
        b"Return-Path: <asha.fictional+caf_=k7x2m9qpa4=alerts.joblens.club@gmail.com>",
        b"Return-Path: <bounce@fictional-relay.example>",
    )
    assert _process(conn, settings, raw).status == "jobs"
    other = raw.replace(
        b"X-Forwarded-For: asha.fictional@gmail.com", b"X-Forwarded-For: ravi.fictional@gmail.com"
    )
    _rejected(_process(conn, settings, other), "not_confirmed_mailbox")


def test_confirmed_mailbox_compares_case_insensitively_but_keeps_gmail_dots(conn, settings, tmp_path):
    _inbox(conn, settings, confirmed="Asha.Fictional@GMAIL.com")
    assert _process(conn, settings, eml("linkedin_forwarded")).status == "jobs"
    conn2 = connect(tmp_path / "dots.db")
    migrate(conn2)
    _inbox(conn2, settings, confirmed="ashafictional@gmail.com")
    _rejected(_process(conn2, settings, eml("linkedin_forwarded")), "not_confirmed_mailbox")


# -- sender authentication -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("fixture", ["linkedin_forged", "linkedin_spf_only", "newsletter_forwarded"])
def test_unauthenticated_or_unknown_sender_is_not_an_alert(conn, settings, monkeypatch, fixture):
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    _rejected(_process(conn, settings, eml(fixture)), "not_an_alert")
    assert _user_jobs(conn, uid) == []


@pytest.mark.parametrize(
    ("headers", "from_domain", "ok"),
    [
        (["amazonses.com; dkim=pass header.i=@linkedin.com"], "linkedin.com", True),
        (["amazonses.com; dkim=pass header.d=linkedin.com"], "linkedin.com", True),
        (["amazonses.com; dkim=pass header.i=jobs@linkedin.com"], "linkedin.com", True),
        (["amazonses.com; dkim=pass header.i=@linkedin.com"], "e.linkedin.com", True),  # parent domain signs
        (["Amazonses.COM; DKIM=Pass header.d=LinkedIn.com"], "linkedin.com", True),
        (
            ["amazonses.com; dkim=pass header.i=@e.linkedin.com"],
            "linkedin.com",
            False,
        ),  # child does not cover parent
        (["amazonses.com; dkim=pass header.i=@notlinkedin.com"], "linkedin.com", False),
        (["amazonses.com; dkim=pass header.i=@com"], "linkedin.com", False),
        (["amazonses.com; dkim=fail header.i=@linkedin.com"], "linkedin.com", False),
        (["amazonses.com; spf=pass smtp.mailfrom=jobs@linkedin.com; dkim=none"], "linkedin.com", False),
        (["mx.fictional.example; dkim=pass header.i=@linkedin.com"], "linkedin.com", False),
        (
            ["amazonses.com; dkim=fail (x; dkim=pass header.i=@linkedin.com ) header.i=@linkedin.com"],
            "linkedin.com",
            False,
        ),  # a "pass" inside a comment is no pass
        # only SES's own (topmost) result counts; a lower "amazonses.com" one came with the message
        (
            [
                "amazonses.com; dkim=fail header.i=@linkedin.com",
                "amazonses.com; dkim=pass header.i=@linkedin.com",
            ],
            "linkedin.com",
            False,
        ),
        ([], "linkedin.com", False),
    ],
)
def test_dkim_pass_reads_only_ses_results_for_the_from_domain(headers, from_domain, ok):
    assert inbound.dkim_pass(headers, from_domain) is ok


# -- quota and parse results -----------------------------------------------------------------------------------------


def test_over_the_daily_quota_is_dropped(conn, settings, monkeypatch, caplog):
    uid, box_id = _inbox(conn, settings)
    conn.execute(
        "UPDATE alert_inboxes SET day = ?, day_count = ? WHERE id = ?",
        ("2026-10-29", inbox.DAILY_LIMIT, box_id),
    )
    _no_parse(monkeypatch)
    caplog.set_level(logging.WARNING, logger="joblens.alerts")
    for _ in range(3):
        _rejected(_process(conn, settings, eml("linkedin_forwarded")), "over_quota")
    assert _user_jobs(conn, uid) == []
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1  # one warning per inbox and day, not one per message
    assert LOCAL not in caplog.text


def test_quota_restarts_the_next_day(conn, settings):
    _, box_id = _inbox(conn, settings)
    conn.execute(
        "UPDATE alert_inboxes SET day = ?, day_count = ? WHERE id = ?",
        ("2026-10-28", inbox.DAILY_LIMIT, box_id),
    )
    assert _process(conn, settings, eml("linkedin_forwarded")).status == "jobs"


def test_authenticated_alert_with_no_jobs_is_no_jobs(conn, settings, ph_events):
    uid, box_id = _inbox(conn, settings)
    out = _process(conn, settings, eml("linkedin_notification_forwarded"))
    _rejected(out, "no_jobs")
    assert out.inbox_id == box_id and _user_jobs(conn, uid) == []
    assert _row(conn, box_id)["last_mail_at"] is None


def test_jobs_for_another_platform_than_the_signed_sender_are_no_jobs(conn, settings, monkeypatch):
    uid, _ = _inbox(conn, settings)
    job = RawJob(source_id="x", external_id="naukri:281025500123", title="Engineer", company_name="Fictiva")
    monkeypatch.setattr(inbound, "parse_alert_email", lambda _raw: AlertParse(platform="naukri", jobs=[job]))
    _rejected(_process(conn, settings, eml("linkedin_forwarded")), "no_jobs")
    assert _user_jobs(conn, uid) == []


# -- Delete my data mid-processing (review focus 4) ------------------------------------------------------------------


def test_delete_my_data_while_the_message_is_being_parsed_leaves_no_orphans(conn, settings, monkeypatch):
    uid, _ = _inbox(conn, settings)

    def parse_then_user_deletes(raw):
        parsed = parse_alert_email(raw)
        delete_user_data(conn, uid)  # the user presses "Delete my data" between the checks and the write
        return parsed

    monkeypatch.setattr(inbound, "parse_alert_email", parse_then_user_deletes)
    out = _process(conn, settings, eml("linkedin_forwarded"))
    _rejected(out, "unknown_recipient")
    for sql in (
        "SELECT COUNT(*) FROM user_jobs",
        "SELECT COUNT(*) FROM sync_runs",
        "SELECT COUNT(*) FROM alert_inboxes",
        "SELECT COUNT(*) FROM jobs WHERE owner_user_id IS NOT NULL",
    ):
        assert conn.execute(sql).fetchone()[0] == 0, sql
    assert not conn.in_transaction


def test_turned_off_while_being_parsed_adds_nothing(conn, settings, monkeypatch):
    uid, _ = _inbox(conn, settings)

    def parse_then_turn_off(raw):
        parsed = parse_alert_email(raw)
        inbox.disable(conn, uid)
        return parsed

    monkeypatch.setattr(inbound, "parse_alert_email", parse_then_turn_off)
    _rejected(_process(conn, settings, eml("linkedin_forwarded")), "unknown_recipient")
    assert _user_jobs(conn, uid) == [] and _sync_runs(conn, uid) == []


# -- analytics and logs ----------------------------------------------------------------------------------------------


def test_analytics_failure_never_breaks_processing(conn, settings, monkeypatch):
    uid, _ = _inbox(conn, settings)

    class Broken:
        def capture(self, *_a, **_k):
            raise RuntimeError("posthog down")

    analytics.use(Broken())
    try:
        monkeypatch.setattr(inbound.identity, "user_id", lambda _uid: 1 / 0)
        out = _process(conn, settings, eml("linkedin_forwarded"))
        assert (out.status, out.new) == ("jobs", 4)
        assert _process(conn, settings, eml("linkedin_other_mailbox")).reason == "not_confirmed_mailbox"
    finally:
        analytics.use(None)
    assert len(_user_jobs(conn, uid)) == 4


def test_no_fixture_ever_logs_the_address_or_the_mailbox(conn, settings, caplog):
    _inbox(conn, settings, confirmed=None)
    caplog.set_level(logging.DEBUG)
    for f in sorted(FIX.glob("*.eml")):
        out = _process(conn, settings, f.read_bytes())
        assert out.status in ("jobs", "confirmation", "rejected")
    _process(conn, settings, eml("linkedin_forwarded"), ["zz9zz9zz9z@alerts.joblens.club"])
    assert caplog.records  # it does log (inbox id, status, reason)
    assert (
        LOCAL not in caplog.text
        and "asha.fictional" not in caplog.text
        and "ravi.fictional" not in caplog.text
    )
