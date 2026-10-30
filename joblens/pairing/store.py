"""Browser-extension pairing (P6): one-time pairing codes, bearer tokens and the extension's job batches.

Storage (no new migration; migration 0008's `pairing_tokens` holds both kinds of row):
  * a pairing CODE row: token_sha256 = sha256("code:" + the 8 code characters), label = "code:pending",
    expires_at = issue time + 10 min. Issuing a new code deletes the owner's earlier unused codes; redeeming deletes
    the row (one-time use). Code rows are never listed as devices and never accepted as bearer tokens.
  * a DEVICE TOKEN row: token_sha256 = sha256(token), label = the device label (never starting with "code:"),
    expires_at = issue time + 30 days for a signed-in user, the guest session's own expiry for a guest.

Ownership follows `joblens.userjobs.store.Owner`: signed-in owners are keyed by user_id (session_id NULL, so the
token survives signing out); guests by session_id (user_id NULL), so the guest purge (DELETE FROM sessions) cascades
to their codes and tokens.

Only hashes are stored. Codes use an unambiguous alphabet (no 0/O, 1/I/L, U) shown as "ABCD-2345":
31^8 ~ 8.5e11 values, live for 10 minutes, with 5 failed attempts per IP per 10 minutes (see api.py).
"""

from __future__ import annotations

import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from joblens.db import transaction
from joblens.ingest.normalize import iso_utc
from joblens.profile.store import now_utc, token_hash, ts
from joblens.userjobs.store import Owner

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"  # no 0 O 1 I L U
CODE_LEN = 8
CODE_TTL = timedelta(minutes=10)
USER_TOKEN_TTL = timedelta(days=30)
CODE_LABEL = "code:pending"
DEFAULT_LABEL = "Chrome extension"
LABEL_MAX = 60
_CODE_RX = re.compile(rf"^[{CODE_ALPHABET}]{{{CODE_LEN}}}$")


@dataclass(frozen=True)
class TokenInfo:
    owner: Owner
    token_sha256: str
    device_id: int


def _owner_where(owner: Owner) -> tuple[str, tuple[Any, ...]]:
    if owner.user_id is not None:
        return "user_id = ?", (owner.user_id,)
    return "session_id = ? AND user_id IS NULL", (owner.session_id,)


def normalize_code(code: str | None) -> str | None:
    """'abcd-2345 ' -> 'ABCD2345'; None when it can't be a code."""
    if not code or len(code) > 40:
        return None
    c = re.sub(r"[\s\-_]", "", code).upper()
    return c if _CODE_RX.match(c) else None


def format_code(c: str) -> str:
    return f"{c[:4]}-{c[4:]}"


def _code_hash(c: str) -> str:
    return token_hash("code:" + c)


def clean_label(label: str | None) -> str:
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", label or "").strip()[:LABEL_MAX].strip()
    if not s:
        return DEFAULT_LABEL
    if s.lower().startswith("code:"):
        s = ("device " + s)[:LABEL_MAX]
    return s


def issue_code(conn: sqlite3.Connection, owner: Owner, now: datetime | None = None) -> tuple[str, str]:
    """A fresh one-time code for this owner. Returns (code 'ABCD-2345', expires_at). Earlier unused codes die."""
    now = now or now_utc()
    expires = ts(now + CODE_TTL)
    sess, uid = owner.link_columns()
    where, args = _owner_where(owner)
    with transaction(conn):
        conn.execute("DELETE FROM pairing_tokens WHERE label = ? AND expires_at <= ?", (CODE_LABEL, ts(now)))
        conn.execute(f"DELETE FROM pairing_tokens WHERE label = ? AND {where}", (CODE_LABEL, *args))
        for _ in range(5):
            c = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
            try:
                conn.execute(
                    "INSERT INTO pairing_tokens(token_sha256, session_id, user_id, label, created_at, expires_at)"
                    " VALUES (?,?,?,?,?,?)",
                    (_code_hash(c), sess, uid, CODE_LABEL, ts(now), expires),
                )
                return format_code(c), expires
            except sqlite3.IntegrityError:  # pragma: no cover - a 1-in-1e11 collision
                continue
    raise RuntimeError("could not issue a pairing code")  # pragma: no cover


