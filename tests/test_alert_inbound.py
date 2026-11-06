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


# SES's prepended block, built header by header (AWS's documented order): Return-Path, Received (by inbound-smtp),
# X-SES-Spam-Verdict, X-SES-Virus-Verdict, Authentication-Results, X-SES-RECEIPT, X-SES-DKIM-SIGNATURE.
CAF = "asha.fictional+caf_=k7x2m9qpa4=alerts.joblens.club@gmail.com"
SES_RECEIVED = (
    "Received: from mail-sor-f41.google.com (mail-sor-f41.google.com [203.0.113.41]) by"
    f" inbound-smtp.ap-south-1.amazonaws.com with SMTP id fictional0inbound0id for {ADDR};"
    " Thu, 29 Oct 2026 06:31:02 +0000"
)


def _received(
    helo: str = "mail-sor-f41.google.com", rdns: str = "mail-sor-f41.google.com", ip: str = "203.0.113.41"
):
    """SES's Received in the real shape: `from <helo> (<rdns> [<ip>]) by inbound-smtp... with SMTP id ... for ...`."""
    return (
        f"Received: from {helo} ({rdns} [{ip}]) by inbound-smtp.ap-south-1.amazonaws.com with SMTP id"
        f" fictional0inbound0id for {ADDR}; Thu, 29 Oct 2026 06:31:02 +0000"
    )


_FIRST_HELO = re.compile(r"(?<![A-Za-z0-9.])(?:smtp\.)?helo=([^\s;()]+)", re.I)
_CLEAN_HELO = re.compile(r"^(?:[A-Za-z0-9.-]+|\[(?:IPv6:)?[0-9A-Fa-f:.]+\])$")


def _matching_received(ar: str) -> str:
    """SES's Received naming the clean HELO the Authentication-Results `ar` names first (fix D: they must agree), so
    a test of another rule voids (or passes) for that rule and not for a HELO mismatch; the default one otherwise."""
    m = _FIRST_HELO.search(ar)
    return _received(m.group(1)) if m and _CLEAN_HELO.match(m.group(1)) else SES_RECEIVED


SES_RECEIPT = [
    "X-SES-RECEIPT: AEFBQUFBQUFBQUFFZmljdGlvbmFsLXJlY2VpcHQtYmxvYg==",
    "X-SES-DKIM-SIGNATURE: a=rsa-sha256; q=dns/txt; b=RklDVElPTkFM; s=fictionalses2026; d=amazonses.com; v=1;",
]
VERDICTS = ["X-SES-Spam-Verdict: PASS", "X-SES-Virus-Verdict: PASS"]
AR_SMTP = (  # shape (a): the envelope sender inside the spf clause
    f"amazonses.com; spf=pass (spfCheck: domain of gmail.com designates 203.0.113.41 as permitted sender)"
    f" smtp.mailfrom={CAF}; dkim=pass header.i=@linkedin.com; dmarc=pass header.from=linkedin.com;"
)
AR_AWS = (  # shape (b), AWS's documented one: spf=pass client-ip=...; envelope-from=...; helo=...
    "amazonses.com; spf=pass (spfCheck: domain of gmail.com designates 203.0.113.41 as permitted sender)"
    f" client-ip=203.0.113.41; envelope-from={CAF}; helo=mail-sor-f41.google.com;"
    " dkim=pass header.i=@linkedin.com; dmarc=pass header.from=linkedin.com;"
)
_BLOCK_END = re.compile(rb"\A.*?^X-SES-DKIM-SIGNATURE:[^\r\n]*\r\n", re.S | re.M)


def _below(name: str = "linkedin_forwarded") -> bytes:
    """A fixture without SES's block: Gmail's forwarding headers and the original message."""
    raw = eml(name)
    m = _BLOCK_END.match(raw)
    assert m is not None
    return raw[m.end() :]


def _ses_mail(
    ar: str | list[str] | None = AR_SMTP,
    return_path: str | None = f"<{CAF}>",
    *,
    top: list[str] | tuple[str, ...] = (),
    received: str | None = SES_RECEIVED,
    verdicts: list[str] | tuple[str, ...] = tuple(VERDICTS),
    block_extra: list[str] | tuple[str, ...] = (),
    receipt: list[str] | tuple[str, ...] = tuple(SES_RECEIPT),
    below: list[str] | tuple[str, ...] = (),
    name: str = "linkedin_forwarded",
) -> bytes:
    """One SES object: `top`, then SES's block (Return-Path, Received, verdicts, Authentication-Results, extra), then
    `receipt` (X-SES-RECEIPT + X-SES-DKIM-SIGNATURE), then the sender's `below` headers and fixture `name`'s message.
    `received` defaults to SES's Received for Gmail's server (`from mail-sor-f41.google.com (`). Fix D: every helo= SES
    writes must equal that token, so a test of another rule with another HELO passes `_matching_received(ar)`."""
    lines = list(top)
    if return_path is not None:
        lines.append(f"Return-Path: {return_path}")
    if received is not None:
        lines.append(received)
    lines += list(verdicts)
    lines += [f"Authentication-Results: {v}" for v in ([ar] if isinstance(ar, str) else ar or [])]
    lines += list(block_extra) + list(receipt) + list(below)
    return "\r\n".join(lines).encode() + b"\r\n" + _below(name)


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


# a valid SES block (Return-Path, SES's Received, both verdicts, X-SES-RECEIPT) above whatever the test puts below it
_VERDICTS = ("\r\n".join([f"Return-Path: <{CAF}>", SES_RECEIVED, *VERDICTS, *SES_RECEIPT]) + "\r\n").encode()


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
    # fix round 2, ruling 4: a database failure is not the message's fault: "retry", so the poller keeps the object
    assert (out.status, out.reason, out.new) == ("retry", "error", 0)
    assert _user_jobs(conn, uid) == [] and _sync_runs(conn, uid) == []
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE owner_user_id = ?", (uid,)).fetchone()[0] == 0
    assert _row(conn, box_id)["last_mail_at"] is None
    assert not conn.in_transaction
    # the poller retries the object later and it goes through
    monkeypatch.setattr(inbound, "add_user_job_in_tx", real)
    assert _process(conn, settings, eml("linkedin_forwarded")).new == 4


@pytest.mark.parametrize(
    "exc",
    [
        sqlite3.OperationalError("database is locked"),
        sqlite3.DatabaseError("database disk image is malformed"),
    ],
    ids=["locked", "database-error"],
)
def test_a_failure_inside_the_transaction_is_retry_not_rejected(
    conn, settings, monkeypatch, caplog, ph_events, exc
):
    uid, box_id = _inbox(conn, settings)

    def boom(*_a, **_k):
        raise exc

    monkeypatch.setattr(inbound, "record_sync_run_in_tx", boom)
    caplog.set_level(logging.DEBUG)
    out = _process(conn, settings, eml("linkedin_forwarded"))
    assert out == inbound.Outcome("retry", "error", box_id, None, 0, 0)
    assert _user_jobs(conn, uid) == []
    assert type(exc).__name__ in caplog.text and str(exc) not in caplog.text
    assert ph_events.by("alerts_inbox_rejected") == []  # not a rejection: nothing to count yet
    # the retry took no quota: the message that finally goes through counts once
    assert _row(conn, box_id)["day_count"] == 0
    monkeypatch.undo()
    assert _process(conn, settings, eml("linkedin_forwarded")).new == 4
    assert _row(conn, box_id)["day_count"] == 1


def test_a_locked_database_anywhere_is_retry(conn, settings, monkeypatch):
    _, box_id = _inbox(conn, settings)

    def locked(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(inbound.inbox_store, "take_quota", locked)
    assert _process(conn, settings, eml("linkedin_forwarded")) == inbound.Outcome(
        "retry", "error", box_id, None, 0, 0
    )
    monkeypatch.setattr(inbound.inbox_store, "by_local_part", locked)
    assert _process(conn, settings, eml("linkedin_forwarded")) == inbound.Outcome(
        "retry", "error", None, None, 0, 0
    )


def test_a_failure_while_recording_a_confirmation_is_retry(conn, settings, monkeypatch):
    _, box_id = _inbox(conn, settings, confirmed=None)

    def locked(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(inbound.inbox_store, "record_pending", locked)
    out = _process(conn, settings, eml("gmail_confirmation"))
    assert (out.status, out.reason) == ("retry", "error")
    assert _row(conn, box_id)["pending_code"] is None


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
    # without a Return-Path there is no SES block at all (fix round 2, ruling 1): no verdicts either
    _rejected(
        _process(conn, settings, raw), "ses_verdict" if return_path is None else "not_confirmed_mailbox"
    )
    assert inbound.forwarding_mailbox(inbound._message(raw)) != MAILBOX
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


# -- SES's block: the only headers trusted (fix round 2, I-A1, I-A2, M-A1, Concern 1) -------------------------------


@pytest.mark.parametrize(
    ("fixture", "platform", "seen"),
    [
        ("linkedin_forwarded_aws", "linkedin", 4),
        ("naukri_forwarded_aws", "naukri", 3),
        ("indeed_forwarded_aws", "indeed", 2),
    ],
)
def test_aws_documented_envelope_from_shape_adds_the_jobs(conn, settings, fixture, platform, seen):
    # AWS documents `spf=pass (...) client-ip=<ip>; envelope-from=<sender>; helo=<host>;` for SES receiving.
    uid, box_id = _inbox(conn, settings)
    out = _process(conn, settings, eml(fixture))
    assert out == inbound.Outcome("jobs", None, box_id, platform, seen, seen)
    assert len(_user_jobs(conn, uid)) == seen


def test_aws_shape_stamp_names_the_forwarding_mailbox(conn, settings, monkeypatch):
    assert inbound.forwarding_mailbox(inbound._message(eml("linkedin_forwarded_aws"))) == MAILBOX
    other = inbound._message(eml("linkedin_other_mailbox_aws"))
    assert inbound.forwarding_mailbox(other) == "ravi.fictional@gmail.com"
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    _rejected(_process(conn, settings, eml("linkedin_other_mailbox_aws")), "not_confirmed_mailbox")
    assert _user_jobs(conn, uid) == []


def test_the_built_ses_mail_is_genuine_in_both_shapes(conn, settings):
    # the helper below builds a valid SES object: the negative tests change one thing at a time
    uid, _ = _inbox(conn, settings)
    assert _process(conn, settings, _ses_mail(AR_SMTP)).status == "jobs"
    assert _process(conn, settings, _ses_mail(AR_AWS)).status == "jobs"
    assert len(_user_jobs(conn, uid)) == 4


def test_a_sender_supplied_ses_result_below_the_block_is_ignored(conn, settings, monkeypatch):
    # I-A2: SES stored the object without its own Authentication-Results; the sender shipped an "amazonses.com" one
    # with spf=pass for the victim's +caf_ sender and a dkim=pass. Only the block above X-SES-RECEIPT counts.
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = _ses_mail(None, below=[f"Authentication-Results: {AR_SMTP}"])
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    monkeypatch.setattr(inbound, "forwarding_mailbox", lambda _msg: MAILBOX)
    _rejected(_process(conn, settings, raw), "not_an_alert")
    assert _user_jobs(conn, uid) == [] and _sync_runs(conn, uid) == []


def test_sender_supplied_verdicts_below_the_block_are_ignored(conn, settings, monkeypatch):
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    _rejected(_process(conn, settings, _ses_mail(verdicts=[], below=VERDICTS)), "ses_verdict")
    one = _ses_mail(verdicts=VERDICTS[:1], below=VERDICTS[1:])
    _rejected(_process(conn, settings, one), "ses_verdict")
    assert _user_jobs(conn, uid) == []


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(lambda: _ses_mail(receipt=[]), id="no-x-ses-receipt"),
        pytest.param(lambda: _ses_mail(receipt=SES_RECEIPT[1:]), id="only-x-ses-dkim-signature"),
        pytest.param(lambda: _ses_mail(top=[SES_RECEIVED], received=None), id="received-above-return-path"),
        pytest.param(lambda: _ses_mail(top=["X-Fictional: 1"]), id="other-header-first"),
        pytest.param(lambda: _ses_mail(return_path=None), id="no-return-path"),
        pytest.param(lambda: _ses_mail(received=None), id="no-ses-received"),
        pytest.param(
            lambda: _ses_mail(
                received=SES_RECEIVED.replace("inbound-smtp.ap-south-1.amazonaws.com", "mx.example")
            ),
            id="received-not-by-ses",
        ),
        pytest.param(lambda: _ses_mail(top=SES_RECEIPT[:1]), id="x-ses-receipt-on-top"),
    ],
)
def test_no_ses_block_means_no_verdicts(conn, settings, monkeypatch, raw):
    # Ruling 1: the block = the headers above the topmost X-SES-RECEIPT, starting with Return-Path and holding SES's
    # `Received ... by inbound-smtp.<region>.amazonaws.com`. Without it nothing is SES's: missing verdicts.
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    _rejected(_process(conn, settings, raw()), "ses_verdict")
    assert _user_jobs(conn, uid) == []


