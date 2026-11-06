"""Alerts inbox: each signed-in user's forwarding address `<local_part>@<JOBLENS_ALERTS_DOMAIN>` (migration 0021).

The user sets Gmail to forward their job alerts there; SES stores the mail in S3 and the poller files the jobs into
the user's feed. This module is the data layer only: the address lifecycle, Gmail's forwarding confirmation, the
per-inbox counters and the daily message quota.

Lifecycle: at most one LIVE inbox per user (`disabled_at IS NULL`, enforced by a partial unique index). `disable()`
("Turn off") stamps the row and keeps it, so the next `get_or_create()` ("Turn on") makes a new row with a new
local_part; an old address never comes back (local_part is UNIQUE over every row) and takes no more mail
(`by_local_part` only finds live rows).

The address is a secret (about 50 random bits): never log it (log the inbox id), never put it in analytics props or
an exception message. `Inbox.__repr__` leaves it out, with the mailboxes and the confirmation code. alert_inboxes has
no Supabase outbox trigger and is not in joblens.supa.push.TABLE_ORDER, so the address never leaves this database.
"""

from __future__ import annotations

import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime

from joblens.auth import crypto
from joblens.config import Settings
from joblens.db import transaction

ALPHABET = (
    "abcdefghijkmnpqrstuvwxyz23456789"  # lowercase base32 without l, o, 0, 1 (read aloud, typed by hand)
)
LOCAL_PART_LEN = 10
LOCAL_PART_RE = re.compile(rf"^[{ALPHABET}]{{{LOCAL_PART_LEN}}}$")
DAILY_LIMIT = 200  # messages per inbox per day (spec 6.1); beyond it the poller deletes and warns once
SENTINEL_USER_ID = 0  # migration 0008's owner of guest private jobs: not a person, never gets an address
_CREATE_ATTEMPTS = 8

_COLUMNS = (
    "id, user_id, local_part, confirmed_from, pending_code, pending_from, pending_at, last_mail_at, last_platform,"
    " last_seen, last_new"
)


@dataclass(frozen=True)
class Inbox:
    id: int
    user_id: int
    local_part: str = field(repr=False)
    confirmed_from: str | None = field(repr=False)
    pending_code: str | None = field(repr=False)
    pending_from: str | None = field(repr=False)
    pending_at: str | None
    last_mail_at: str | None
    last_platform: str | None
    last_seen: int
    last_new: int


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_local_part() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(LOCAL_PART_LEN))


def _row(row: sqlite3.Row | None) -> Inbox | None:
    return None if row is None else Inbox(*tuple(row))


def active_for_user(conn: sqlite3.Connection, user_id: int) -> Inbox | None:
    """The user's live inbox, or None (never had one, or turned it off)."""
    return _row(
        conn.execute(
            f"SELECT {_COLUMNS} FROM alert_inboxes WHERE user_id = ? AND disabled_at IS NULL", (user_id,)
        ).fetchone()
    )


def by_local_part(conn: sqlite3.Connection, local_part: str) -> Inbox | None:
    """The live inbox for a recipient local part (case-insensitive), or None: unknown, malformed or turned off."""
    lp = (local_part or "").strip().lower()
    if not LOCAL_PART_RE.match(lp):
        return None
    return _row(
        conn.execute(
            f"SELECT {_COLUMNS} FROM alert_inboxes WHERE local_part = ? AND disabled_at IS NULL", (lp,)
        ).fetchone()
    )


def get_or_create(conn: sqlite3.Connection, user_id: int) -> Inbox:
    """The user's live inbox, creating one with a fresh random local_part when there is none."""
    if user_id == SENTINEL_USER_ID:
        raise ValueError("the sentinel user has no alerts inbox")
    with transaction(conn):
        live = active_for_user(conn, user_id)
        if live is not None:
            return live
        for _ in range(_CREATE_ATTEMPTS):
            try:
                conn.execute(
                    "INSERT INTO alert_inboxes(user_id, local_part) VALUES (?, ?)",
                    (user_id, _new_local_part()),
                )
            except sqlite3.IntegrityError:
                # a local_part collision (about 1 in 10^15 per pair); the write lock rules out a second live row
                continue
            created = active_for_user(conn, user_id)
            assert created is not None
            return created
    raise RuntimeError("could not allocate an alerts inbox address")


