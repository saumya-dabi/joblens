"""Email digest of new jobs (DR-047): opt-in, signed-in users only, sent through Resend's HTTP API.

Off unless JOBLENS_DIGEST_ENABLED=1: the Account choice and the sender both check `enabled()`. Run once a day by
`python -m joblens.cli digest` (GitHub Actions, .github/workflows/digest.yml). For each user who chose 'daily' or
'weekly' and is due, it lists the top 10 jobs of their feed (estimates, the feed's own ranking and filters) first
seen since the last digest, and sends them with a one-click unsubscribe (List-Unsubscribe + List-Unsubscribe-Post,
RFC 8058). Nothing is sent when there is nothing new. At most DAILY_CAP digests a UTC day, under Resend's free 100.

Privacy: the email holds job titles, companies and places, never resume text. Nothing about it goes to PostHog;
the job links carry `?from=digest` so the job page can count `digest_click` without the person's identity.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import sqlite3
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html import escape
from typing import Any

log = logging.getLogger("joblens.digest")

FREQS = ("daily", "weekly")
DAILY_CAP = 90  # Resend's free plan sends 100 a day; keep room for a manual test
TOP_N = 10
RESEND_URL = "https://api.resend.com/emails"
DUE_AFTER = {
    "daily": timedelta(hours=20),
    "weekly": timedelta(days=6, hours=20),
}  # a cron that runs a bit late
FIRST_WINDOW = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}


def enabled() -> bool:
    return os.environ.get("JOBLENS_DIGEST_ENABLED", "0") == "1"


def _ts(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


# ------------------------------------------------------------------------------------------------ the choice


def get_choice(conn: sqlite3.Connection, uid: int) -> str | None:
    row = conn.execute("SELECT digest FROM users WHERE id = ?", (uid,)).fetchone()
    return row[0] if row and row[0] in FREQS else None


def set_choice(conn: sqlite3.Connection, uid: int, freq: str | None) -> str | None:
    """'daily', 'weekly' or None (off). Turning it on gives the user an unsubscribe token if they have none."""
    freq = freq if freq in FREQS else None
    if freq is None:
        conn.execute("UPDATE users SET digest = NULL WHERE id = ?", (uid,))
        return None
    conn.execute(
        "UPDATE users SET digest = ?, digest_token = COALESCE(digest_token, ?) WHERE id = ?",
        (freq, secrets.token_urlsafe(24), uid),
    )
    return freq


def unsubscribe(conn: sqlite3.Connection, token: str | None) -> bool:
    """The one-click unsubscribe: turn the digest off for the token's user. False for an unknown token."""
    if not token or len(token) > 100:
        return False
    cur = conn.execute("UPDATE users SET digest = NULL WHERE digest_token = ?", (token,))
    return cur.rowcount > 0


# ------------------------------------------------------------------------------------------------ choosing jobs


@dataclass(frozen=True)
class Pick:
    job_id: int
    title: str
    company: str
    place: str
    level: str


def due_users(conn: sqlite3.Connection, now: datetime) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT id, email, display_name, digest, digest_sent_at, digest_token FROM users"
        " WHERE digest IN ('daily', 'weekly') AND email IS NOT NULL AND digest_token IS NOT NULL ORDER BY id"
    ).fetchall()
    out = []
    for r in rows:
        last = _parse(r["digest_sent_at"])
        if last is None or now - last >= DUE_AFTER[r["digest"]]:
            out.append(r)
    return out


def sent_today(conn: sqlite3.Connection, now: datetime) -> int:
    start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return conn.execute("SELECT COUNT(*) FROM users WHERE digest_sent_at >= ?", (_ts(start),)).fetchone()[0]


def pick_jobs(conn: sqlite3.Connection, uid: int, since: datetime, limit: int = TOP_N) -> list[Pick]:
    """The user's feed (their newest profile, their preferences, no on-screen filters), best estimate first, kept to
    the jobs first seen after `since`."""
    from joblens.match.api import ranked_pool
    from joblens.match.feed import filter_feed
    from joblens.match.retrieve import FeedOptions
    from joblens.match.score import parse_ts
    from joblens.profile.models import Preferences, Profile
    from joblens.web.view import estimate_level

    row = conn.execute(
        "SELECT * FROM profiles WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (uid,),
    ).fetchone()
    if row is None:
        return []
    profile = Profile.model_validate(json.loads(row["profile_json"]))
    prefs = Preferences.model_validate(json.loads(row["preferences_json"] or "{}"))
    items, _, _ = ranked_pool(conn, row, profile, prefs, session_id="", user_id=uid, seniority=None)
    out: list[Pick] = []
    for r in filter_feed(items, prefs, FeedOptions()):
        t = parse_ts(r.fresh_at or r.posted_at)
        if t is None or t <= since:
            continue
        out.append(Pick(r.job_id, r.title, r.company_name, r.location or "", estimate_level(r.score)))
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------------------------------------ the email