def test_the_block_ends_at_the_topmost_x_ses_receipt():
    # everything above the topmost X-SES-RECEIPT is SES's; a second X-SES-RECEIPT lower down moves nothing
    raw = _ses_mail(None, block_extra=["X-Fictional-Ses: 1", f"Authentication-Results: {AR_SMTP}"])
    assert inbound.forwarding_mailbox(inbound._message(raw)) == MAILBOX
    raw = _ses_mail(None, below=[f"Authentication-Results: {AR_SMTP}", *SES_RECEIPT])
    assert inbound.forwarding_mailbox(inbound._message(raw)) is None


def test_two_ses_results_inside_the_block_count_as_none(conn, settings, monkeypatch):
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = _ses_mail([AR_SMTP, AR_SMTP])
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    monkeypatch.setattr(inbound, "forwarding_mailbox", lambda _msg: MAILBOX)
    _rejected(_process(conn, settings, raw), "not_an_alert")
    assert _user_jobs(conn, uid) == []


@pytest.mark.parametrize("header", ["X-SES-Spam-Verdict", "X-SES-Virus-Verdict"])
def test_two_verdicts_of_a_kind_inside_the_block_count_as_none(conn, settings, monkeypatch, header):
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    _rejected(_process(conn, settings, _ses_mail(block_extra=[f"{header}: PASS"])), "ses_verdict")
    assert _user_jobs(conn, uid) == []


_SMUGGLED = "x;dkim=pass\theader.d=linkedin.com;@evil.example"


def test_unquoted_semicolon_and_tab_in_the_envelope_sender_never_forge_dkim(conn, settings, monkeypatch):
    # I-A1: if SES ever echoed such a sender unquoted, `;` + TAB would split a dkim=pass clause out of it. The
    # Return-Path is not one clean address, so nothing SES says is trusted.
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    ar = f"amazonses.com; spf=fail smtp.mailfrom={_SMUGGLED}; dkim=fail header.i=@evil.example;"
    raw = _ses_mail(ar, return_path=f"<{_SMUGGLED}>")
    monkeypatch.setattr(inbound, "forwarding_mailbox", lambda _msg: MAILBOX)
    _rejected(_process(conn, settings, raw), "not_an_alert")
    assert _user_jobs(conn, uid) == []
    assert inbound.dkim_pass(inbound._message(raw), "linkedin.com") is False


@pytest.mark.parametrize(
    "return_path",
    [
        "<asha.fictional+caf_=a,b@gmail.com>",
        "<asha.fictional+caf_=a(b)@gmail.com>",
        "<asha.fictional+caf_=a b@gmail.com>",
        '<asha.fictional+caf_="a"@gmail.com>',
        "<asha.fictional+caf_=a\\b@gmail.com>",
        "<asha.fictional+caf_=a=?b@gmail.com>",
        "<asha.fictional+caf_=a@b@gmail.com>",
        "<asha.fictional+caf_=a;b@gmail.com>",
        "<>",
        "<asha.fictional+caf_=zz@gmail.com",
        "<a@gmail.com>, <asha.fictional+caf_=zz@gmail.com>",
    ],
    ids=[
        "comma",
        "parens",
        "space",
        "quote",
        "backslash",
        "encoded-word",
        "two-at",
        "semicolon",
        "null",
        "unclosed",
        "two-addresses",
    ],
)
def test_a_return_path_that_is_not_one_clean_address_trusts_nothing(conn, settings, monkeypatch, return_path):
    # Ruling 2: SES's results are trusted only for a Return-Path that is one clean address; SES echoes the same
    # sender in its Authentication-Results, so the spf clause here carries exactly that text.
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    sender = return_path.strip("<>")
    raw = _ses_mail(AR_SMTP.replace(CAF, sender), return_path=return_path)
    msg = inbound._message(raw)
    assert inbound.forwarding_mailbox(msg) is None
    assert inbound.dkim_pass(msg, "linkedin.com") is False
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    assert _user_jobs(conn, uid) == []


def test_the_spf_sender_must_be_the_return_path_address_not_just_its_domain(conn, settings, monkeypatch):
    # M-A1: the Return-Path is a +caf_ sender on gmail.com, SES's spf=pass is for another one on gmail.com
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = _ses_mail(AR_SMTP, return_path="<asha.fictional+caf_=zz@gmail.com>")
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    raw = _ses_mail(AR_AWS, return_path="<asha.fictional+caf_=zz@gmail.com>")
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    assert _user_jobs(conn, uid) == []


def test_the_return_path_compares_case_insensitively():
    raw = _ses_mail(AR_SMTP, return_path=f"<{CAF.upper()}>")
    assert inbound.forwarding_mailbox(inbound._message(raw)) == MAILBOX
    raw = _ses_mail(AR_AWS, return_path=CAF)  # bare, without angle brackets
    assert inbound.forwarding_mailbox(inbound._message(raw)) == MAILBOX


@pytest.mark.parametrize(
    "ar",
    [
        # the Return-Path address also appears as another property's value
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dkim=pass header.i=@linkedin.com; dmarc=pass header.from={CAF};",
        # twice as the sender
        f"amazonses.com; spf=pass smtp.mailfrom={CAF} smtp.mailfrom={CAF}; dkim=pass header.i=@linkedin.com;",
        # both shapes at once
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; envelope-from={CAF}; dkim=pass header.i=@linkedin.com;",
        # two senders, the second another address
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; envelope-from=x@evil.example; dkim=pass header.i=@linkedin.com;",
        # no sender at all
        "amazonses.com; spf=pass client-ip=203.0.113.41; dkim=pass header.i=@linkedin.com;",
        # the sender is not the whole token value
        f"amazonses.com; spf=pass smtp.mailfrom=x{CAF}; dkim=pass header.i=@linkedin.com;",
    ],
    ids=["also-header.from", "twice", "mixed-shapes", "second-sender", "no-sender", "not-whole-token"],
)
def test_ses_results_need_the_return_path_as_the_one_sender_token(conn, settings, monkeypatch, ar):
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    msg = inbound._message(_ses_mail(ar))
    assert inbound.forwarding_mailbox(msg) is None
    assert inbound.dkim_pass(msg, "linkedin.com") is False
    _rejected(_process(conn, settings, _ses_mail(ar)), "not_confirmed_mailbox")
    assert _user_jobs(conn, uid) == []


_DKIM = " dkim=pass header.i=@linkedin.com; dmarc=pass header.from=linkedin.com;"


