"""Alerts inbox, task 3: the S3 poller (joblens.alerts.poller), `joblens alerts poll-inbox` and its systemd units.

SES stores every mail for `<local_part>@alerts.joblens.club` as one raw MIME object under s3://<bucket>/incoming/; the
poller lists that prefix, hands each object to inbound.process_message and deletes it. The S3 client here is a fake
object (list_objects_v2 / get_object / delete_object); no botocore, no network. Fixtures are fictional
(tests/fixtures/inbound/): the inbox `k7x2m9qpa4@alerts.joblens.club`, the confirmed mailbox asha.fictional@gmail.com.
"""

from __future__ import annotations

import io
import json
import logging
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from joblens import cli
from joblens.alerts import inbox, poller
from joblens.config import Settings
from joblens.db import connect, migrate

ROOT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).parent / "fixtures" / "inbound"
AWS_UNITS = ROOT / "deploy" / "aws" / "systemd"
LOCAL = "k7x2m9qpa4"
DOMAIN = "alerts.joblens.club"
ADDR = f"{LOCAL}@{DOMAIN}"
MAILBOX = "asha.fictional@gmail.com"
KEY = "k" * 40  # fictional test secret, long enough for joblens.auth.crypto
BUCKET = "joblens-inbound-test"
NOW = datetime(2026, 10, 29, 6, 32, tzinfo=UTC)
SES_RECEIVED = (
    "Received: from mail-sor-f41.google.com (mail-sor-f41.google.com [203.0.113.41]) by"
    " inbound-smtp.ap-south-1.amazonaws.com with SMTP id fictional0inbound0id for {rcpt};"
    " Thu, 29 Oct 2026 06:31:02 +0000"
)


def eml(name: str) -> bytes:
    return (FIX / f"{name}.eml").read_bytes()


def headers(*lines: str, body: str = "hello") -> bytes:
    return ("\r\n".join(lines) + "\r\n\r\n" + body + "\r\n").encode()


# -- a fake S3 client ------------------------------------------------------------------------------------------------


class Body(io.BytesIO):
    pass


class FakeS3:
    """Just enough of botocore's S3 client: objects keyed by name, pages of `page_size`, call log."""

    def __init__(self, page_size: int = 1000) -> None:
        self.objects: dict[str, dict] = {}
        self.page_size = page_size
        self.calls: list[tuple[str, str]] = []
        self.get_fails: set[str] = set()
        self.delete_fails: set[str] = set()
        self.list_kwargs: list[dict] = []

    def put(
        self, key: str, raw: bytes, modified: datetime = NOW - timedelta(minutes=1), size: int | None = None
    ):
        self.objects[f"incoming/{key}"] = {
            "raw": raw,
            "modified": modified,
            "size": len(raw) if size is None else size,
        }

    def list_objects_v2(self, **kw):
        self.list_kwargs.append(kw)
        assert kw["Bucket"] == BUCKET
        prefix = kw.get("Prefix", "")
        keys = sorted(k for k in self.objects if k.startswith(prefix))
        start = int(kw.get("ContinuationToken") or 0)
        size = min(self.page_size, kw.get("MaxKeys", 1000))
        page = keys[start : start + size]
        out: dict = {
            "KeyCount": len(page),
            "IsTruncated": start + size < len(keys),
        }
        if page:
            out["Contents"] = [
                {"Key": k, "Size": self.objects[k]["size"], "LastModified": self.objects[k]["modified"]}
                for k in page
            ]
        if out["IsTruncated"]:
            out["NextContinuationToken"] = str(start + size)
        self.calls.append(("list", prefix))
        return out

    def get_object(self, **kw):
        assert kw["Bucket"] == BUCKET
        key = kw["Key"]
        self.calls.append(("get", key))
        if key in self.get_fails:
            raise OSError("connection reset (fictional)")
        return {"Body": Body(self.objects[key]["raw"]), "ContentLength": len(self.objects[key]["raw"])}

    def delete_object(self, **kw):
        assert kw["Bucket"] == BUCKET
        key = kw["Key"]
        self.calls.append(("delete", key))
        if key in self.delete_fails:
            raise OSError("connection reset (fictional)")
        self.objects.pop(key, None)
        return {}

    def gets(self) -> list[str]:
        return [k for op, k in self.calls if op == "get"]

    def deletes(self) -> list[str]:
        return [k for op, k in self.calls if op == "delete"]