def disable(conn: sqlite3.Connection, user_id: int) -> bool:
    """Turn off the user's live inbox (the row stays; its address takes no more mail). False when none is live.
    A pending confirmation goes with it: the code and the encrypted link are only useful to a live address."""
    cur = conn.execute(
        "UPDATE alert_inboxes SET disabled_at = ?, pending_code = NULL, pending_url_enc = NULL, pending_from = NULL,"
        " pending_at = NULL WHERE user_id = ? AND disabled_at IS NULL",
        (_now(), user_id),
    )
    return cur.rowcount > 0


def address(settings: Settings, inbox: Inbox) -> str:
    """The full forwarding address. A secret: show it to its owner only, never log it."""
    return f"{inbox.local_part}@{settings.alerts_domain}"


def record_pending(
    conn: sqlite3.Connection, inbox_id: int, code: str, url: str, from_addr: str, settings: Settings
) -> bool:
    """Store Gmail's forwarding confirmation (spec 6.3) on a live inbox: the code, the link (Fernet-encrypted with
    JOBLENS_SECRET_KEY; NULL without a key, never plaintext) and the Gmail address that asked. A newer request
    replaces an older one. False when the inbox is not live."""
    cur = conn.execute(
        "UPDATE alert_inboxes SET pending_code = ?, pending_url_enc = ?, pending_from = ?, pending_at = ?"
        " WHERE id = ? AND disabled_at IS NULL",
        (code, crypto.encrypt(settings, url) if url else None, from_addr, _now(), inbox_id),
    )
    return cur.rowcount > 0


def pending_url(conn: sqlite3.Connection, settings: Settings, inbox_id: int) -> str | None:
    """The decrypted confirmation link of a live inbox, or None (none pending, no key, or a different key)."""
    row = conn.execute(
        "SELECT pending_url_enc FROM alert_inboxes WHERE id = ? AND disabled_at IS NULL", (inbox_id,)
    ).fetchone()
    return crypto.decrypt(settings, row[0]) if row else None


def confirm(conn: sqlite3.Connection, user_id: int, expected_from: str | None = None) -> bool:
    """The user says they confirmed forwarding in Gmail: the mailbox that asked becomes the inbox's confirmed
    mailbox (only its forwarded mail is accepted) and the pending confirmation is cleared. False when the user has no
    live inbox or nothing is pending.

    `expected_from` is the pending mailbox the user was shown. A newer forwarding request (anyone who knows the
    address can send one) replaces pending, so when given, the confirmation applies only if the pending mailbox is
    still that one (case-insensitive); otherwise nothing changes and the answer is False. None keeps the old
    behaviour (whatever is pending)."""
    sql = (
        "UPDATE alert_inboxes SET confirmed_from = pending_from, confirmed_at = ?, pending_code = NULL,"
        " pending_url_enc = NULL, pending_from = NULL, pending_at = NULL"
        " WHERE user_id = ? AND disabled_at IS NULL AND pending_from IS NOT NULL"
    )
    params: tuple = (_now(), user_id)
    if expected_from is not None:
        expected = expected_from.strip().lower()
        if not expected:
            return False
        sql += " AND lower(trim(pending_from)) = ?"
        params += (expected,)
    cur = conn.execute(sql, params)
    return cur.rowcount > 0


def record_mail(conn: sqlite3.Connection, inbox_id: int, platform: str | None, seen: int, new: int) -> None:
    """Counters for the last processed alert message (shown on /connect). Nothing of the mail itself is stored."""
    conn.execute(
        "UPDATE alert_inboxes SET last_mail_at = ?, last_platform = ?, last_seen = ?, last_new = ? WHERE id = ?",
        (_now(), platform, int(seen), int(new), inbox_id),
    )


def take_quota(conn: sqlite3.Connection, inbox_id: int, today: str) -> bool:
    """Count one message against the inbox's daily quota (`today` = 'YYYY-MM-DD', UTC). True while under
    DAILY_LIMIT; False once the day's quota is used (or the inbox does not exist). One atomic UPDATE: a new day
    restarts the count at 1."""
    cur = conn.execute(
        "UPDATE alert_inboxes SET day_count = CASE WHEN day IS ? THEN day_count + 1 ELSE 1 END, day = ?"
        " WHERE id = ? AND (day IS NOT ? OR day_count < ?)",
        (today, today, inbox_id, today, DAILY_LIMIT),
    )
    return cur.rowcount > 0