@pytest.mark.parametrize(
    ("ar", "stamped"),
    [
        (
            f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=mail-sor-f41.google.com;",
            True,
        ),
        (f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF};", True),
        (f"amazonses.com; spf=pass client-ip=2001:db8::41; envelope-from={CAF}; helo=h.example;", True),
        (f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.41; envelope-from=<{CAF}>;", True),
        # anything else in the spf clause
        (f"amazonses.com; spf=pass client-ip=203.0.113.41 smtp.helo=h; envelope-from={CAF};", False),
        (f"amazonses.com; spf=pass; envelope-from={CAF};", False),
        (f"amazonses.com; spf=pass client-ip=not-an-ip; envelope-from={CAF};", False),
        (
            f"amazonses.com; spf=pass client-ip=203.0.113.41 client-ip=203.0.113.42; envelope-from={CAF};",
            False,
        ),
        # envelope-from not in the very next clause, or not alone in it
        (f"amazonses.com; spf=pass client-ip=203.0.113.41; helo=h.example; envelope-from={CAF};", False),
        (f"amazonses.com; envelope-from={CAF}; spf=pass client-ip=203.0.113.41;", False),
        (f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF} helo=h.example;", False),
        # not a pass, or two spf clauses
        (f"amazonses.com; spf=softfail client-ip=203.0.113.41; envelope-from={CAF};", False),
        (
            f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; spf=fail client-ip=203.0.113.9;",
            False,
        ),
    ],
)
def test_the_aws_shape_is_accepted_only_exactly(ar, stamped):
    msg = inbound._message(_ses_mail(ar + _DKIM, received=_matching_received(ar)))
    assert inbound.forwarding_mailbox(msg) == (MAILBOX if stamped else None)


def test_dkim_pass_holds_in_the_aws_shape():
    assert inbound.dkim_pass(inbound._message(_ses_mail(AR_AWS)), "linkedin.com") is True
    assert inbound.dkim_pass(inbound._message(_ses_mail(AR_AWS)), "naukri.com") is False


# -- sender authentication -----------------------------------------------------------------------------------------


def _clauses_pass(values: list[str], from_domain: str) -> bool:
    """dkim_pass on the clause level, for Authentication-Results values as they sit in SES's block (raw): exactly one
    counts (two count as none), it must be amazonses.com's and safely readable."""
    if len(values) != 1:
        return False
    clauses = inbound._ses_clauses(values[0])
    return clauses is not None and inbound.dkim_clauses_pass(clauses, from_domain)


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
        # two inside SES's block count as none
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
    assert _clauses_pass(headers, from_domain) is ok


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
    assert _clauses_pass(headers, from_domain) is False


def test_dkim_pass_reads_a_folded_raw_ses_header():
    folded = (
        "amazonses.com;\r\n spf=pass (spfCheck: domain of gmail.com designates 203.0.113.41 as permitted\r\n"
        "\tsender) smtp.mailfrom=asha.fictional+caf_=k7x2m9qpa4=alerts.joblens.club@gmail.com;\r\n"
        " dkim=pass header.i=@linkedin.com; dmarc=pass header.from=linkedin.com;"
    )
    assert _clauses_pass([folded], "linkedin.com") is True
    raw = _ses_mail(folded.replace("\r\n", "\r\n"))  # the whole message too, folded inside SES's block
    assert inbound.dkim_pass(inbound._message(raw), "linkedin.com") is True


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


# -- final fix A, ruling 1: the client's HELO, copied unquoted into SES's Authentication-Results --------------------

_EVIL = "x@evil.example"


def _helo_attack(ar: str) -> bytes:
    """Gmail's confirmation (DKIM failed) sent by an attacker with envelope sender _EVIL and a crafted HELO."""
    return _ses_mail(ar, f"<{_EVIL}>", received=_matching_received(ar), name="gmail_confirmation_forged")


@pytest.mark.parametrize(
    "ar",
    [
        # P1: AWS shape, `helo=` clause
        f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL};"
        " helo=a;dkim=pass header.i=@google.com; dkim=fail header.i=@google.com; dmarc=fail header.from=google.com;",
        # P1b: smtp.mailfrom shape, `smtp.helo=` property
        f"amazonses.com; spf=fail smtp.mailfrom={_EVIL} smtp.helo=a;dkim=pass header.i=@google.com;"
        " dkim=fail header.i=@google.com;",
        # fix C, ruling 1 (reviewer probes A1-A3, scratch/fixabrev): the HELO opens a comment that a later
        # sender-controlled value (DKIM i=, dmarc header.from) closes, swallowing SES's real dkim clause
        f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL};"
        " helo=a;dkim=pass\theader.i=(; dkim=fail header.i=)@google.com; dmarc=fail header.from=google.com;",
        f"amazonses.com; spf=fail smtp.mailfrom={_EVIL} smtp.helo=a;dkim=pass\theader.i=(;"
        " dkim=fail header.i=)@google.com; dmarc=fail header.from=google.com;",
        f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL};"
        " helo=a;dkim=pass\theader.d=google.com\theader.s=(; dkim=fail header.i=@evil.example; dmarc=fail"
        " header.from=)x;",
        # fix C, ruling 2: several dkim clauses are allowed now, so the HELO's injected one sits next to the
        # attacker's real one (B1); a tab-only HELO cannot fake SES's `; ` separator either
        f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL};"
        " helo=a;dkim=pass header.i=@google.com; dkim=fail header.i=@evil.example;",
        f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL};"
        " helo=a;\tdkim=pass\theader.i=@google.com; dkim=fail header.i=@evil.example;",
        f"amazonses.com; spf=fail smtp.mailfrom={_EVIL} smtp.helo=a\t;dkim=pass\theader.i=@google.com;"
        " dkim=fail header.i=@evil.example;",
        # B3: a ';' inside a sender-chosen dkim value (i=, s=) glued to an injected adjacent dkim clause
        f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL}; helo=a;"
        " dkim=pass header.i=@evil.example;dkim=pass header.i=@google.com;",
        f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL}; helo=a;"
        " dkim=fail header.d=evil.example header.s=x;dkim=pass header.d=google.com;",
        # B2: a clause injected through the From header (dmarc header.from), after dmarc
        f"amazonses.com; spf=pass client-ip=203.0.113.9; envelope-from={_EVIL}; helo=a;"
        " dkim=fail header.i=@evil.example; dmarc=fail header.from=google.com;dkim=pass header.i=@google.com;",
    ],
    ids=[
        "helo-clause",
        "smtp.helo-property",
        "A1-comment-closed-by-header.i",
        "A2-smtp.helo-comment",
        "A3-comment-closed-by-header.from",
        "B1-helo-next-to-real-dkim",
        "helo-semicolon-tab",
        "smtp.helo-tab-semicolon",
        "B3-glued-in-header.i",
        "B3-glued-in-header.s",
        "B2-from-header-after-dmarc",
    ],
)
def test_a_helo_injected_dkim_pass_never_records_a_confirmation(conn, settings, ar):
    _, box_id = _inbox(conn, settings, confirmed=None)
    raw = _helo_attack(ar)
    assert inbound.dkim_pass(inbound._message(raw), "google.com") is False
    _rejected(_process(conn, settings, raw), "not_an_alert")
    row = _row(conn, box_id)
    assert (row["pending_code"], row["pending_from"], row["pending_url_enc"]) == (None, None, None)


@pytest.mark.parametrize(
    "ar",
    [
        f"amazonses.com; spf=pass client-ip=203.0.113.9; envelope-from={_EVIL}; helo=a;dkim=pass"
        " header.i=@google.com; dkim=fail header.i=@google.com;",
        # fix C: the reviewer's A1 (comment-spanning HELO)
        f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL};"
        " helo=a;dkim=pass\theader.i=(; dkim=fail header.i=)@google.com; dmarc=fail header.from=google.com;",
    ],
    ids=["helo-clause", "A1-comment-spanning-helo"],
)
def test_a_helo_injected_pass_never_overwrites_a_pending_confirmation(conn, settings, ar):
    _, box_id = _inbox(conn, settings, confirmed=None)
    assert _process(conn, settings, eml("gmail_confirmation")).status == "confirmation"
    _rejected(_process(conn, settings, _helo_attack(ar)), "not_an_alert")
    assert _row(conn, box_id)["pending_code"] == "123456789"


def test_the_comment_spanning_helo_e2e_records_no_confirmation(conn, settings):
    # fix C, ruling 1: the reviewer's e2e (scratch/fixabrev/e2e.py): recipient from the poller, then the processor
    from joblens.alerts import poller

    _, box_id = _inbox(conn, settings, confirmed=None)
    ar = (
        f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL};"
        " helo=a;dkim=pass\theader.i=(; dkim=fail header.i=)@google.com; dmarc=fail header.from=google.com;"
    )
    raw = _helo_attack(ar)
    rcpts = poller.recipients_from(raw, "alerts.joblens.club")
    assert rcpts == [ADDR]
    _rejected(inbound.process_message(conn, settings, raw, rcpts, NOW), "not_an_alert")
    row = _row(conn, box_id)
    assert (row["pending_code"], row["pending_from"], row["pending_url_enc"]) == (None, None, None)


_GOOD_DKIM = "dkim=pass header.i=@linkedin.com; dmarc=pass header.from=linkedin.com;"