def redeem_code(
    conn: sqlite3.Connection, code: str, label: str | None, now: datetime | None = None
) -> tuple[str, str] | None:
    """Exchange a live code for a device token. Returns (token, expires_at) or None (unknown/expired/used code,
    or a guest whose session has ended). The code row is deleted either way when found (one-time use)."""
    c = normalize_code(code)
    if c is None:
        return None
    now = now or now_utc()
    with transaction(conn):
        row = conn.execute(
            "SELECT session_id, user_id, expires_at FROM pairing_tokens WHERE token_sha256 = ? AND label = ?"
            " AND revoked_at IS NULL",
            (_code_hash(c), CODE_LABEL),
        ).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM pairing_tokens WHERE token_sha256 = ?", (_code_hash(c),))
        if row["expires_at"] <= ts(now):
            return None
        sess, uid = row["session_id"], row["user_id"]
        if uid is not None:
            expires = ts(now + USER_TOKEN_TTL)
        else:
            s = conn.execute(
                "SELECT expires_at FROM sessions WHERE id = ? AND expires_at > ?", (sess, ts(now))
            ).fetchone()
            if s is None:
                return None
            expires = s["expires_at"]
        token = secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO pairing_tokens(token_sha256, session_id, user_id, label, created_at, expires_at)"
            " VALUES (?,?,?,?,?,?)",
            (token_hash(token), sess, uid, clean_label(label), ts(now), expires),
        )
    return token, expires


def token_owner(conn: sqlite3.Connection, token: str | None, now: datetime | None = None) -> TokenInfo | None:
    """The owner behind a live (unrevoked, unexpired, non-code) bearer token; a guest's session must be live too."""
    if not token or len(token) > 200:
        return None
    now_s = ts(now or now_utc())
    row = conn.execute(
        "SELECT p.rowid AS id, p.token_sha256, p.session_id, p.user_id FROM pairing_tokens p"
        " LEFT JOIN sessions s ON s.id = p.session_id"
        " WHERE p.token_sha256 = ? AND p.label <> ? AND p.revoked_at IS NULL AND p.expires_at > ?"
        " AND (p.user_id IS NOT NULL OR s.expires_at > ?)",
        (token_hash(token), CODE_LABEL, now_s, now_s),
    ).fetchone()
    if row is None:
        return None
    owner = Owner(session_id=row["session_id"], user_id=row["user_id"])
    return TokenInfo(owner=owner, token_sha256=row["token_sha256"], device_id=int(row["id"]))


def touch(conn: sqlite3.Connection, token_sha256: str, now: datetime | None = None) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE pairing_tokens SET last_used_at = ? WHERE token_sha256 = ?",
            (ts(now or now_utc()), token_sha256),
        )


def list_devices(conn: sqlite3.Connection, owner: Owner, now: datetime | None = None) -> list[dict[str, Any]]:
    where, args = _owner_where(owner)
    rows = conn.execute(
        f"SELECT rowid AS id, label, created_at, last_used_at, expires_at FROM pairing_tokens WHERE {where}"
        " AND label <> ? AND revoked_at IS NULL AND expires_at > ? ORDER BY created_at DESC, rowid DESC",
        (*args, CODE_LABEL, ts(now or now_utc())),
    ).fetchall()
    return [dict(r) for r in rows]


def revoke(
    conn: sqlite3.Connection, owner: Owner, device_id: int | None = None, now: datetime | None = None
) -> int:
    """Revoke every device token of this owner (and drop pending codes), or one device. Returns the count."""
    where, args = _owner_where(owner)
    with transaction(conn):
        if device_id is not None:
            cur = conn.execute(
                f"UPDATE pairing_tokens SET revoked_at = ? WHERE {where} AND rowid = ? AND label <> ?"
                " AND revoked_at IS NULL",
                (ts(now or now_utc()), *args, device_id, CODE_LABEL),
            )
            return cur.rowcount
        conn.execute(f"DELETE FROM pairing_tokens WHERE {where} AND label = ?", (*args, CODE_LABEL))
        cur = conn.execute(
            f"UPDATE pairing_tokens SET revoked_at = ? WHERE {where} AND revoked_at IS NULL",
            (ts(now or now_utc()), *args),
        )
        return cur.rowcount