LEVEL_WORD = {"high": "High", "medium": "Medium", "low": "Low"}


def render(user: sqlite3.Row, picks: list[Pick], base_url: str) -> tuple[str, str, str, str]:
    """(subject, text, html, unsubscribe url). Plain words, no tracking pixel, no images."""
    base = base_url.rstrip("/")
    unsub = f"{base}/digest/unsubscribe?t={user['digest_token']}"
    n = len(picks)
    when = "today" if user["digest"] == "daily" else "this week"
    subject = f"{n} new job{'s' if n != 1 else ''} for your resume {when}"
    lines = [f"{subject}, best estimate first.", ""]
    items = []
    for p in picks:
        url = f"{base}/jobs/{p.job_id}?from=digest"
        level = LEVEL_WORD.get(p.level, p.level)
        lines += [
            f"- {p.title}, {p.company}{', ' + p.place if p.place else ''} ({level} estimate)",
            f"  {url}",
        ]
        items.append(
            f'<li style="margin:0 0 12px"><a href="{escape(url)}" style="color:#3a2fb8;font-weight:700">'
            f"{escape(p.title)}</a><br>{escape(p.company)}{escape(', ' + p.place) if p.place else ''}"
            f" &middot; {escape(level)} estimate</li>"
        )
    foot = (
        "An estimate ranks the job against your resume and preferences; open a job for its fit check.\n"
        f"Change how often: {base}/account\nStop these emails: {unsub}"
    )
    text = "\n".join(lines) + "\n\n" + foot + "\n"
    html = (
        '<div style="font-family:system-ui,sans-serif;font-size:16px;line-height:1.5;color:#17163a;max-width:560px">'
        f'<p>{escape(subject)}, best estimate first.</p><ul style="padding-left:20px">{"".join(items)}</ul>'
        '<p style="font-size:14px;color:#43456a">An estimate ranks the job against your resume and preferences; open'
        f' a job for its fit check.<br><a href="{escape(base)}/account">Change how often</a> &middot; '
        f'<a href="{escape(unsub)}">Stop these emails</a></p></div>'
    )
    return subject, text, html, unsub


Sender = Callable[[dict[str, Any], dict[str, str]], str]


def resend_sender(api_key: str) -> Sender:
    def send(payload: dict[str, Any], headers: dict[str, str]) -> str:
        body = json.dumps({**payload, "headers": headers}).encode()
        req = urllib.request.Request(
            RESEND_URL,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "joblens-digest",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return str(json.load(resp).get("id", ""))

    return send


def run(
    conn: sqlite3.Connection,
    *,
    sender: Sender | None,
    from_addr: str,
    base_url: str,
    now: datetime | None = None,
    picker: Callable[[sqlite3.Connection, int, datetime], list[Pick]] = pick_jobs,
) -> dict[str, int]:
    """Send every due digest (sender None: a dry run that sends and records nothing). Returns counts only."""
    now = now or datetime.now(UTC)
    counts = {"due": 0, "sent": 0, "nothing_new": 0, "capped": 0, "failed": 0}
    room = DAILY_CAP - sent_today(conn, now)
    for user in due_users(conn, now):
        counts["due"] += 1
        if room <= 0:
            counts["capped"] += 1
            continue
        since = _parse(user["digest_sent_at"]) or now - FIRST_WINDOW[user["digest"]]
        try:
            picks = picker(conn, int(user["id"]), since)
        except Exception:
            log.exception("digest pick failed", extra={"user_id": user["id"]})
            counts["failed"] += 1
            continue
        if not picks:
            counts["nothing_new"] += 1
            continue
        subject, text, html, unsub = render(user, picks, base_url)
        if sender is None:
            counts["sent"] += 1
            continue
        try:
            sender(
                {"from": from_addr, "to": [user["email"]], "subject": subject, "text": text, "html": html},
                {"List-Unsubscribe": f"<{unsub}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"},
            )
        except (urllib.error.URLError, OSError, ValueError):
            log.exception("digest send failed", extra={"user_id": user["id"]})
            counts["failed"] += 1
            continue
        conn.execute("UPDATE users SET digest_sent_at = ? WHERE id = ?", (_ts(now), user["id"]))
        counts["sent"] += 1
        room -= 1
    return counts