@pytest.mark.parametrize(
    "ar",
    [
        # a dkim clause smuggled in through the HELO (raw: the HELO runs on past its ';'), in both shapes
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a;"
        "dkim=pass header.i=@linkedin.com; dkim=fail header.i=@linkedin.com;",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF} smtp.helo=a;dkim=pass header.i=@linkedin.com;"
        " dkim=fail header.i=@linkedin.com;",
        # fix C, ruling 1: a comment holding ';' or '=', or a nested one, voids everything (SES's own
        # spfCheck comment has neither)
        f"amazonses.com; spf=pass (spfCheck: a; b) smtp.mailfrom={CAF}; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass (spfCheck: a=b) smtp.mailfrom={CAF}; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass (spfCheck: a (b) c) smtp.mailfrom={CAF}; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dkim=pass (x=y) header.i=@linkedin.com;",
        # fix C, ruling 1: every HELO is checked raw: it ends at '; ', whitespace or the end, no parenthesis
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a(; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a(b); {_GOOD_DKIM}",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF} smtp.helo=a); {_GOOD_DKIM}",
        # fix C: SES separates clauses with '; ' (or a fold): a ';' glued to the next text came from the sender
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a;{_GOOD_DKIM}",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a;\t{_GOOD_DKIM}",
        # fix C, ruling 2: the dkim clauses must be adjacent, dmarc at most once and last
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; dkim=fail header.i=@x.example;"
        f" helo=a; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; {_GOOD_DKIM} dkim=fail header.i=@x.example;",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dmarc=pass header.from=linkedin.com;"
        " dkim=pass header.i=@linkedin.com;",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; {_GOOD_DKIM} helo=a;",
        # probe B2: a dkim clause injected through the From header (dmarc header.from)
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a;"
        " dkim=fail header.i=@evil.example; dmarc=fail header.from=linkedin.com;dkim=pass header.i=@linkedin.com;",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a;"
        " dkim=fail header.i=@evil.example; dmarc=fail header.from=linkedin.com; dkim=pass header.i=@linkedin.com;",
        # fix C, ruling 2: header.i, header.d and header.from must be clean
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dkim=pass header.i=a!b@linkedin.com;",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dkim=pass header.i=linkedin.com;",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dkim=pass header.i=@linkedin.com/x;",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dkim=pass header.d=linkedin.com,x.example;",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dkim=pass header.d=@linkedin.com;",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dkim=pass header.i=@linkedin.com;"
        " dmarc=pass header.from=x@linkedin.com;",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dkim=pass header.i=@linkedin.com;"
        " dmarc=pass header.from=linkedin.com:x;",
        # no spf clause at all, or two
        f"amazonses.com; envelope-from={CAF}; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; spf=fail smtp.helo=a; {_GOOD_DKIM}",
        # no dkim clause
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dmarc=pass header.from=linkedin.com;",
        # a repeated clause of another kind
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; {_GOOD_DKIM} dmarc=pass header.from=linkedin.com;",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a; helo=b; {_GOOD_DKIM}",
        # a clause head SES never writes
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; arc=pass; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; x=1; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; header.d=linkedin.com; {_GOOD_DKIM}",
        # HELO text spilling into its clause or into the spf clause
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a header.d=x; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF} smtp.helo=a dkim=pass; {_GOOD_DKIM}",
        # a HELO that is not one clean hostname or IP literal
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a_b.example; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a,b; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=[203.0.113.41]x; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF} smtp.helo=a@b.example; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF} smtp.helo=a=b; {_GOOD_DKIM}",
    ],
    ids=[
        "helo-injected-dkim-aws",
        "helo-injected-dkim-smtp",
        "comment-semicolon",
        "comment-equals",
        "comment-nested",
        "comment-equals-in-dkim",
        "helo-open-paren",
        "helo-comment",
        "smtp.helo-close-paren",
        "semicolon-glued",
        "semicolon-tab",
        "dkim-not-adjacent",
        "dkim-after-dmarc",
        "dmarc-before-dkim",
        "helo-after-dmarc",
        "B2-from-header-glued",
        "B2-from-header-spaced",
        "header.i-junk",
        "header.i-no-at",
        "header.i-slash",
        "header.d-comma",
        "header.d-at",
        "header.from-address",
        "header.from-colon",
        "no-spf",
        "two-spf",
        "no-dkim",
        "two-dmarc",
        "two-helo",
        "arc-head",
        "unknown-head",
        "property-as-head",
        "helo-clause-extra-token",
        "spf-clause-extra-token",
        "helo-underscore",
        "helo-comma",
        "helo-ip-literal-junk",
        "helo-empty",
        "smtp.helo-at",
        "smtp.helo-equals",
    ],
)
def test_ses_results_are_void_unless_every_clause_is_ses_shaped(conn, settings, monkeypatch, ar):
    # Fix C: one spf clause, one or more ADJACENT dkim clauses, dmarc at most once and last, only SES's clause heads
    # and none repeated but dkim, every HELO one clean host checked raw, clean header.i/d/from, no comment with ';' /
    # '=' / nesting: else nothing SES says counts (no DKIM pass, no stamp)
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = _ses_mail(
        ar, received=_matching_received(ar)
    )  # fix D: the HELO agrees, so the rule under test voids
    msg = inbound._message(raw)
    assert inbound.dkim_pass(msg, "linkedin.com") is False
    assert inbound.forwarding_mailbox(msg) is None
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    assert _user_jobs(conn, uid) == []


@pytest.mark.parametrize(
    "ar",
    [
        AR_SMTP,
        AR_AWS,
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=[203.0.113.41]; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=[IPv6:2001:db8::41]; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass smtp.mailfrom={CAF} smtp.helo=mail-sor-f41.google.com; {_GOOD_DKIM}",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=MAIL-SOR-F41.Google.COM;"
        " dkim=pass header.d=linkedin.com; dmarc=pass header.from=linkedin.com"
        " policy.dmarc=none;",
        # fix C, ruling 2: an ESP double-signs (one dkim clause per signature, adjacent), in both shapes
        f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dkim=pass header.i=@linkedin.com;"
        " dkim=pass header.i=@amazonses.com; dmarc=pass header.from=linkedin.com;",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=mail-sor-f41.google.com;"
        " dkim=pass header.i=@sendgrid.net; dkim=pass header.i=@linkedin.com; dmarc=pass header.from=linkedin.com;",
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=mail-sor-f41.google.com;"
        " dkim=fail header.d=x.example; dkim=pass header.d=linkedin.com; dkim=none;",
        # folded, the helo= value at the end of a line
        f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=mail-sor-f41.google.com;\r\n"
        " dkim=pass header.i=@linkedin.com;\r\n\tdkim=pass header.i=jobs+x=y@linkedin.com; dmarc=pass"
        " header.from=linkedin.com",
    ],
    ids=[
        "smtp-shape",
        "aws-shape",
        "helo-ipv4-literal",
        "helo-ipv6-literal",
        "smtp.helo-host",
        "properties",
        "double-signed-smtp",
        "double-signed-aws",
        "three-dkim-no-dmarc",
        "folded-multi-dkim",
    ],
)
def test_genuine_ses_results_still_count(conn, settings, ar):
    uid, _ = _inbox(conn, settings)
    raw = _ses_mail(ar, received=_matching_received(ar))  # fix D: SES's Received names the same HELO
    msg = inbound._message(raw)
    assert inbound.dkim_pass(msg, "linkedin.com") is True
    assert inbound.forwarding_mailbox(msg) == MAILBOX
    assert _process(conn, settings, raw).status == "jobs"
    assert len(_user_jobs(conn, uid)) == 4


# -- final fix A, ruling 2: bare CR / bare LF in SES's block (e.g. through the HELO) -------------------------------

_REAL_FAIL_AR = f"amazonses.com; spf=fail smtp.mailfrom={CAF}; dkim=fail header.i=@linkedin.com;"


def _bare_in_received_spf(nl: str) -> bytes:
    """The reviewer's crlf_spf probe: a HELO with a bare CR or LF in SES's Received-SPF forging a whole SES block."""
    spf = (
        f"Received-SPF: fail (spfCheck: ...) client-ip=198.51.100.7; envelope-from={CAF}; helo=evil"
        f"{nl}Authentication-Results: {AR_SMTP}{nl}X-SES-RECEIPT: forged;"
    )
    return _ses_mail([], f"<{CAF}>", block_extra=[spf, f"Authentication-Results: {_REAL_FAIL_AR}"])


def _bare_in_ses_received(nl: str) -> bytes:
    """Probe P2: the same through SES's Received (`from <helo>`)."""
    inj = (
        "\nX-SES-Spam-Verdict: PASS\nX-SES-Virus-Verdict: PASS\nReceived: by inbound-smtp.ap-south-1.amazonaws.com x"
        f"\nAuthentication-Results: {AR_SMTP}\nX-SES-RECEIPT: forged"
    ).replace("\n", nl)
    rcv = (
        f"Received: from evil{inj} (evil [198.51.100.7]) by inbound-smtp.ap-south-1.amazonaws.com with SMTP id z"
        f" for {ADDR}; Thu, 29 Oct 2026 06:31:02 +0000"
    )
    return _ses_mail(_REAL_FAIL_AR, f"<{CAF}>", received=rcv)


@pytest.mark.parametrize("nl", ["\r", "\n"], ids=["bare-CR", "bare-LF"])
@pytest.mark.parametrize(
    "build", [_bare_in_received_spf, _bare_in_ses_received], ids=["received-spf", "received"]
)
def test_a_bare_cr_or_lf_in_the_ses_block_means_no_block(conn, settings, monkeypatch, nl, build):
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = build(nl)
    msg = inbound._message(raw)
    assert inbound.dkim_pass(msg, "linkedin.com") is False
    assert inbound.forwarding_mailbox(msg) is None
    assert inbound._verdict_failed(msg) is True
    _rejected(_process(conn, settings, raw), "ses_verdict")
    assert _user_jobs(conn, uid) == []


def test_a_cr_in_an_lf_only_ses_block_means_no_block(conn, settings, monkeypatch):
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = _ses_mail(AR_SMTP).replace(b"\r\n", b"\n").replace(b"from mail-sor-f41", b"from mail-sor\r-f41", 1)
    _rejected(_process(conn, settings, raw), "ses_verdict")
    assert _user_jobs(conn, uid) == []


@pytest.mark.parametrize(
    "fixture",
    [
        "linkedin_forwarded",
        "linkedin_forwarded_aws",
        "naukri_forwarded_aws",
        "indeed_forwarded",
        "indeed_forwarded_aws",
    ],
)
@pytest.mark.parametrize("style", ["crlf", "lf"])
def test_genuine_mail_in_one_line_ending_style_still_counts(conn, settings, fixture, style):
    uid, _ = _inbox(conn, settings)
    raw = eml(fixture)
    assert b"\r\n" in raw  # the fixtures are CRLF throughout
    if style == "lf":
        raw = raw.replace(b"\r\n", b"\n")
        assert b"\r" not in raw
    assert _process(conn, settings, raw).status == "jobs"
    assert _user_jobs(conn, uid)


def test_a_bare_lf_below_the_ses_block_does_not_matter(conn, settings):
    uid, _ = _inbox(conn, settings)
    raw = eml("linkedin_forwarded").replace(b"X-Forwarded-To: ", b"X-Fictional: a\nX-Forwarded-To: ", 1)
    assert _process(conn, settings, raw).status == "jobs"
    assert len(_user_jobs(conn, uid)) == 4


def test_a_genuine_lf_only_confirmation_is_recorded(conn, settings):
    _, box_id = _inbox(conn, settings, confirmed=None)
    raw = eml("gmail_confirmation").replace(b"\r\n", b"\n")
    assert _process(conn, settings, raw).status == "confirmation"
    assert _row(conn, box_id)["pending_code"] == "123456789"


# -- final fix A, ruling 4: which exceptions are the database's (retry) and which the message's (error) ------------


@pytest.mark.parametrize(
    "exc",
    [ValueError("bad job asha.fictional@gmail.com"), sqlite3.IntegrityError("UNIQUE constraint failed")],
    ids=["value-error", "integrity-error"],
)
def test_a_poison_message_inside_the_transaction_is_rejected_not_retried(
    conn, settings, monkeypatch, caplog, ph_events, exc
):
    uid, box_id = _inbox(conn, settings)

    def boom(*_a, **_k):
        raise exc

    monkeypatch.setattr(inbound, "add_user_job_in_tx", boom)
    caplog.set_level(logging.DEBUG)
    out = _process(conn, settings, eml("linkedin_forwarded"))
    assert out == inbound.Outcome("rejected", "error", box_id, None, 0, 0)
    assert _user_jobs(conn, uid) == [] and _sync_runs(conn, uid) == []
    assert _row(conn, box_id)["day_count"] == 0  # rolled back with the rest
    assert not conn.in_transaction
    assert type(exc).__name__ in caplog.text and str(exc) not in caplog.text and MAILBOX not in caplog.text
    assert [e["properties"]["reason"] for e in ph_events.by("alerts_inbox_rejected")] == ["error"]


