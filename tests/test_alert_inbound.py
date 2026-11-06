"""Alerts inbox, task 2: joblens.alerts.inbound.process_message, the processor the S3 poller hands each SES object to.

Every fixture is fictional (tests/fixtures/inbound/make_fixtures.py): the inbox `k7x2m9qpa4@alerts.joblens.club`
belongs to a user whose confirmed Gmail mailbox is `asha.fictional@gmail.com`. No AWS, no network.
"""

from __future__ import annotations

import dataclasses
import logging
import re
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


_SES_AR = re.compile(rb"^Authentication-Results: amazonses\.com;[^\r\n]*", re.M)
_RETURN_PATH = re.compile(rb"^Return-Path: [^\r\n]*\r\n", re.M)


def _ses_auth(raw: bytes, value: str) -> bytes:
    """`raw` with SES's own (topmost) Authentication-Results replaced by `amazonses.com; <value>`."""
    out, n = _SES_AR.subn(b"Authentication-Results: amazonses.com; " + value.encode(), raw, count=1)
    assert n == 1
    return out


def _with_envelope(raw: bytes, mailfrom: str, spf: str = "pass", return_path: str | None = "<same>") -> bytes:
    """`raw` as SES would store it for SMTP envelope sender `mailfrom` with SPF result `spf`: SES's Return-Path
    (None drops it; default: the same sender) and its Authentication-Results spf clause. DKIM stays as it was."""
    rp = mailfrom if return_path == "<same>" else return_path
    out, n = _RETURN_PATH.subn(b"" if rp is None else f"Return-Path: <{rp}>\r\n".encode(), raw, count=1)
    assert n == 1
    m = _SES_AR.search(out)
    assert m is not None
    tail = m.group(0).split(b";", 2)[2]  # everything after SES's spf clause (dkim=..., dmarc=...)
    return _ses_auth(out, f"spf={spf} smtp.mailfrom={mailfrom};" + tail.decode())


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


@pytest.mark.parametrize("title", ["", "   \t", None])
def test_a_job_with_a_blank_title_is_skipped_not_fatal(conn, settings, monkeypatch, title):
    # Review minor 6: one job with a company but no title must not roll the whole message back as "error".
    uid, box_id = _inbox(conn, settings)
    real = parse_alert_email(eml("linkedin_forwarded"))
    real.jobs[1].title = title  # type: ignore[assignment]
    real.jobs[2].company_name = None  # type: ignore[assignment]
    monkeypatch.setattr(inbound, "parse_alert_email", lambda _raw: real)
    out = _process(conn, settings, eml("linkedin_forwarded"))
    assert (out.status, out.reason, out.seen, out.new) == ("jobs", None, 4, 2)
    assert len(_user_jobs(conn, uid)) == 2
    assert [(r["items_seen"], r["items_new"]) for r in _sync_runs(conn, uid)] == [(4, 2)]
    assert _row(conn, box_id)["last_new"] == 2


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


@pytest.mark.parametrize("header", [b"X-SES-Spam-Verdict", b"X-SES-Virus-Verdict"])
@pytest.mark.parametrize("value", [None, b"", b"PROCESSING_FAILED", b"pass-ish"])
def test_ses_verdict_missing_or_not_pass_or_gray_is_dropped(conn, settings, monkeypatch, header, value):
    # Review minor 4: a missing verdict is no verdict; only SES's PASS or GRAY lets the mail through.
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    old = header + b": PASS\r\n"
    raw = eml("linkedin_forwarded").replace(
        old, b"" if value is None else header + b": " + value + b"\r\n", 1
    )
    assert raw != eml("linkedin_forwarded")
    _rejected(_process(conn, settings, raw), "ses_verdict")
    assert _user_jobs(conn, uid) == []


@pytest.mark.parametrize("header", [b"X-SES-Spam-Verdict", b"X-SES-Virus-Verdict"])
def test_ses_gray_verdict_is_accepted(conn, settings, header):
    uid, _ = _inbox(conn, settings)
    raw = eml("linkedin_forwarded").replace(header + b": PASS", header + b": gray", 1)
    assert _process(conn, settings, raw).status == "jobs"
    assert len(_user_jobs(conn, uid)) == 4


_VERDICTS = b"X-SES-Spam-Verdict: PASS\r\nX-SES-Virus-Verdict: PASS\r\n"