def extension_items_since(conn: sqlite3.Connection, owner: Owner, since: datetime) -> int:
    """Jobs this owner sent through the extension since `since` (sum of sync_runs.items_seen)."""
    sess, uid = owner.link_columns()
    if uid is not None:
        where, args = "COALESCE(user_id, -1) = ?", (uid,)
    else:
        where, args = "COALESCE(user_id, -1) = -1 AND session_id = ?", (sess,)
    row = conn.execute(
        f"SELECT COALESCE(SUM(items_seen), 0) FROM sync_runs WHERE {where} AND via = 'extension' AND started_at > ?",
        (*args, ts(since)),
    ).fetchone()
    return int(row[0])


# --- turning an extension job into RawJob fields -------------------------------------------------------------

_LI_VIEW = re.compile(r"/jobs/view/(?:[^/?#]*-)?(\d{6,})")
_INDEED_JK = re.compile(r"[?&](?:jk|vjk)=([0-9a-f]{8,32})\b", re.I)


def clean_job_url(platform: str, url: str | None) -> str | None:
    """Strip per-click tracking from platform job links so the same posting always has the same canonical URL
    (and can link to the public LinkedIn row): LinkedIn -> /jobs/view/<id>, Indeed -> /viewjob?jk=<jk>, others drop
    the query string and fragment."""
    if not url:
        return url
    p = urlsplit(url)
    if platform == "linkedin":
        m = _LI_VIEW.search(p.path)
        return f"https://www.linkedin.com/jobs/view/{m.group(1)}" if m else url
    if platform == "indeed":
        m = _INDEED_JK.search("?" + p.query)
        return f"{p.scheme}://{p.netloc}/viewjob?jk={m.group(1).lower()}" if m else url
    if platform in ("naukri", "wellfound", "instahyre") and p.netloc:
        return urlunsplit((p.scheme, p.netloc, p.path, "", ""))
    return url


_REL = re.compile(r"(\d+)\s*\+?\s*(minute|min|hour|hr|day|week|wk|month|mo)s?\b", re.I)
_UNIT = {"minute": 1 / 1440, "min": 1 / 1440, "hour": 1 / 24, "hr": 1 / 24, "day": 1, "week": 7, "wk": 7}
_UNIT.update({"month": 30, "mo": 30})


def posted_at_from_text(text: str | None, now: datetime | None = None) -> str | None:
    """'2 days ago' / 'Posted 3 days ago' / '30+ days ago' / 'Just now' / 'Today' -> ISO UTC; else None."""
    if not text:
        return None
    t = text.strip().lower()
    now = now or now_utc()
    if re.match(r"^\d{4}-\d{2}-\d{2}", t):  # an ISO date (JSON-LD datePosted)
        try:
            return iso_utc(text.strip())
        except ValueError:
            return None
    if re.search(r"\b(just now|today|few hours|moments? ago|just posted|recently posted)\b", t):
        return ts(now)
    if "yesterday" in t:
        return ts(now - timedelta(days=1))
    m = _REL.search(t)
    if m:
        return ts(now - timedelta(days=int(m.group(1)) * _UNIT[m.group(2).lower()]))
    return None


_LAKH = re.compile(
    r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(?:l|lpa|lakhs?|lacs?)?\s*(?:/yr)?\s*(?:-|–|—|to)\s*"
    r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(?:l|lpa|lakhs?|lacs?)\b",
    re.I,
)


def inr_lakhs(text: str | None) -> tuple[float, float] | None:
    """'10-15 Lacs PA' / '₹20L/yr - ₹30L/yr' / '₹15L – ₹25L' -> (1_000_000, 1_500_000) rupees a year."""
    if not text:
        return None
    m = _LAKH.search(text.replace(",", ""))
    if not m:
        return None
    lo, hi = float(m.group(1)) * 100_000, float(m.group(2)) * 100_000
    return (lo, hi) if 0 < lo <= hi else None