def test_a_poison_confirmation_inside_the_transaction_is_rejected(conn, settings, monkeypatch):
    _, box_id = _inbox(conn, settings, confirmed=None)

    def boom(*_a, **_k):
        raise ValueError("bad")

    monkeypatch.setattr(inbound.inbox_store, "record_pending", boom)
    out = _process(conn, settings, eml("gmail_confirmation"))
    assert (out.status, out.reason) == ("rejected", "error")
    assert _row(conn, box_id)["pending_code"] is None


@pytest.mark.parametrize(
    ("exc", "status"),
    [
        (sqlite3.OperationalError("disk I/O error"), "retry"),
        (sqlite3.DatabaseError("database disk image is malformed"), "retry"),
        (sqlite3.IntegrityError("constraint"), "rejected"),
        (ValueError("x"), "rejected"),
    ],
    ids=["operational", "database", "integrity", "value"],
)
def test_outside_the_transaction_only_database_errors_are_retry(conn, settings, monkeypatch, exc, status):
    _inbox(conn, settings)

    def boom(*_a, **_k):
        raise exc

    monkeypatch.setattr(inbound.inbox_store, "by_local_part", boom)
    assert _process(conn, settings, eml("linkedin_forwarded")) == inbound.Outcome(
        status, "error", None, None, 0, 0
    )


# -- fix D, ruling 1: every HELO SES writes must equal the token in its Received `from <helo> (` --------------------

# The reviewer's H1-H3 (scratch/fixCrev/probe.py): a HELO with SPACES leaves a clean `helo=a;` in SES's
# Authentication-Results and an injected dkim clause right next to SES's real one. SES writes the same HELO verbatim
# into its Received (`from <helo> (<rdns> [<ip>]) by inbound-smtp...`), where it is not one clean token.
_H_HELO = "a; dkim=pass header.i=@google.com"
_H1 = (
    f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL};"
    " helo=a; dkim=pass header.i=@google.com; dkim=fail header.i=@evil.example; dmarc=fail header.from=google.com;"
)
_H2 = (
    f"amazonses.com; spf=fail (spfCheck: x) smtp.mailfrom={_EVIL} smtp.helo=a; dkim=pass header.i=@google.com;"
    " dkim=fail header.i=@evil.example; dmarc=fail header.from=google.com;"
)
_H3 = (
    f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL};"
    " helo=a;\r\n dkim=pass header.i=@google.com; dkim=fail header.i=@evil.example; dmarc=fail header.from=google.com;"
)
# the same with the HELO opening a comment SES's Received then closes: `from a (x); dkim=... (evil [ip]) by ...`
_H_COMMENT_HELO = "a (x); dkim=pass header.i=@google.com"
_H4 = (
    f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL};"
    " helo=a (x); dkim=pass header.i=@google.com; dkim=fail header.i=@evil.example; dmarc=fail header.from=google.com;"
)
_H5 = (
    f"amazonses.com; spf=fail (spfCheck: x) smtp.mailfrom={_EVIL} smtp.helo=a (x); dkim=pass header.i=@google.com;"
    " dkim=fail header.i=@evil.example; dmarc=fail header.from=google.com;"
)


def _h_attack(ar: str, helo: str) -> bytes:
    """Gmail's confirmation (DKIM failed) from the attacker's server: SES's Received names the attacker's HELO."""
    received = _received(helo, "evil.example", "203.0.113.9")
    return _ses_mail(ar, f"<{_EVIL}>", received=received, name="gmail_confirmation_forged")


_H_CASES = [
    pytest.param(_H1, _H_HELO, id="H1-aws-helo"),
    pytest.param(_H2, _H_HELO, id="H2-smtp.helo"),
    pytest.param(_H3, _H_HELO, id="H3-folded"),
    pytest.param(_H4, _H_COMMENT_HELO, id="H4-helo-comment-aws"),
    pytest.param(_H5, _H_COMMENT_HELO, id="H5-helo-comment-smtp"),
]


@pytest.mark.parametrize(("ar", "helo"), _H_CASES)
def test_a_helo_with_spaces_never_records_a_confirmation(conn, settings, ar, helo):
    _, box_id = _inbox(conn, settings, confirmed=None)
    raw = _h_attack(ar, helo)
    msg = inbound._message(raw)
    assert inbound.ses_results(msg) is None
    assert inbound.dkim_pass(msg, "google.com") is False
    _rejected(_process(conn, settings, raw), "not_an_alert")
    row = _row(conn, box_id)
    assert (row["pending_code"], row["pending_from"], row["pending_url_enc"]) == (None, None, None)


@pytest.mark.parametrize(("ar", "helo"), _H_CASES)
def test_a_helo_with_spaces_e2e_records_no_confirmation(conn, settings, ar, helo):
    # the reviewer's e2e: the poller picks the recipient from SES's Received, then the processor
    from joblens.alerts import poller

    _, box_id = _inbox(conn, settings, confirmed=None)
    raw = _h_attack(ar, helo)
    rcpts = poller.recipients_from(raw, "alerts.joblens.club")
    assert rcpts == [ADDR]
    _rejected(inbound.process_message(conn, settings, raw, rcpts, NOW), "not_an_alert")
    row = _row(conn, box_id)
    assert (row["pending_code"], row["pending_from"], row["pending_url_enc"]) == (None, None, None)


@pytest.mark.parametrize(("ar", "helo"), _H_CASES[:2])
def test_a_helo_with_spaces_never_overwrites_a_pending_confirmation(conn, settings, ar, helo):
    _, box_id = _inbox(conn, settings, confirmed=None)
    assert _process(conn, settings, eml("gmail_confirmation")).status == "confirmation"
    _rejected(_process(conn, settings, _h_attack(ar, helo)), "not_an_alert")
    assert _row(conn, box_id)["pending_code"] == "123456789"


_RCV_TAIL = (
    f" by inbound-smtp.ap-south-1.amazonaws.com with SMTP id fictional0inbound0id for {ADDR};"
    " Thu, 29 Oct 2026 06:31:02 +0000"
)


@pytest.mark.parametrize(
    ("ar", "received"),
    [
        # the HELO in the Authentication-Results is not the token SES's Received names
        (AR_AWS, _received("mail-sor-f42.google.com")),
        (AR_AWS, _received("mail-sor-f41.google.com.evil.example")),
        (
            f"amazonses.com; spf=pass smtp.mailfrom={CAF} smtp.helo=mail-sor-f41.google.com; {_GOOD_DKIM}",
            _received("a.example"),
        ),
        (
            f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=[203.0.113.41]; {_GOOD_DKIM}",
            _received("[203.0.113.42]"),
        ),
        # SES's Received is not `from <one clean token> (`: no helo= in the AR, still void
        (AR_SMTP, _received("a; b")),
        (AR_SMTP, _received("a b")),
        (AR_SMTP, _received("a;")),
        (AR_SMTP, _received("a_b.example")),
        (AR_SMTP, _received("[203.0.113.41]x")),
        (
            AR_SMTP,
            "Received: from  mail-sor-f41.google.com (mail-sor-f41.google.com [203.0.113.41])" + _RCV_TAIL,
        ),
        (
            AR_SMTP,
            "Received: from mail-sor-f41.google.com  (mail-sor-f41.google.com [203.0.113.41])" + _RCV_TAIL,
        ),
        (
            AR_SMTP,
            "Received: from mail-sor-f41.google.com\t(mail-sor-f41.google.com [203.0.113.41])" + _RCV_TAIL,
        ),
        (
            AR_SMTP,
            "Received: from mail-sor-f41.google.com(mail-sor-f41.google.com [203.0.113.41])" + _RCV_TAIL,
        ),
        (AR_SMTP, "Received: from (mail-sor-f41.google.com [203.0.113.41])" + _RCV_TAIL),
        (AR_SMTP, "Received: from mail-sor-f41.google.com" + _RCV_TAIL),
        (AR_SMTP, "Received:" + _RCV_TAIL),
        (
            AR_SMTP,
            "Received: x from mail-sor-f41.google.com (mail-sor-f41.google.com [203.0.113.41])" + _RCV_TAIL,
        ),
        # the AR's HELO equals the token but runs on into a comment (`helo=a (x)`): the HELO had a space
        (
            f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=a (x); {_GOOD_DKIM}",
            _received("a"),
        ),
        (f"amazonses.com; spf=pass smtp.mailfrom={CAF} smtp.helo=a (x); {_GOOD_DKIM}", _received("a")),
    ],
    ids=[
        "aws-helo-other-host",
        "aws-helo-prefix",
        "smtp.helo-other-host",
        "helo-other-ip-literal",
        "received-semicolon-space",
        "received-two-words",
        "received-semicolon-glued",
        "received-underscore",
        "received-ip-literal-junk",
        "received-two-spaces-before",
        "received-two-spaces-after",
        "received-tab",
        "received-no-space",
        "received-no-token",
        "received-no-paren",
        "received-no-from",
        "received-from-not-first",
        "aws-helo-then-comment",
        "smtp.helo-then-comment",
    ],
)
def test_ses_results_are_void_unless_every_helo_is_the_received_token(
    conn, settings, monkeypatch, ar, received
):
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    raw = _ses_mail(ar, received=received)
    msg = inbound._message(raw)
    assert inbound.dkim_pass(msg, "linkedin.com") is False
    assert inbound.forwarding_mailbox(msg) is None
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    assert _user_jobs(conn, uid) == []


@pytest.mark.parametrize(
    "spf_helo",
    ["mail-sor-f42.google.com", "a", "a; dkim=pass header.i=@linkedin.com", ""],
    ids=["other-host", "other-word", "injected", "empty"],
)
def test_ses_results_are_void_when_received_spf_names_another_helo(conn, settings, monkeypatch, spf_helo):
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    spf = (
        "Received-SPF: pass (spfCheck: domain of gmail.com designates 203.0.113.41 as permitted sender)"
        f" client-ip=203.0.113.41; envelope-from={CAF}; helo={spf_helo};"
    )
    raw = _ses_mail(AR_AWS, verdicts=[*VERDICTS, spf])
    msg = inbound._message(raw)
    assert inbound.dkim_pass(msg, "linkedin.com") is False
    assert inbound.forwarding_mailbox(msg) is None
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    assert _user_jobs(conn, uid) == []