@pytest.mark.parametrize(
    "raw",
    [
        _VERDICTS,
        _VERDICTS + b"\x00\xff\xfe garbage that is not a mail at all \x00" * 50,
        _VERDICTS + b"Subject: no sender\r\n\r\nhello",  # no From header
        (  # a From, but only an image part: no text or html to read
            _VERDICTS + b"From: LinkedIn <jobalerts-noreply@linkedin.com>\r\nMIME-Version: 1.0\r\n"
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
            _VERDICTS + b"\x00garbage",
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


def test_x_forwarded_for_alone_is_no_stamp(conn, settings, monkeypatch):
    # Review important 2: X-Forwarded-For is a plain header anyone can write; it never names the forwarding mailbox.
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = _with_envelope(eml("linkedin_forwarded"), "bounce@fictional-relay.example", spf="pass")
    assert b"X-Forwarded-For: asha.fictional@gmail.com" in raw
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    assert _user_jobs(conn, uid) == []


@pytest.mark.parametrize("spf", ["fail", "softfail", "none", "neutral", "temperror"])
def test_spoofed_caf_return_path_without_spf_pass_is_no_stamp(conn, settings, monkeypatch, spf):
    # Review important 2: the envelope sender is the attacker's to choose; only SES's spf=pass for it proves that
    # Gmail sent the mail. A replayed, genuinely LinkedIn-signed alert with a made-up +caf_ sender stays out.
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = _with_envelope(eml("linkedin_forwarded"), "asha.fictional+caf_=zz@gmail.com", spf=spf)
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    assert _user_jobs(conn, uid) == []


@pytest.mark.parametrize(
    ("return_path", "mailfrom"),
    [
        # SPF passed, but for a sender on another domain than the Return-Path's
        ("asha.fictional+caf_=zz@gmail.com", "asha.fictional+caf_=zz@fictional-relay.example"),
        # SPF passed for a sender with no +caf_= forwarding stamp
        ("asha.fictional@gmail.com", "asha.fictional@gmail.com"),
        # SPF passed for the attacker's own +caf_ sender on their own domain
        ("asha.fictional+caf_=zz@fictional-relay.example", "asha.fictional+caf_=zz@fictional-relay.example"),
        # no Return-Path at all
        (None, "asha.fictional+caf_=k7x2m9qpa4=alerts.joblens.club@gmail.com"),
    ],
    ids=["other-domain", "no-caf", "attacker-domain", "no-return-path"],
)
def test_stamp_needs_spf_pass_for_a_caf_sender_on_the_return_path_domain(
    conn, settings, monkeypatch, return_path, mailfrom
):
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = _with_envelope(eml("linkedin_forwarded"), mailfrom, spf="pass", return_path=return_path)
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    assert _user_jobs(conn, uid) == []


def test_genuine_gmail_forward_stamp_is_the_spf_passed_caf_sender():
    msg = inbound._message(eml("linkedin_forwarded"))
    assert inbound.forwarding_mailbox(msg) == MAILBOX
    msg = inbound._message(eml("linkedin_other_mailbox"))
    assert inbound.forwarding_mailbox(msg) == "ravi.fictional@gmail.com"
    # the stamp comes from SES's spf=pass smtp.mailfrom, not from a Return-Path that only looks like one
    raw = _with_envelope(eml("linkedin_forwarded"), "asha.fictional+caf_=zz@gmail.com", spf="softfail")
    assert inbound.forwarding_mailbox(inbound._message(raw)) is None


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


# Review critical 1: the envelope sender is the attacker's; SES echoes it in its own Authentication-Results.
_ENCODED_WORD = "=?utf-8?q?x=3B_dkim=3Dpass_header.d=3Dlinkedin.com_?=@evil.example"
_QUOTED_LOCAL = '"x; dkim=pass header.d=linkedin.com y"@evil.example'


def _injected(domain: str, sender: str) -> str:
    return (
        f"spf=fail smtp.mailfrom={sender}; dkim=fail header.i=@evil.example; dmarc=fail header.from={domain};"
    )


@pytest.mark.parametrize(
    ("headers", "from_domain"),
    [
        # the reviewer's two payloads, as SES writes them (raw, undecoded)
        ([f"amazonses.com; {_injected('linkedin.com', _QUOTED_LOCAL)}"], "linkedin.com"),
        ([f"amazonses.com; {_injected('linkedin.com', _ENCODED_WORD)}"], "linkedin.com"),
        (
            [f"amazonses.com; {_injected('google.com', _QUOTED_LOCAL.replace('linkedin', 'google'))}"],
            "google.com",
        ),
        # a genuine pass, but '=?' or a double quote anywhere in SES's header voids it
        (
            ['amazonses.com; spf=pass smtp.mailfrom="a b"@evil.example; dkim=pass header.i=@linkedin.com'],
            "linkedin.com",
        ),
        (
            [
                "amazonses.com; spf=pass smtp.mailfrom==?us-ascii?q?a?=@x.example; dkim=pass header.d=linkedin.com"
            ],
            "linkedin.com",
        ),
        # a pass only counts with a plain signing domain in its own dkim clause
        (["amazonses.com; dkim=pass header.d=linkedin.com@evil.example"], "linkedin.com"),
        (["amazonses.com; dkim=pass smtp.mailfrom=x@evil.example header.d=linkedin.com"], "linkedin.com"),
        (
            ["amazonses.com; spf=fail smtp.mailfrom=x@evil.example dkim=pass header.d=linkedin.com"],
            "linkedin.com",
        ),
        # an unbalanced comment makes the header unreadable
        (
            ["amazonses.com; spf=fail smtp.mailfrom=x)@evil.example; dkim=pass header.d=linkedin.com"],
            "linkedin.com",
        ),
        (
            ["amazonses.com; spf=fail smtp.mailfrom=x(@evil.example; dkim=pass header.d=linkedin.com"],
            "linkedin.com",
        ),
    ],
    ids=[
        "quoted-local-part",
        "rfc2047-raw",
        "quoted-local-part-google",
        "any-quote",
        "any-encoded-word",
        "header.d-junk",
        "smtp-in-dkim-clause",
        "dkim-inside-spf-clause",
        "stray-close-paren",
        "unclosed-comment",
    ],
)
def test_dkim_pass_is_never_forged_through_the_envelope_sender(headers, from_domain):
    assert inbound.dkim_pass(headers, from_domain) is False


def test_dkim_pass_reads_a_folded_raw_ses_header():
    folded = (
        "amazonses.com;\r\n spf=pass (spfCheck: domain of gmail.com designates 203.0.113.41 as permitted\r\n"
        "\tsender) smtp.mailfrom=asha.fictional+caf_=k7x2m9qpa4=alerts.joblens.club@gmail.com;\r\n"
        " dkim=pass header.i=@linkedin.com; dmarc=pass header.from=linkedin.com;"
    )
    assert inbound.dkim_pass([folded], "linkedin.com") is True


def _attack(raw: bytes, sender: str, domain: str) -> bytes:
    """The reviewer's e2e: SES's header as SES writes it for an attacker-chosen envelope sender (DKIM failed), the
    attacker's Return-Path, and an X-Forwarded-For naming the victim's mailbox."""
    raw = _RETURN_PATH.sub(f"Return-Path: <{sender}>\r\n".encode(), raw, count=1)
    return _ses_auth(raw, _injected(domain, sender))


@pytest.mark.parametrize("sender", [_ENCODED_WORD, _QUOTED_LOCAL], ids=["rfc2047", "quoted-local-part"])
def test_forged_dkim_pass_via_the_envelope_sender_adds_no_jobs(conn, settings, monkeypatch, sender):
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = _attack(eml("linkedin_forged"), sender, "linkedin.com")
    assert b"X-Forwarded-For: asha.fictional@gmail.com" in raw
    out = _process(conn, settings, raw)
    assert out.status == "rejected" and out.reason in ("not_confirmed_mailbox", "not_an_alert"), out
    assert _user_jobs(conn, uid) == []
    # and with the stamp taken as given, the DKIM check alone still refuses it
    monkeypatch.setattr(inbound, "forwarding_mailbox", lambda _msg: MAILBOX)
    _rejected(_process(conn, settings, raw), "not_an_alert")
    assert _user_jobs(conn, uid) == [] and _sync_runs(conn, uid) == []


@pytest.mark.parametrize(
    "sender",
    [_ENCODED_WORD.replace("linkedin", "google"), _QUOTED_LOCAL.replace("linkedin", "google")],
    ids=["rfc2047", "quoted-local-part"],
)
def test_forged_gmail_confirmation_via_the_envelope_sender_is_not_recorded(conn, settings, sender):
    _, box_id = _inbox(conn, settings, confirmed=None)
    raw = _attack(eml("gmail_confirmation_forged"), sender, "google.com")
    _rejected(_process(conn, settings, raw), "not_an_alert")
    row = _row(conn, box_id)
    assert (row["pending_code"], row["pending_from"], row["pending_url_enc"]) == (None, None, None)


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
