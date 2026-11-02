"""Returning-user notes (Plan D D13, spec §7): the welcome-back line, the guest's continue bar and the inline sign-in
invitations. Inline, never modal; each invitation shows at most once per moment and can be dismissed.

"Shown" and "dismissed" live in one small UI cookie, jl_notes: dot-separated keys from a fixed vocabulary (KEYS, and
`w<8 hex>` for one welcome-back per visit: a hash of the user and visit, never the visit time itself), HttpOnly, Secure, SameSite=Lax, 30 days. It identifies nobody and is
never sent anywhere else; /privacy names it. No database row, so a guest's notes leave nothing behind.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Request
from fastapi.responses import Response

COOKIE = "jl_notes"
MAX_AGE = timedelta(days=30)
MAX_KEYS = 16
# the moments an invitation can belong to (spec §7): first feed render, first save, tracker, saved, session ended
INVITES = ("feed", "save", "tracker", "saved", "ended")
_KEY = re.compile(r"^(?:feed|save|tracker|saved|ended|w[0-9a-f]{8})$")
# Search crawlers and the known link-preview fetchers (M5: not any UA that merely contains "preview").
_CRAWLER = re.compile(
    r"bot\b|bot/|crawl|spider|slurp|facebookexternalhit|embedly|whatsapp"
    r"|quora link preview|bingpreview|skypeuripreview|google-pagerenderer|link ?preview",
    re.I,
)

INVITE_COPY: dict[str, dict[str, str]] = {
    "feed": {"title": "Keep this feed", "lead": "Guest data is deleted after 24 hours."},
    "save": {"title": "Saved for 24 hours", "lead": "As a guest, your saved jobs go when the session ends."},
    "tracker": {"title": "Keep your tracker", "lead": "As a guest, your tracker is deleted after 24 hours."},
    "saved": {
        "title": "Keep your saved jobs",
        "lead": "As a guest, your saved jobs are deleted after 24 hours.",
    },
    "ended": {"title": "Next time, keep it", "lead": "Guest sessions end after 24 hours."},
}


def is_key(value: str | None) -> bool:
    return bool(value) and bool(_KEY.match(value or ""))


def seen(request: Request) -> list[str]:
    """The keys in the request's jl_notes cookie (unknown or malformed parts are dropped)."""
    raw = (request.cookies.get(COOKIE) or "")[:400]
    return [k for k in raw.strip('"').split(".") if is_key(k)]


def remember(response: Response, request: Request, keys: list[str]) -> None:
    """Add `keys` to the jl_notes cookie on `response` (newest last, at most MAX_KEYS kept)."""
    keys = [k for k in keys if is_key(k)]
    if not keys:
        return
    have = seen(request)
    merged = [k for k in have if k not in keys] + keys
    response.set_cookie(
        COOKIE,
        ".".join(merged[-MAX_KEYS:]),
        max_age=int(MAX_AGE.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


def is_crawler(request: Request) -> bool:
    return bool(_CRAWLER.search(request.headers.get("user-agent", "")))


def invite(key: str, nxt: str) -> dict[str, Any]:
    return {"kind": "invite", "key": key, "next": nxt, **INVITE_COPY[key]}


def welcome_key(uid: int, prev_seen: str) -> str:
    """One welcome-back per visit: an opaque 8-hex marker of (user, visit). It changes when prev_seen moves (a new
    visit), keeps two users on one browser apart, and puts no timestamp in the cookie (M4)."""
    return "w" + hashlib.sha256(f"{uid}|{prev_seen}".encode()).hexdigest()[:8]


def since_label(prev_seen: str, now: datetime | None = None) -> str:
    """ "earlier today", "yesterday", or "29 October" (UTC dates)."""
    from joblens.web.view import parse_ts

    dt = parse_ts(prev_seen)
    if dt is None:
        return "your last visit"
    now = (now or datetime.now(UTC)).astimezone(UTC)
    day = dt.astimezone(UTC).date()
    if day == now.date():
        return "earlier today"
    if day == (now - timedelta(days=1)).date():
        return "yesterday"
    label = f"{day.day} {day.strftime('%B')}"
    return label if day.year == now.year else f"{label} {day.year}"


def time_left(expires_at: str | None, now: datetime | None = None) -> str | None:
    """Time until a guest session ends, as DESIGN.md writes durations: "5 h 12 min", "40 min"; None when over."""
    from joblens.web.view import parse_ts

    dt = parse_ts(expires_at)
    if dt is None:
        return None
    mins = int((dt - (now or datetime.now(UTC))).total_seconds() // 60)
    if mins <= 0:
        return None
    h, m = divmod(mins, 60)
    return f"{h} h {m} min" if h else f"{m} min"