_SPF_OK = (
    "Received-SPF: pass (spfCheck: domain of gmail.com designates 203.0.113.41 as permitted sender)"
    f" client-ip=203.0.113.41; envelope-from={CAF}; helo=mail-sor-f41.google.com;"
)


@pytest.mark.parametrize(
    ("ar", "received", "extra"),
    [
        (AR_AWS, SES_RECEIVED, []),
        (AR_AWS, SES_RECEIVED, [_SPF_OK]),
        (AR_SMTP, SES_RECEIVED, [_SPF_OK]),  # no helo= in the AR at all
        (AR_SMTP, _received("a.example"), []),
        # case-insensitive
        (
            AR_AWS.replace("helo=mail-sor-f41.google.com", "helo=MAIL-SOR-F41.Google.COM"),
            SES_RECEIVED,
            [_SPF_OK],
        ),
        (AR_AWS, _received("Mail-Sor-F41.GOOGLE.com"), []),
        # IP literals
        (
            f"amazonses.com; spf=pass client-ip=203.0.113.41; envelope-from={CAF}; helo=[203.0.113.41]; {_GOOD_DKIM}",
            _received("[203.0.113.41]"),
            [],
        ),
        (
            f"amazonses.com; spf=pass smtp.mailfrom={CAF} smtp.helo=[IPv6:2001:db8::41]; {_GOOD_DKIM}",
            _received("[IPv6:2001:db8::41]"),
            [],
        ),
        # double-signed, both shapes
        (
            f"amazonses.com; spf=pass smtp.mailfrom={CAF} smtp.helo=mail-sor-f41.google.com;"
            " dkim=pass header.i=@linkedin.com; dkim=pass header.i=@amazonses.com; dmarc=pass header.from=linkedin.com;",
            SES_RECEIVED,
            [_SPF_OK],
        ),
        (
            AR_AWS.replace("; dmarc", "; dkim=pass header.i=@amazonses.com; dmarc"),
            SES_RECEIVED,
            [_SPF_OK],
        ),
        # SES's Received folded after the `from <helo> (<rdns> [<ip>])`
        (
            AR_AWS,
            "Received: from mail-sor-f41.google.com (mail-sor-f41.google.com [203.0.113.41])\r\n"
            f" by inbound-smtp.ap-south-1.amazonaws.com with SMTP id fictional0inbound0id\r\n for {ADDR};"
            " Thu, 29 Oct 2026 06:31:02 +0000",
            [_SPF_OK],
        ),
        # AR folded after the helo clause
        (
            AR_AWS.replace("helo=mail-sor-f41.google.com; ", "helo=mail-sor-f41.google.com;\r\n "),
            SES_RECEIVED,
            [],
        ),
    ],
    ids=[
        "aws",
        "aws-received-spf",
        "smtp-no-helo",
        "smtp-no-helo-other-received",
        "aws-helo-upper",
        "received-upper",
        "ipv4-literal",
        "ipv6-literal",
        "double-signed-smtp",
        "double-signed-aws",
        "received-folded",
        "ar-folded",
    ],
)
@pytest.mark.parametrize("style", ["crlf", "lf"])
def test_genuine_ses_results_with_the_received_token_still_count(conn, settings, ar, received, extra, style):
    uid, _ = _inbox(conn, settings)
    raw = _ses_mail(ar, received=received, verdicts=[*VERDICTS, *extra])
    if style == "lf":
        raw = raw.replace(b"\r\n", b"\n")
    msg = inbound._message(raw)
    assert inbound.dkim_pass(msg, "linkedin.com") is True
    assert inbound.forwarding_mailbox(msg) == MAILBOX
    assert _process(conn, settings, raw).status == "jobs"
    assert len(_user_jobs(conn, uid)) == 4


@pytest.mark.parametrize("name", ["gmail_confirmation", "gmail_confirmation_second"])
def test_the_fixtures_received_line_has_the_real_shape(name):
    # fix D: `Received: from <helo> (<rdns> [<ip>]) by inbound-smtp.<region>.amazonaws.com with SMTP id <id> for
    # <rcpt>; <date>`, the helo equal to every helo= in Received-SPF / Authentication-Results
    for fixture in (
        name,
        "linkedin_forwarded",
        "linkedin_forwarded_aws",
        "indeed_forwarded_aws",
        "naukri_forwarded",
    ):
        raw = eml(fixture)
        assert re.search(
            rb"^Received: from mail-sor-f41\.google\.com \(mail-sor-f41\.google\.com \[203\.0\.113\.41\]\) by"
            rb" inbound-smtp\.ap-south-1\.amazonaws\.com with SMTP id \S+ for \S+@alerts\.joblens\.club; ",
            raw,
            re.M,
        )
        assert inbound.ses_results(inbound._message(raw)) is not None


# -- fix E, ruling 1-3: a dkim clause is exactly `dkim=<result> header.i=@<d>` or `dkim=<result> header.d=<d>` -------

# The reviewer's D1-D4 / C1-C8 (scratch/fixDrev/probe.py, probe2.py): the attacker signs with its own d=evil.example
# and an i= with SPACES (`@google.com header.s=x.evil.example`), which SES copies raw into its dkim clause, so it reads
# `dkim=pass header.i=@google.com header.s=x.evil.example`. Real SES writes exactly `dkim=<result> header.i=@<domain>`
# (AWS docs): one property, no comment. Every case has SES's Received naming the same HELO (`_matching_received`), so
# it voids for the dkim rule, not for a HELO mismatch.
_E_AWS = f"amazonses.com; spf=pass (spfCheck: x) client-ip=203.0.113.9; envelope-from={_EVIL}; helo=mx.evil.example;"
_E_SMTP = f"amazonses.com; spf=fail (spfCheck: x) smtp.mailfrom={_EVIL} smtp.helo=mx.evil.example;"
_E_DMARC = " dmarc=fail header.from=google.com;"
_E_DKIM = [
    pytest.param(" dkim=pass header.i=@google.com header.s=x.evil.example;", id="D1-header.s"),
    pytest.param(" dkim=pass header.i=@google.com header.b=x.evil.example;", id="D2-header.b"),
    pytest.param(" dkim=pass header.i=@google.com header.d=x.evil.example;", id="D3-second-signer-header.d"),
    pytest.param(" dkim=pass header.i=@google.com policy.x=x.evil.example;", id="D4-policy.x"),
    pytest.param(" dkim=pass header.d=google.com header.d=x.evil.example;", id="two-header.d"),
    pytest.param(" dkim=pass header.i=@google.com header.i=@google.com;", id="two-header.i"),
    pytest.param(" dkim=pass header.i=@google.com\tpolicy.a=x.evil.example;", id="C3-tab-before-extra"),
    pytest.param(" dkim=pass header.i=@google.com\r\n header.s=x.evil.example;", id="C4-fold-before-extra"),
    pytest.param(" dkim=pass header.i=@Google.COM. header.s=x.evil.example;", id="C6-upper-trailing-dot"),
    pytest.param(
        " dkim=pass header.i=@xn--ggle-0nda.com header.b=x.evil.example;", id="C7-punycode-header.b"
    ),
    pytest.param(
        " dkim=fail header.i=@evil.example; dkim=pass header.i=@google.com header.b=x.evil.example;",
        id="C8-dkim-fail-first",
    ),
    # ruling 2: a comment inside a dkim clause, or right after its value before the ';'
    pytest.param(" dkim=pass header.i=@google.com (x.evil.example);", id="C1-comment-after-value"),
    pytest.param(" dkim=pass header.i=@google.com(x.evil.example);", id="C5-comment-glued-to-value"),
    pytest.param(" dkim=pass header.i=@google.com (x) a.evil.example;", id="C2-comment-then-text"),
    pytest.param(" dkim=pass (x) header.i=@google.com;", id="comment-before-property"),
    pytest.param(" (x) dkim=pass header.i=@google.com;", id="comment-before-head"),
    pytest.param(" dkim=pass header.i=@google.com ();", id="empty-comment"),
    # ruling 1: no fold inside a dkim clause, no empty value, no clause without its one property
    pytest.param(" dkim=pass\r\n header.i=@google.com;", id="fold-inside-clause"),
    pytest.param(" dkim=pass header.i=;", id="empty-header.i"),
    pytest.param(" dkim=pass header.d=;", id="empty-header.d"),
    pytest.param(" dkim=pass;", id="no-property"),
    pytest.param(" dkim=pass header.s=google.com;", id="header.s-only"),
]


def _e_attack(ar: str) -> bytes:
    """Gmail's confirmation (its DKIM failed) from the attacker's server, SES's Received naming its HELO."""
    return _ses_mail(ar, f"<{_EVIL}>", received=_matching_received(ar), name="gmail_confirmation_forged")


@pytest.mark.parametrize("base", [_E_AWS, _E_SMTP], ids=["aws", "smtp"])
@pytest.mark.parametrize("dkim", _E_DKIM)
def test_a_dkim_clause_that_is_not_exactly_result_and_one_signer_voids_ses_results(
    conn, settings, base, dkim
):
    _, box_id = _inbox(conn, settings, confirmed=None)
    ar = base + dkim + _E_DMARC
    raw = _e_attack(ar)
    assert _matching_received(ar) == _received("mx.evil.example")  # the HELO agrees: only the dkim rule voids
    msg = inbound._message(raw)
    assert inbound.ses_results(msg) is None
    assert inbound.dkim_pass(msg, "google.com") is False
    _rejected(_process(conn, settings, raw), "not_an_alert")
    row = _row(conn, box_id)
    assert (row["pending_code"], row["pending_from"], row["pending_url_enc"]) == (None, None, None)


@pytest.mark.parametrize("dkim", _E_DKIM)
def test_a_smuggled_dkim_property_e2e_records_no_confirmation(conn, settings, dkim):
    # the reviewer's e2e: the poller picks the recipient from SES's Received, then the processor
    from joblens.alerts import poller

    _, box_id = _inbox(conn, settings, confirmed=None)
    raw = _e_attack(_E_AWS + dkim + _E_DMARC)
    rcpts = poller.recipients_from(raw, "alerts.joblens.club")
    assert rcpts == [ADDR]
    _rejected(inbound.process_message(conn, settings, raw, rcpts, NOW), "not_an_alert")
    row = _row(conn, box_id)
    assert (row["pending_code"], row["pending_from"], row["pending_url_enc"]) == (None, None, None)