# -- fixtures ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def settings() -> Settings:
    return Settings(JOBLENS_SECRET_KEY=KEY)


@pytest.fixture
def conn(tmp_path) -> sqlite3.Connection:
    c = connect(tmp_path / "t.db")
    migrate(c)
    return c


def _inbox(conn: sqlite3.Connection, settings: Settings, confirmed: str | None = MAILBOX) -> tuple[int, int]:
    uid = conn.execute(
        "INSERT INTO users(email, display_name) VALUES (?, 'Asha Fictional')", (MAILBOX,)
    ).lastrowid
    assert uid is not None
    box = inbox.get_or_create(conn, uid)
    conn.execute("UPDATE alert_inboxes SET local_part = ? WHERE id = ?", (LOCAL, box.id))
    if confirmed:
        inbox.record_pending(conn, box.id, "111111111", "", confirmed, settings)
        assert inbox.confirm(conn, uid)
    return uid, box.id


def _user_jobs(conn: sqlite3.Connection, uid: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM user_jobs WHERE user_id = ?", (uid,)).fetchall()


def _poll(conn, settings, s3, **kw) -> dict:
    return poller.poll_once(conn, settings, s3, BUCKET, now=NOW, **kw)


EMPTY = {
    "listed": 0,
    "processed": 0,
    "jobs": 0,
    "confirmations": 0,
    "rejected_by_reason": {},
    "errors": 0,
    "errors_dropped": 0,
}


# -- recipients_from ----------------------------------------------------------------------------------------------------


SES_RECEIPT = "X-SES-RECEIPT: AEFBQUFBQUFBQUFFZmljdGlvbmFsLXJlY2VpcHQtYmxvYg=="


def test_recipients_come_from_the_ses_received_header_only():
    # fix round 2, ruling 6 (M-B1): SES's `for` (inside its block, above X-SES-RECEIPT) is the envelope recipient;
    # the message's own To/Cc/Delivered-To/X-Forwarded-To are the sender's and never added to it
    raw = headers(
        "Return-Path: <someone@example.com>",
        SES_RECEIVED.format(rcpt="aaaa2222bb@alerts.joblens.club"),
        SES_RECEIPT,
        "X-Forwarded-To: cccc3333dd@alerts.joblens.club",
        "Delivered-To: eeee4444ff@alerts.joblens.club",
        "To: Asha <gggg5555hh@alerts.joblens.club>",
        "Cc: jjjj6666kk@alerts.joblens.club",
        "From: a@example.com",
    )
    assert poller.recipients_from(raw, DOMAIN) == ["aaaa2222bb@alerts.joblens.club"]


def test_a_forged_to_never_steers_when_ses_names_the_recipient():
    # the reviewer's probe: SES's `for` names an unknown address, a forged To the victim's
    raw = headers(
        "Return-Path: <someone@example.com>",
        SES_RECEIVED.format(rcpt="zzzzzzzzzz@alerts.joblens.club"),
        SES_RECEIPT,
        f"To: {ADDR}",
        "Cc: other@alerts.joblens.club",
        "From: a@b.example",
    )
    assert poller.recipients_from(raw, DOMAIN) == ["zzzzzzzzzz@alerts.joblens.club"]


def test_without_ses_for_the_headers_are_the_fallback_in_order():
    raw = headers(
        "Return-Path: <someone@example.com>",
        SES_RECEIVED.format(rcpt="x").replace(" for x;", ";"),
        SES_RECEIPT,
        "X-Forwarded-To: cccc3333dd@alerts.joblens.club",
        "Delivered-To: eeee4444ff@alerts.joblens.club",
        "To: Asha <gggg5555hh@alerts.joblens.club>",
        "Cc: jjjj6666kk@alerts.joblens.club",
        "From: a@example.com",
    )
    assert poller.recipients_from(raw, DOMAIN) == [
        "cccc3333dd@alerts.joblens.club",
        "eeee4444ff@alerts.joblens.club",
        "gggg5555hh@alerts.joblens.club",
        "jjjj6666kk@alerts.joblens.club",
    ]


def test_a_ses_for_below_the_block_is_the_senders():
    # the same `by inbound-smtp ... for` line, but below X-SES-RECEIPT: written by the sender, not an envelope recipient
    raw = headers(
        "Return-Path: <someone@example.com>",
        SES_RECEIVED.format(rcpt="x").replace(" for x;", ";"),
        SES_RECEIPT,
        SES_RECEIVED.format(rcpt="zzzz9999yy@alerts.joblens.club"),
        f"To: {ADDR}",
    )
    assert poller.recipients_from(raw, DOMAIN) == [ADDR]


def test_recipients_keep_only_the_alerts_domain_case_insensitively_and_once():
    raw = headers(
        "X-Forwarded-To: k7x2m9qpa4@alerts.joblens.club, other@gmail.com, K7X2M9QPA4@Alerts.JobLens.Club",
        "Delivered-To: asha.fictional@gmail.com",
        "To: asha.fictional@gmail.com, k7x2m9qpa4@alerts.joblens.club.evil.example",
        "Cc: someone@sub.alerts.joblens.club",
    )
    assert poller.recipients_from(raw, "Alerts.JobLens.Club") == [ADDR]
    raw = headers(
        "Return-Path: <someone@example.com>",
        SES_RECEIVED.format(rcpt="<K7X2M9QPA4@Alerts.JobLens.Club>"),
        SES_RECEIPT,
    )
    assert poller.recipients_from(raw, "Alerts.JobLens.Club") == [ADDR]


def test_a_ses_for_on_another_domain_names_nobody():
    raw = headers(
        "Return-Path: <someone@example.com>",
        SES_RECEIVED.format(rcpt="k7x2m9qpa4@alerts.joblens.club.evil.example"),
        SES_RECEIPT,
        f"To: {ADDR}",
    )
    assert poller.recipients_from(raw, DOMAIN) == []


def test_recipients_from_the_fixtures_name_the_inbox():
    for name in (
        "linkedin_forwarded",
        "linkedin_forwarded_aws",
        "gmail_confirmation",
        "newsletter_forwarded",
    ):
        assert poller.recipients_from(eml(name), DOMAIN) == [ADDR], name


def test_a_helo_before_ses_by_never_supplies_the_recipient():
    # final fix A, ruling 3 (probe P3): SES copies the client's HELO into `Received: from <helo> ... by
    # inbound-smtp...`; only a `for` AFTER SES's `by inbound-smtp.<region>.amazonaws.com` is SES's
    for helo in (
        "a for zzzz9999yy@alerts.joblens.club;",
        "a by inbound-smtp.ap-south-1.amazonaws.com for zzzz9999yy@alerts.joblens.club;",
    ):
        raw = headers(
            "Return-Path: <someone@example.com>",
            f"Received: from {helo} (a [198.51.100.7]) by inbound-smtp.ap-south-1.amazonaws.com with SMTP id z"
            f" for {ADDR}; Thu, 29 Oct 2026 06:31:02 +0000",
            SES_RECEIPT,
        )
        assert poller.recipients_from(raw, DOMAIN) == [ADDR], helo


def test_a_helo_for_with_no_for_after_ses_by_names_nobody_from_it():
    raw = headers(
        "Return-Path: <someone@example.com>",
        "Received: from a for zzzz9999yy@alerts.joblens.club; (a [198.51.100.7]) by"
        " inbound-smtp.ap-south-1.amazonaws.com with SMTP id z; Thu, 29 Oct 2026 06:31:02 +0000",
        SES_RECEIPT,
        f"To: {ADDR}",
    )
    assert poller.recipients_from(raw, DOMAIN) == [ADDR]


@pytest.mark.parametrize("nl", ["\r", "\n"], ids=["bare-CR", "bare-LF"])
def test_a_bare_cr_or_lf_in_the_ses_block_supplies_no_recipient(nl):
    # final fix A, ruling 2: a HELO with a bare CR/LF forging a whole SES block (its own Received `for`) is no block
    forged = (
        f"Received: from evil{nl}Received: by inbound-smtp.ap-south-1.amazonaws.com x for"
        f" zzzz9999yy@alerts.joblens.club;{nl}X-SES-RECEIPT: forged (evil [198.51.100.7]) by"
        f" inbound-smtp.ap-south-1.amazonaws.com with SMTP id z for {ADDR}; Thu, 29 Oct 2026 06:31:02 +0000"
    )
    raw = headers("Return-Path: <someone@example.com>", forged, SES_RECEIPT, f"To: {ADDR}")
    assert "zzzz9999yy@alerts.joblens.club" not in poller.recipients_from(raw, DOMAIN)


@pytest.mark.parametrize("style", ["crlf", "lf"])
def test_recipients_of_the_fixtures_in_either_line_ending_style(style):
    raw = eml("linkedin_forwarded")
    if style == "lf":
        raw = raw.replace(b"\r\n", b"\n")
    assert poller.recipients_from(raw, DOMAIN) == [ADDR]


def test_received_for_is_read_when_the_header_is_folded():
    raw = headers(
        "Return-Path: <someone@example.com>",
        "Received: from mail-sor-f41.google.com (mail-sor-f41.google.com [203.0.113.41])\r\n"
        " by inbound-smtp.ap-south-1.amazonaws.com with SMTP id fictional0inbound0id\r\n"
        f"\tfor {ADDR}; Thu, 29 Oct 2026 06:31:02 +0000",
        SES_RECEIPT,
        "To: zzzz9999yy@alerts.joblens.club",
    )
    assert poller.recipients_from(raw, DOMAIN) == [ADDR]


def test_only_the_topmost_received_header_counts_as_sess():
    # SES prepends its own Received above every header the message arrived with: a lower "by inbound-smtp...
    # amazonaws.com ... for <x>" line came from the sender and is not an envelope recipient.
    raw = headers(
        "Return-Path: <someone@example.com>",
        "Received: from mail-sor-f41.google.com by inbound-smtp.ap-south-1.amazonaws.com with SMTP id x;"
        " Thu, 29 Oct 2026 06:31:02 +0000",
        SES_RECEIPT,
        SES_RECEIVED.format(rcpt="zzzz9999yy@alerts.joblens.club"),
        "To: k7x2m9qpa4@alerts.joblens.club",
    )
    assert poller.recipients_from(raw, DOMAIN) == [ADDR]


def test_a_received_header_not_added_by_ses_is_ignored():
    raw = headers(
        "Received: from relay.example.com by mx.example.com with SMTP id x for zzzz9999yy@alerts.joblens.club;"
        " Thu, 29 Oct 2026 06:31:02 +0000",
        "To: k7x2m9qpa4@alerts.joblens.club",
    )
    assert poller.recipients_from(raw, DOMAIN) == [ADDR]


def test_without_an_ses_block_its_received_is_not_trusted():
    # no X-SES-RECEIPT (or no Return-Path first): no block, so even a "by inbound-smtp" line names nobody
    for top in ([], ["X-Fictional: 1", "Return-Path: <someone@example.com>"]):
        raw = headers(
            *top,
            SES_RECEIVED.format(rcpt="zzzz9999yy@alerts.joblens.club"),
            *([SES_RECEIPT] if top else []),
            f"To: {ADDR}",
        )
        assert poller.recipients_from(raw, DOMAIN) == [ADDR]


@pytest.mark.parametrize("raw", [b"", b"\x00\xff\xfe garbage", b"no headers at all", headers("To: nobody")])
def test_recipients_of_junk_is_an_empty_list(raw):
    assert poller.recipients_from(raw, DOMAIN) == []


def test_recipients_with_a_blank_domain_is_an_empty_list():
    assert poller.recipients_from(eml("linkedin_forwarded"), "") == []


# -- poll_once ----------------------------------------------------------------------------------------------------------


def test_empty_bucket_lists_nothing(conn, settings):
    s3 = FakeS3()
    assert _poll(conn, settings, s3) == EMPTY
    assert s3.list_kwargs[0]["Prefix"] == "incoming/"


def test_forwarded_alert_adds_jobs_and_deletes_the_object(conn, settings):
    uid, _ = _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("msg-1", eml("linkedin_forwarded"))
    out = _poll(conn, settings, s3)
    assert out == {**EMPTY, "listed": 1, "processed": 1, "jobs": 1}
    assert len(_user_jobs(conn, uid)) == 4
    assert s3.deletes() == ["incoming/msg-1"]
    assert s3.objects == {}


def test_the_recipient_comes_from_ses_received_when_no_other_header_names_it(conn, settings):
    uid, _ = _inbox(conn, settings)
    raw = eml("linkedin_forwarded").replace(b"X-Forwarded-To: k7x2m9qpa4@alerts.joblens.club\r\n", b"")
    raw = raw.replace(b"X-Forwarded-For: asha.fictional@gmail.com k7x2m9qpa4@alerts.joblens.club\r\n", b"")
    assert (
        raw.count(ADDR.encode()) == 1
    )  # only SES's Received `for` names it (the caf stamp writes `@` as `=`)
    s3 = FakeS3()
    s3.put("msg-1", raw)
    assert _poll(conn, settings, s3)["jobs"] == 1
    assert len(_user_jobs(conn, uid)) == 4


def test_gmail_confirmation_is_counted(conn, settings):
    _, box_id = _inbox(conn, settings, confirmed=None)
    s3 = FakeS3()
    s3.put("msg-1", eml("gmail_confirmation"))
    assert _poll(conn, settings, s3) == {**EMPTY, "listed": 1, "processed": 1, "confirmations": 1}
    row = conn.execute("SELECT pending_code FROM alert_inboxes WHERE id = ?", (box_id,)).fetchone()
    assert row[0] == "123456789"
    assert s3.objects == {}


def test_rejected_objects_are_deleted_and_counted_by_reason(conn, settings):
    _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("a", eml("newsletter_forwarded"))
    s3.put("b", eml("linkedin_forged"))
    s3.put("c", eml("linkedin_forwarded").replace(LOCAL.encode(), b"zzzz9999yy"))
    out = _poll(conn, settings, s3)
    assert out["processed"] == 3 and out["jobs"] == 0 and out["errors"] == 0
    assert out["rejected_by_reason"] == {"not_an_alert": 2, "unknown_recipient": 1}
    assert sorted(s3.deletes()) == ["incoming/a", "incoming/b", "incoming/c"]
    assert s3.objects == {}


def test_object_over_2_mb_is_deleted_without_being_read(conn, settings):
    _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("big", eml("linkedin_forwarded"), size=2 * 1024 * 1024 + 1)
    out = _poll(conn, settings, s3)
    assert out == {**EMPTY, "listed": 1, "processed": 1, "rejected_by_reason": {"too_large": 1}}
    assert s3.gets() == []
    assert s3.deletes() == ["incoming/big"]


def test_body_longer_than_its_listed_size_is_still_too_large(conn, settings):
    _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("grown", b"X" * (2 * 1024 * 1024 + 10), size=100)
    out = _poll(conn, settings, s3)
    assert out["rejected_by_reason"] == {"too_large": 1}
    assert s3.objects == {}


def test_bad_object_then_good_object(conn, settings):
    uid, _ = _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("a-bad", eml("linkedin_forwarded"), modified=NOW - timedelta(minutes=3))
    s3.put("b-good", eml("naukri_forwarded"), modified=NOW - timedelta(minutes=2))
    s3.get_fails.add("incoming/a-bad")
    out = _poll(conn, settings, s3)
    assert out == {**EMPTY, "listed": 2, "processed": 1, "jobs": 1, "errors": 1}
    assert s3.deletes() == ["incoming/b-good"]
    assert set(s3.objects) == {"incoming/a-bad"}  # left for the next run
    assert {r["platform"] for r in _user_jobs(conn, uid)} == {"naukri"}
    # the next run reads it again, and this time it works
    s3.get_fails.clear()
    out = _poll(conn, settings, s3)
    assert out == {**EMPTY, "listed": 1, "processed": 1, "jobs": 1}
    assert s3.objects == {}


def test_a_failing_object_older_than_6_hours_is_dropped(conn, settings):
    _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("old", eml("linkedin_forwarded"), modified=NOW - timedelta(hours=6, minutes=1))
    s3.put("young", eml("linkedin_forwarded"), modified=NOW - timedelta(hours=5, minutes=59))
    s3.get_fails.update({"incoming/old", "incoming/young"})
    out = _poll(conn, settings, s3)
    assert out == {**EMPTY, "listed": 2, "errors": 1, "errors_dropped": 1}
    assert set(s3.objects) == {"incoming/young"}


def _locked_db(monkeypatch) -> None:
    """Every message hits a busy database inside process_message's transaction (ingest holding the write lock)."""
    from joblens.alerts import inbound

    def locked(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(inbound, "record_sync_run_in_tx", locked)


def test_a_transient_failure_never_deletes_the_mail(conn, settings, monkeypatch):
    # fix round 2, ruling 4 (I-B1): "database is locked" is not the message's fault; the object stays like a failed get
    uid, _ = _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("msg-1", eml("linkedin_forwarded"))
    _locked_db(monkeypatch)
    out = _poll(conn, settings, s3)
    assert out == {**EMPTY, "listed": 1, "processed": 1, "errors": 1}
    assert s3.deletes() == [] and set(s3.objects) == {"incoming/msg-1"}
    # the database is free again: the next run adds the jobs and deletes the object
    monkeypatch.undo()
    out = _poll(conn, settings, s3)
    assert out == {**EMPTY, "listed": 1, "processed": 1, "jobs": 1}
    assert len(_user_jobs(conn, uid)) == 4 and s3.objects == {}


def test_a_transient_failure_older_than_6_hours_is_dropped(conn, settings, monkeypatch):
    _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("old", eml("linkedin_forwarded"), modified=NOW - timedelta(hours=6, minutes=1))
    s3.put("young", eml("naukri_forwarded"), modified=NOW - timedelta(hours=5, minutes=59))
    _locked_db(monkeypatch)
    out = _poll(conn, settings, s3)
    assert out == {**EMPTY, "listed": 2, "processed": 2, "errors": 1, "errors_dropped": 1}
    assert set(s3.objects) == {"incoming/young"}


def test_message_caused_rejections_are_still_deleted(conn, settings, monkeypatch):
    _inbox(conn, settings)
    s3 = FakeS3()
    s3.put(
        "a", eml("linkedin_forwarded").replace(b"X-SES-RECEIPT:", b"X-Not-Ses-Receipt:", 1)
    )  # no block: ses_verdict
    s3.put(
        "b", eml("linkedin_forwarded") + b"x" * (3 * 1024 * 1024), size=100
    )  # listed small, read too_large
    s3.put("c", eml("newsletter_forwarded"))
    out = _poll(conn, settings, s3)
    assert out["errors"] == 0 and out["processed"] == 3
    assert out["rejected_by_reason"] == {"not_an_alert": 1, "ses_verdict": 1, "too_large": 1}
    assert s3.objects == {}


def test_a_failed_delete_is_an_error_and_the_object_stays(conn, settings):
    uid, _ = _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("msg-1", eml("linkedin_forwarded"))
    s3.delete_fails.add("incoming/msg-1")
    out = _poll(conn, settings, s3)
    assert out == {**EMPTY, "listed": 1, "processed": 1, "jobs": 1, "errors": 1}
    assert set(s3.objects) == {"incoming/msg-1"}
    # the next run processes it again: idempotent, nothing is added twice
    s3.delete_fails.clear()
    assert _poll(conn, settings, s3)["jobs"] == 1
    assert len(_user_jobs(conn, uid)) == 4
    assert s3.objects == {}


def test_objects_are_processed_oldest_first(conn, settings):
    _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("a", eml("newsletter_forwarded"), modified=NOW - timedelta(minutes=1))
    s3.put("b", eml("newsletter_forwarded"), modified=NOW - timedelta(minutes=9))
    s3.put("c", eml("newsletter_forwarded"), modified=NOW - timedelta(minutes=5))
    _poll(conn, settings, s3)
    assert s3.gets() == ["incoming/b", "incoming/c", "incoming/a"]


def test_listing_follows_continuation_tokens_up_to_max_objects(conn, settings):
    s3 = FakeS3(page_size=2)
    for i in range(7):
        s3.put(f"m{i}", eml("newsletter_forwarded"))
    out = _poll(conn, settings, s3, max_objects=5)
    assert out["listed"] == 5 and out["processed"] == 5
    assert out["rejected_by_reason"] == {"unknown_recipient": 5}
    assert len(s3.objects) == 2
    assert [kw.get("ContinuationToken") for kw in s3.list_kwargs] == [None, "2", "4"]
    assert all(kw["MaxKeys"] <= 5 for kw in s3.list_kwargs)
    assert _poll(conn, settings, s3, max_objects=5)["listed"] == 2
    assert s3.objects == {}


def test_dry_run_lists_but_reads_and_deletes_nothing(conn, settings):
    uid, _ = _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("a", eml("linkedin_forwarded"))
    s3.put("b", eml("newsletter_forwarded"))
    out = _poll(conn, settings, s3, dry_run=True)
    assert out == {**EMPTY, "listed": 2}
    assert s3.gets() == [] and s3.deletes() == []
    assert len(s3.objects) == 2
    assert _user_jobs(conn, uid) == []


def test_folder_markers_are_skipped(conn, settings):
    s3 = FakeS3()
    s3.objects["incoming/"] = {"raw": b"", "modified": NOW, "size": 0}
    assert _poll(conn, settings, s3) == EMPTY
    assert s3.deletes() == []


def test_summary_and_logs_carry_no_key_or_address(conn, settings, caplog):
    _inbox(conn, settings)
    s3 = FakeS3()
    s3.put("0000fictionalsesmessageid", eml("linkedin_forwarded"))
    s3.put("1111fictionalsesmessageid", eml("newsletter_forwarded"), modified=NOW - timedelta(hours=7))
    s3.put("2222fictionalsesmessageid", eml("newsletter_forwarded"))
    s3.get_fails.add("incoming/2222fictionalsesmessageid")
    s3.delete_fails.add("incoming/0000fictionalsesmessageid")
    caplog.set_level(logging.DEBUG)
    out = _poll(conn, settings, s3)
    text = json.dumps(out) + caplog.text
    for secret in ("fictionalsesmessageid", LOCAL, MAILBOX, "incoming/"):
        assert secret not in text, secret


def test_over_quota_warns_once_per_inbox_in_a_run(conn, settings, caplog):
    _, box_id = _inbox(conn, settings)
    conn.execute(
        "UPDATE alert_inboxes SET day = ?, day_count = ? WHERE id = ?",
        ("2026-10-29", inbox.DAILY_LIMIT, box_id),
    )
    s3 = FakeS3()
    for i in range(3):
        s3.put(f"m{i}", eml("linkedin_forwarded"))
    caplog.set_level(logging.WARNING, logger="joblens.alerts")
    out = _poll(conn, settings, s3)
    assert out["rejected_by_reason"] == {"over_quota": 3}
    assert s3.objects == {}
    assert len([r for r in caplog.records if "over_quota" in r.getMessage()]) == 1


# -- the CLI -----------------------------------------------------------------------------------------------------------


@pytest.fixture
def ops_log(tmp_path, monkeypatch):
    import joblens.ops as ops

    monkeypatch.setattr(ops, "LOG_DIR", tmp_path / "logs")  # never the checkout's logs/
    return tmp_path / "logs" / "alertsinbox.jsonl"


@pytest.fixture
def cli_env(tmp_path, monkeypatch, ops_log):
    db = tmp_path / "cli.db"
    monkeypatch.setenv("JOBLENS_DB_PATH", str(db))
    monkeypatch.setenv("JOBLENS_SECRET_KEY", KEY)
    monkeypatch.setenv("JOBLENS_INBOUND_BUCKET", BUCKET)
    s3 = FakeS3()
    made: list[str] = []

    def make_client(region: str):
        made.append(region)
        return s3

    monkeypatch.setattr(poller, "make_client", make_client)
    return {"db": db, "s3": s3, "made": made, "log": ops_log}


def _lines(capsys) -> list[str]:
    return [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]


def test_cli_does_nothing_while_the_inbox_is_off(cli_env, capsys):
    cli_env["s3"].put("m", eml("linkedin_forwarded"))
    assert cli.main(["alerts", "poll-inbox"]) == 0
    assert _lines(capsys) == ['{"skipped": "alerts_inbox off"}']
    assert cli_env["made"] == [] and cli_env["s3"].calls == []
    assert not cli_env["db"].exists()


def test_cli_polls_prints_one_json_line_and_logs_it(cli_env, capsys, monkeypatch):
    monkeypatch.setenv("JOBLENS_ALERTS_INBOX", "1")
    conn = connect(cli_env["db"])
    migrate(conn)
    uid, _ = _inbox(conn, Settings(JOBLENS_SECRET_KEY=KEY))
    s3 = cli_env["s3"]
    s3.put("m1", eml("linkedin_forwarded"))
    s3.put("m2", eml("newsletter_forwarded"))
    assert cli.main(["alerts", "poll-inbox"]) == 0
    (line,) = _lines(capsys)
    out = json.loads(line)
    assert out["event"] == "poll-inbox" and out["ok"] is True and out["dry_run"] is False
    assert {k: out[k] for k in EMPTY} == {
        **EMPTY,
        "listed": 2,
        "processed": 2,
        "jobs": 1,
        "rejected_by_reason": {"not_an_alert": 1},
    }
    assert cli_env["made"] == ["ap-south-1"]
    assert s3.objects == {}
    assert len(_user_jobs(conn, uid)) == 4
    assert json.loads(cli_env["log"].read_text().splitlines()[-1]) == out
    assert not re.search(r"(?i)aws_secret|secret_access|session_token|k7x2m9qpa4|incoming/", line)


def test_cli_max_and_dry_run(cli_env, capsys, monkeypatch):
    monkeypatch.setenv("JOBLENS_ALERTS_INBOX", "true")
    s3 = cli_env["s3"]
    for i in range(3):
        s3.put(f"m{i}", eml("newsletter_forwarded"))
    assert cli.main(["alerts", "poll-inbox", "--max", "2", "--dry-run"]) == 0
    out = json.loads(_lines(capsys)[-1])
    assert out["dry_run"] is True and out["listed"] == 2 and out["processed"] == 0
    assert s3.gets() == [] and s3.deletes() == [] and len(s3.objects) == 3
    assert cli.main(["alerts", "poll-inbox", "--max", "2"]) == 0
    assert json.loads(_lines(capsys)[-1])["processed"] == 2
    assert len(s3.objects) == 1


def test_cli_listing_failure_exits_1_with_the_error_type(cli_env, capsys, monkeypatch):
    monkeypatch.setenv("JOBLENS_ALERTS_INBOX", "1")

    def boom(**_kw):
        raise PermissionError("AccessDenied (fictional)")

    monkeypatch.setattr(cli_env["s3"], "list_objects_v2", boom)
    assert cli.main(["alerts", "poll-inbox"]) == 1
    out = json.loads(_lines(capsys)[-1])
    assert out["ok"] is False and out["error"].startswith("PermissionError")


def test_cli_error_field_carries_the_exception_type_only(cli_env, capsys, monkeypatch):
    # fix round 2, ruling 5 (M-B2): never the message text (it could carry a key, an address or a path)
    monkeypatch.setenv("JOBLENS_ALERTS_INBOX", "1")

    def boom(**_kw):
        raise PermissionError(f"AccessDenied for incoming/0000fictional {ADDR} (fictional)")

    monkeypatch.setattr(cli_env["s3"], "list_objects_v2", boom)
    assert cli.main(["alerts", "poll-inbox"]) == 1
    line = _lines(capsys)[-1]
    assert json.loads(line)["error"] == "PermissionError"
    assert "AccessDenied" not in line and LOCAL not in line and "incoming/" not in line


def test_cli_ok_is_false_when_an_object_failed(cli_env, capsys, monkeypatch):
    # fix round 2, ruling 5 (M-B3): a run that left an object behind (errors > 0) is not ok, though it exits 0
    monkeypatch.setenv("JOBLENS_ALERTS_INBOX", "1")
    s3 = cli_env["s3"]
    s3.put("m1", eml("newsletter_forwarded"))
    s3.put("m2", eml("newsletter_forwarded"), modified=datetime.now(UTC))  # young: kept, not dropped
    s3.get_fails.add("incoming/m2")
    assert cli.main(["alerts", "poll-inbox"]) == 0
    out = json.loads(_lines(capsys)[-1])
    assert out["errors"] == 1 and out["ok"] is False and "error" not in out
    s3.get_fails.clear()
    assert cli.main(["alerts", "poll-inbox"]) == 0
    out = json.loads(_lines(capsys)[-1])
    assert out["errors"] == 0 and out["ok"] is True


# -- systemd -----------------------------------------------------------------------------------------------------------


def _directives(name: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in (AWS_UNITS / name).read_text().splitlines():
        m = re.match(r"^([A-Za-z]+)=(.*)$", line)
        if m:
            out.setdefault(m.group(1), []).append(m.group(2))
    return out


def test_alertsinbox_service_is_a_confined_oneshot_through_envexec():
    d = _directives("joblens-alertsinbox.service")
    assert d["Type"] == ["oneshot"] and d["User"] == ["joblens"] and d["Group"] == ["joblens"]
    (cmd,) = d["ExecStart"]
    assert cmd == (
        "/srv/joblens/current/.venv/bin/python -m joblens.ops.envexec /srv/joblens/shared/.env -- "
        "/srv/joblens/current/.venv/bin/joblens alerts poll-inbox"
    )
    assert d["WorkingDirectory"] == ["/srv/joblens/current"]
    assert d["MemoryMax"] == ["300M"]
    assert d["NoNewPrivileges"] == ["true"] and d["PrivateTmp"] == ["true"]
    assert "network-online.target" in d["After"][0]


def test_alertsinbox_timer_runs_every_minute_after_boot():
    d = _directives("joblens-alertsinbox.timer")
    assert d["OnBootSec"] == ["2min"] and d["OnUnitActiveSec"] == ["60s"]
    assert d["Unit"] == ["joblens-alertsinbox.service"] and d["WantedBy"] == ["timers.target"]