@pytest.mark.parametrize("dkim", _E_DKIM)
def test_a_smuggled_dkim_property_never_overwrites_a_pending_confirmation(conn, settings, dkim):
    _, box_id = _inbox(conn, settings, confirmed=None)
    assert _process(conn, settings, eml("gmail_confirmation")).status == "confirmation"
    before = dict(_row(conn, box_id))
    _rejected(_process(conn, settings, _e_attack(_E_SMTP + dkim + _E_DMARC)), "not_an_alert")
    row = _row(conn, box_id)
    assert row["pending_code"] == "123456789"
    assert (row["pending_from"], row["pending_url_enc"]) == (
        before["pending_from"],
        before["pending_url_enc"],
    )


@pytest.mark.parametrize(
    "dkim",
    [
        "dkim=pass header.i=@linkedin.com header.s=fictional2026",
        "dkim=pass header.d=linkedin.com header.b=AbCd",
        "dkim=pass header.i=@linkedin.com policy.x=y",
        "dkim=pass header.i=@linkedin.com header.d=linkedin.com",
        "dkim=pass header.i=@linkedin.com header.from=linkedin.com",
        "dkim=pass header.d=linkedin.com header.a=rsa-sha256",
        "dkim=pass header.i=@linkedin.com header.x=y",
        "dkim=pass header.i=@linkedin.com header.mailfrom=x.example",
        "dkim=pass (signature verified) header.i=@linkedin.com",
        "dkim=pass header.i=@linkedin.com (signature verified)",
    ],
    ids=[
        "header.s",
        "header.b",
        "policy.x",
        "i-and-d",
        "header.from",
        "header.a",
        "header.x",
        "header.mailfrom",
        "comment-before",
        "comment-after",
    ],
)
def test_a_dkim_clause_with_anything_but_one_signer_voids_ses_results(conn, settings, monkeypatch, dkim):
    # fix E reverts fix D's allow-list widening (header.s / header.b / policy.*): only header.i or header.d, once
    uid, _ = _inbox(conn, settings)
    _no_parse(monkeypatch)
    ar = f"amazonses.com; spf=pass smtp.mailfrom={CAF}; {dkim}; dmarc=pass header.from=linkedin.com;"
    raw = _ses_mail(ar, received=_matching_received(ar))
    msg = inbound._message(raw)
    assert inbound.dkim_pass(msg, "linkedin.com") is False
    assert inbound.forwarding_mailbox(msg) is None
    _rejected(_process(conn, settings, raw), "not_confirmed_mailbox")
    assert _user_jobs(conn, uid) == []


# AWS's documented Received (both receiving samples): an amazonses.com HELO, us-east-1
_DOC_RECEIVED = (
    "Received: from a9-183.smtp-out.amazonses.com (a9-183.smtp-out.amazonses.com [54.240.9.183]) by"
    f" inbound-smtp.us-east-1.amazonaws.com with SMTP id d6iitobk75ur44p8kdnnp7g2n800 for {ADDR};"
    " Fri, 11 Sep 2015 20:32:33 +0000 (UTC)"
)
_DOC_AWS = (
    "amazonses.com; spf=pass (spfCheck: domain of gmail.com designates 54.240.9.183 as permitted sender)"
    f" client-ip=54.240.9.183; envelope-from={CAF}; helo=a9-183.smtp-out.amazonses.com;"
    " dkim=pass header.i=@linkedin.com; dmarc=pass header.from=linkedin.com;"
)
_DOC_SMTP = (
    "amazonses.com; spf=pass (spfCheck: domain of gmail.com designates 54.240.9.183 as permitted sender)"
    f" smtp.mailfrom={CAF} smtp.helo=a9-183.smtp-out.amazonses.com;"
    " dkim=pass header.i=@linkedin.com; dmarc=pass header.from=linkedin.com;"
)
_DOUBLE = "; dkim=pass header.i=@amazonses.com; dmarc"


@pytest.mark.parametrize(
    ("ar", "received"),
    [
        (_DOC_AWS, _DOC_RECEIVED),
        (_DOC_SMTP, _DOC_RECEIVED),
        (_DOC_AWS.replace("; dmarc", _DOUBLE), _DOC_RECEIVED),
        (_DOC_SMTP.replace("; dmarc", _DOUBLE), _DOC_RECEIVED),
        (
            _DOC_AWS.replace("; dmarc", _DOUBLE).replace("; dkim", ";\r\n dkim", 1),
            _DOC_RECEIVED.replace(" by inbound", "\r\n by inbound").replace(" for ", "\r\n for "),
        ),
        (_DOC_AWS.replace("header.i=@linkedin.com", "header.d=linkedin.com"), _DOC_RECEIVED),
        (
            _DOC_AWS.replace("dkim=pass header.i=@linkedin.com", "dkim=pass\theader.i=@linkedin.com"),
            _DOC_RECEIVED,
        ),
        (AR_AWS, SES_RECEIVED),
        (AR_SMTP, SES_RECEIVED),
        (AR_SMTP.replace("; dmarc", _DOUBLE), SES_RECEIVED),
        (AR_AWS.replace("; dmarc", _DOUBLE), SES_RECEIVED),
        # an unsigned co-signature result stands alone (`dkim=none`), next to the real pass
        (AR_AWS.replace("; dmarc", "; dkim=none; dmarc"), SES_RECEIVED),
        # the last clause without its ';'
        (AR_SMTP.replace("; dmarc=pass header.from=linkedin.com;", ""), SES_RECEIVED),
    ],
    ids=[
        "doc-aws",
        "doc-smtp",
        "doc-aws-double",
        "doc-smtp-double",
        "doc-aws-double-folded",
        "doc-aws-header.d",
        "doc-aws-tab-in-clause",
        "aws",
        "smtp",
        "smtp-double",
        "aws-double",
        "aws-dkim-none-cosigner",
        "smtp-dkim-last-no-semicolon",
    ],
)
@pytest.mark.parametrize("style", ["crlf", "lf"])
def test_genuine_one_signer_dkim_clauses_still_count(conn, settings, ar, received, style):
    uid, _ = _inbox(conn, settings)
    raw = _ses_mail(ar, received=received)
    if style == "lf":
        raw = raw.replace(b"\r\n", b"\n")
    msg = inbound._message(raw)
    assert inbound.ses_results(msg) is not None
    assert inbound.dkim_pass(msg, "linkedin.com") is True
    assert inbound.forwarding_mailbox(msg) == MAILBOX
    assert _process(conn, settings, raw).status == "jobs"
    assert len(_user_jobs(conn, uid)) == 4


@pytest.mark.parametrize(
    ("signer", "ok"),
    [
        ("header.i=@linkedin.com.", True),  # the root-anchored name is the same DNS name
        ("header.i=@LinkedIn.COM.", True),
        ("header.d=linkedin.com.", True),
        ("header.i=@linkedin.com..", False),
        ("header.i=@.linkedin.com", False),
        ("header.d=.linkedin.com", False),
        ("header.d=linkedin..com", False),
        ("header.i=@linkedin.com.evil.example", False),
    ],
)
def test_a_trailing_dot_normalises_only_as_one_root_dot(signer, ok):
    # fix E, ruling 3: header.i / header.d keep their clean pattern (case and one trailing dot as before); only ONE
    # trailing dot is dropped before comparing, so `@google.com.` is google.com and nothing else
    ar = f"amazonses.com; spf=pass smtp.mailfrom={CAF}; dkim=pass {signer}; dmarc=pass header.from=linkedin.com;"
    msg = inbound._message(_ses_mail(ar))
    assert inbound.dkim_pass(msg, "linkedin.com") is ok


def test_the_fixtures_dkim_clauses_are_exactly_result_and_one_signer():
    # fix E: every committed fixture's SES dkim clause has SES's real shape, so the genuine fixtures still count
    shape = re.compile(r"^dkim=[a-z]+ header\.[id]=\S+$|^dkim=none$")
    for path in sorted(FIX.glob("*.eml")):
        # fix F: the real-shape fixtures fold SES's header after every clause, so read it with its folds
        ar = re.search(
            rb"^Authentication-Results: amazonses\.com;([^\r\n]*(?:\r?\n[ \t][^\r\n]*)*)",
            path.read_bytes(),
            re.M,
        )
        assert ar is not None, path.name
        value = re.sub(r"\r?\n", "", ar.group(1).decode())
        dkim = [c.strip() for c in value.split(";") if c.strip().startswith("dkim")]
        assert dkim and all(shape.match(c) for c in dkim), (path.name, dkim)


# -- fix F: a confirmation also needs SES's `dmarc=pass header.from=google.com`; the real SES header shape -----------
# google.com publishes p=reject and DMARC aligns on d= / the SPF domain, never on i=, so a genuine Gmail forwarding
# confirmation always carries SES's dmarc=pass for google.com. Requiring it closes any path that relies on SES writing
# `dkim=pass header.i=@google.com` for a signature by another domain. Job mail is unchanged (it needs the +caf_ stamp).

_CONF_AR = (
    "spf=pass (spfCheck: domain of accounts.google.com designates 203.0.113.42 as permitted sender)"
    " smtp.mailfrom=3fictional-bounce@accounts.google.com; dkim=pass header.i=@google.com;"
)


def _confirmation_with(dmarc: str) -> bytes:
    """The genuine confirmation fixture with SES's Authentication-Results ending in `dmarc` instead."""
    return _ses_auth(eml("gmail_confirmation"), _CONF_AR + dmarc)


_F_REJECT = [
    pytest.param("", id="dmarc-missing"),
    pytest.param(" dmarc=fail header.from=google.com;", id="dmarc-fail"),
    pytest.param(" dmarc=none header.from=google.com;", id="dmarc-none"),
    pytest.param(" dmarc=bestguesspass header.from=google.com;", id="dmarc-bestguesspass"),
    pytest.param(" dmarc=temperror header.from=google.com;", id="dmarc-temperror"),
    pytest.param(" dmarc=permerror header.from=google.com;", id="dmarc-permerror"),
    pytest.param(" dmarc=pass header.from=gmail.com;", id="other-domain-gmail"),
    pytest.param(" dmarc=pass header.from=evil.example;", id="other-domain-evil"),
    pytest.param(" dmarc=pass header.from=google.com.evil.example;", id="google-prefix-domain"),
    pytest.param(" dmarc=pass header.from=mail.google.com;", id="google-subdomain"),
    pytest.param(" dmarc=pass header.from=google.com.;", id="root-dot"),
    pytest.param(" dmarc=pass;", id="no-header.from"),
    pytest.param(" dmarc=pass policy.dmarc=reject;", id="policy-only"),
    pytest.param(" dmarc=pass header.from=google.com policy.dmarc=reject;", id="extra-token"),
]


@pytest.mark.parametrize("dmarc", _F_REJECT)
def test_a_confirmation_without_ses_dmarc_pass_for_google_is_not_recorded(conn, settings, ph_events, dmarc):
    _, box_id = _inbox(conn, settings, confirmed=None)
    raw = _confirmation_with(dmarc)
    msg = inbound._message(raw)
    # SES's results still count and still hold Google's DKIM pass: the drop is the missing dmarc pass alone
    assert inbound.dkim_pass(msg, "google.com") is True
    assert inbound.dmarc_pass(msg, "google.com") is False
    _rejected(_process(conn, settings, raw), "not_an_alert")
    row = _row(conn, box_id)
    assert (row["pending_code"], row["pending_from"], row["pending_url_enc"]) == (None, None, None)
    assert [e["properties"]["reason"] for e in ph_events.by("alerts_inbox_rejected")] == ["not_an_alert"]


@pytest.mark.parametrize(
    "dmarc",
    [
        pytest.param(" dmarc=pass header.from=google.com;", id="exact"),
        pytest.param(" dmarc=pass header.from=Google.COM;", id="mixed-case-domain"),
        pytest.param(" dmarc=PASS header.from=google.com;", id="upper-case-result"),
        pytest.param(" dmarc=pass header.from=google.com", id="no-final-semicolon"),
        pytest.param("\r\n dmarc=pass header.from=google.com;", id="folded"),
    ],
)
def test_a_confirmation_with_ses_dmarc_pass_for_google_is_recorded(conn, settings, dmarc):
    _, box_id = _inbox(conn, settings, confirmed=None)
    raw = _confirmation_with(dmarc)
    assert inbound.dmarc_pass(inbound._message(raw), "google.com") is True
    assert _process(conn, settings, raw).status == "confirmation"
    assert _row(conn, box_id)["pending_code"] == "123456789"


@pytest.mark.parametrize("dmarc", [_F_REJECT[0], _F_REJECT[1], _F_REJECT[6]])
def test_a_confirmation_without_dmarc_pass_never_overwrites_a_pending_one(conn, settings, dmarc):
    _, box_id = _inbox(conn, settings, confirmed=None)
    assert _process(conn, settings, eml("gmail_confirmation")).status == "confirmation"
    forged = _confirmation_with(dmarc).replace(b"123456789", b"555555555")
    _rejected(_process(conn, settings, forged), "not_an_alert")
    row = _row(conn, box_id)
    assert row["pending_code"] == "123456789"
    assert inbox.pending_url(conn, settings, box_id) == CONFIRM_URL


def test_a_dmarc_pass_below_ses_block_does_not_count(conn, settings):
    # the sender's own `Authentication-Results: amazonses.com; ... dmarc=pass` below X-SES-RECEIPT is never read
    _, box_id = _inbox(conn, settings, confirmed=None)
    raw = _confirmation_with("")
    lower = b"Authentication-Results: amazonses.com; dkim=pass header.i=@google.com; dmarc=pass header.from=google.com;"
    raw = raw.replace(b"\r\nDKIM-Signature: ", b"\r\n" + lower + b"\r\nDKIM-Signature: ", 1)
    assert inbound.dmarc_pass(inbound._message(raw), "google.com") is False
    _rejected(_process(conn, settings, raw), "not_an_alert")
    assert _row(conn, box_id)["pending_code"] is None


def test_dmarc_pass_reads_only_ses_results_for_exactly_that_domain():
    for name in ("gmail_confirmation", "gmail_confirmation_second", "gmail_confirmation_real2024"):
        msg = inbound._message(eml(name))
        assert inbound.dmarc_pass(msg, "google.com") is True, name
        assert inbound.dmarc_pass(msg, "GOOGLE.com") is True, name
        assert inbound.dmarc_pass(msg, "gmail.com") is False, name
        assert inbound.dmarc_pass(msg, "com") is False, name  # no parent-domain rule for dmarc
        assert inbound.dmarc_pass(msg, "") is False, name
    assert inbound.dmarc_pass(inbound._message(eml("linkedin_forwarded")), "linkedin.com") is True
    assert inbound.dmarc_pass(inbound._message(eml("linkedin_forwarded")), "google.com") is False
    # no SES block: nothing counts
    assert inbound.dmarc_pass(inbound._message(_below("gmail_confirmation")), "google.com") is False


def test_the_genuine_confirmation_fixtures_carry_ses_dmarc_pass_for_google():
    for name in ("gmail_confirmation", "gmail_confirmation_second"):
        assert b"; dmarc=pass header.from=google.com;\r\n" in eml(name), name


def test_job_mail_does_not_need_dmarc(conn, settings):
    # rule F applies to the confirmation only: an alert with SES's DKIM pass and the +caf_ stamp still adds jobs
    uid, _ = _inbox(conn, settings)
    raw = _ses_mail(AR_SMTP.replace(" dmarc=pass header.from=linkedin.com;", ""))
    assert _process(conn, settings, raw).status == "jobs"
    assert len(_user_jobs(conn, uid)) == 4


# fix F, ruling 2: fixtures built from two public SES receiving samples (2024 ap-northeast-1, 2025 us-east-1, Gmail
# sender), fictional user, alerts domain: SES's Received folded before `by` / `for` / the date, the
# Authentication-Results folded after `amazonses.com;` and after every clause (2025 also between `client-ip=...;` and
# `envelope-from=...`), X-SES-RECEIPT + X-SES-DKIM-SIGNATURE after it.
_REAL = ["2024", "2025"]


def _real(name: str, style: str) -> bytes:
    raw = eml(name)
    return raw.replace(b"\r\n", b"\n") if style == "lf" else raw


@pytest.mark.parametrize("layout", _REAL)
def test_the_real_shape_fixtures_have_the_sample_layout(layout):
    for name, dkim, dmarc in (
        (f"gmail_confirmation_real{layout}", b"google.com", b"google.com"),
        (f"linkedin_forwarded_real{layout}", b"linkedin.com", b"linkedin.com"),
    ):
        raw = eml(name)
        head = raw.split(b"\r\nDKIM-Signature: ", 1)[0]
        assert re.search(
            rb"^Received: from mail-sor-f41\.google\.com \(mail-sor-f41\.google\.com \[203\.0\.113\.41\]\)\r\n"
            rb" by inbound-smtp\.[a-z0-9-]+\.amazonaws\.com with SMTP id \S+\r\n for k7x2m9qpa4@alerts\.joblens\.club;"
            rb"\r\n ",
            head,
            re.M,
        ), name
        assert (
            b"\r\nAuthentication-Results: amazonses.com;\r\n spf=pass (spfCheck: domain of _spf.google.com"
            in head
        )
        assert (
            b"\r\n dkim=pass header.i=@" + dkim + b";\r\n dmarc=pass header.from=" + dmarc + b";\r\n" in head
        )
        folded = b"client-ip=203.0.113.41;\r\n envelope-from=" in head
        assert folded is (layout == "2025"), name
        assert re.search(
            rb"\r\nX-SES-RECEIPT: \S+\r\nX-SES-DKIM-SIGNATURE: a=rsa-sha256; q=dns/txt; b=", head
        ), name


@pytest.mark.parametrize("layout", _REAL)
@pytest.mark.parametrize("style", ["crlf", "lf"])
def test_a_real_shape_gmail_confirmation_is_recorded(conn, settings, layout, style):
    from joblens.alerts import poller

    uid, box_id = _inbox(conn, settings, confirmed=None)
    raw = _real(f"gmail_confirmation_real{layout}", style)
    msg = inbound._message(raw)
    assert inbound.ses_results(msg) is not None
    assert inbound.dkim_pass(msg, "google.com") is True
    assert inbound.dmarc_pass(msg, "google.com") is True
    rcpts = poller.recipients_from(raw, "alerts.joblens.club")
    assert rcpts == [ADDR]
    out = inbound.process_message(conn, settings, raw, rcpts, NOW)
    assert out == inbound.Outcome("confirmation", None, box_id, None, 0, 0)
    row = _row(conn, box_id)
    assert (row["pending_code"], row["pending_from"]) == ("123456789", MAILBOX)
    assert inbox.pending_url(conn, settings, box_id) == CONFIRM_URL
    assert _user_jobs(conn, uid) == []


@pytest.mark.parametrize("layout", _REAL)
@pytest.mark.parametrize("style", ["crlf", "lf"])
def test_a_real_shape_confirmation_without_dmarc_pass_is_not_recorded(conn, settings, layout, style):
    _, box_id = _inbox(conn, settings, confirmed=None)
    raw = eml(f"gmail_confirmation_real{layout}").replace(
        b"\r\n dmarc=pass header.from=google.com;", b"\r\n dmarc=fail header.from=google.com;", 1
    )
    if style == "lf":
        raw = raw.replace(b"\r\n", b"\n")
    assert inbound.dkim_pass(inbound._message(raw), "google.com") is True
    _rejected(_process(conn, settings, raw), "not_an_alert")
    assert _row(conn, box_id)["pending_code"] is None


@pytest.mark.parametrize("layout", _REAL)
@pytest.mark.parametrize("style", ["crlf", "lf"])
def test_a_real_shape_forwarded_linkedin_alert_adds_the_jobs(conn, settings, layout, style):
    from joblens.alerts import poller

    uid, box_id = _inbox(conn, settings)
    raw = _real(f"linkedin_forwarded_real{layout}", style)
    msg = inbound._message(raw)
    assert inbound.ses_results(msg) is not None
    assert inbound.dkim_pass(msg, "linkedin.com") is True
    assert inbound.forwarding_mailbox(msg) == MAILBOX
    rcpts = poller.recipients_from(raw, "alerts.joblens.club")
    assert rcpts == [ADDR]
    out = inbound.process_message(conn, settings, raw, rcpts, NOW)
    assert (out.status, out.inbox_id, out.platform, out.seen, out.new) == ("jobs", box_id, "linkedin", 4, 4)
    assert len(_user_jobs(conn, uid)) == 4
