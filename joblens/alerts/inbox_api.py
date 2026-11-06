"""Alerts inbox web API (DR-030): the signed-in user's forwarding address `<local_part>@<JOBLENS_ALERTS_DOMAIN>`.

GET    /api/alerts/inbox             200 the live inbox (below); 404 {"error": "no_inbox", "was_on": bool} when none
POST   /api/alerts/inbox             200 creates the live inbox, or returns the one already live ("Turn on")
POST   /api/alerts/inbox/confirmed   JSON {"pending_from": "<the Gmail address the card showed>"}: the user confirmed
                                     forwarding in Gmail. 200 the inbox; 409 {"error": "changed"} when a newer request
                                     replaced the one shown (the card re-fetches); 404 when nothing is pending;
                                     400 {"error": "bad_request"} without a pending_from string
DELETE /api/alerts/inbox             200 {"ok": true}: turns the address off (the next POST gives a NEW address)

The inbox JSON: {address, status, status_line, pending_code, pending_from, pending_url, confirmed_from, last_mail_at,
last_platform, last_seen, last_new, filter_query}; `status` is "pending" (a Gmail confirmation code is waiting),
"receiving" (an alert arrived), "confirmed" (no alert yet) or "waiting_confirmation" (nothing yet).

Signed-in users only (401 {"error": "sign_in"} for guests: the address belongs to an account). Every route is a 404
while JOBLENS_ALERTS_INBOX is off. The app's CSRF origin check covers POST and DELETE (joblens.auth.security).

The address and Google's confirmation link are secrets of their owner: they appear only in this JSON and on the
owner's /connect, never in a log line (the inbox id is logged) or an analytics property. JobLens never opens the
confirmation link itself; the owner does, in a new tab.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from joblens import analytics
from joblens.alerts import inbox as inbox_store
from joblens.config import Settings
from joblens.web import view

log = logging.getLogger("joblens.alerts")

router = APIRouter(prefix="/api/alerts", tags=["alerts"])

# The Gmail search every alert sender matches (spec section 4, step 3); the card shows it with a Copy button.
FILTER_QUERY = (
    "from:(jobalerts-noreply@linkedin.com OR jobs-noreply@linkedin.com OR naukri.com OR indeed.com OR glassdoor.com"
    " OR wellfound.com OR instahyre.com OR foundit.in OR iimjobs.com OR hirist.tech OR cutshort.io)"
)
GMAIL_FORWARDING_URL = "https://mail.google.com/mail/u/0/#settings/fwdandpop"
WAITING = "Waiting for your first alert"
POLL_STATUSES = ("waiting_confirmation", "pending")


def status_of(box: inbox_store.Inbox) -> str:
    if box.pending_code:
        return "pending"
    if box.last_mail_at:
        return "receiving"
    if box.confirmed_from:
        return "confirmed"
    return "waiting_confirmation"


def status_line(box: inbox_store.Inbox) -> str:
    """The card's status copy: "Waiting for your first alert" or "Last alert received 2 h ago: 12 jobs, 3 new"."""
    if not box.last_mail_at:
        return WAITING
    seen = int(box.last_seen or 0)
    jobs = f"{seen} job" if seen == 1 else f"{seen} jobs"
    return f"Last alert received {view.age_label(box.last_mail_at)}: {jobs}, {int(box.last_new or 0)} new"


def safe_pending_url(conn: sqlite3.Connection, settings: Settings, box: inbox_store.Inbox) -> str | None:
    """Google's confirmation link while a code is pending, only as an https:// URL (else None: no link shown)."""
    url = inbox_store.pending_url(conn, settings, box.id) if box.pending_code else None
    return url if url and url.startswith("https://") else None


def inbox_view(conn: sqlite3.Connection, settings: Settings, box: inbox_store.Inbox) -> dict[str, Any]:
    """The owner's view of their live inbox: the JSON of every route and the /connect card's first paint."""
    return {
        "address": inbox_store.address(settings, box),
        "status": status_of(box),
        "status_line": status_line(box),
        "pending_code": box.pending_code,
        "pending_from": box.pending_from,
        "pending_url": safe_pending_url(conn, settings, box),
        "confirmed_from": box.confirmed_from,
        "last_mail_at": box.last_mail_at,
        "last_platform": box.last_platform,
        "last_seen": int(box.last_seen or 0),
        "last_new": int(box.last_new or 0),
        "filter_query": FILTER_QUERY,
    }


def was_on(conn: sqlite3.Connection, user_id: int) -> bool:
    """True when the user has an address they turned off (the card then says to remove the Gmail filter too)."""
    row = conn.execute(
        "SELECT 1 FROM alert_inboxes WHERE user_id = ? AND disabled_at IS NOT NULL LIMIT 1", (user_id,)
    ).fetchone()
    return row is not None


def card_context(conn: sqlite3.Connection, settings: Settings, user_id: int | None) -> dict[str, Any]:
    """The /connect card's server-rendered state for the signed-in owner (nothing for a guest or with the flag off)."""
    if not settings.alerts_inbox or user_id is None:
        return {"view": None, "was_on": False}
    box = inbox_store.active_for_user(conn, user_id)
    if box is None:
        return {"view": None, "was_on": was_on(conn, user_id)}
    return {"view": inbox_view(conn, settings, box), "was_on": False}


def has_live_inbox(conn: sqlite3.Connection, settings: Settings, user_id: int | None) -> bool:
    return bool(settings.alerts_inbox and user_id is not None and inbox_store.active_for_user(conn, user_id))


def _err(status: int, error: str, detail: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": error, "detail": detail, **extra}, status_code=status)


def _gate(request: Request) -> int | JSONResponse:
    """The signed-in user's id with the feature on; else the 404 or 401 answer."""
    if not request.app.state.settings.alerts_inbox:
        return _err(404, "not_found", "Not Found")
    from joblens.auth.store import session_user
    from joblens.profile.api import COOKIE

    uid = session_user(request.app.state.db, request.cookies.get(COOKIE))
    if uid is None:
        return _err(401, "sign_in", "Sign in to get your forwarding address.")
    return uid


def _track(request: Request, event: str) -> None:
    analytics.track(event, request=request, props={})  # under the account's u_ id; never the address


@router.get("/inbox")
def get_inbox(request: Request) -> JSONResponse:
    uid = _gate(request)
    if isinstance(uid, JSONResponse):
        return uid
    conn = request.app.state.db
    box = inbox_store.active_for_user(conn, uid)
    if box is None:
        return _err(404, "no_inbox", "No forwarding address is on.", was_on=was_on(conn, uid))
    return JSONResponse(inbox_view(conn, request.app.state.settings, box))


@router.post("/inbox")
def turn_on(request: Request) -> JSONResponse:
    uid = _gate(request)
    if isinstance(uid, JSONResponse):
        return uid
    conn = request.app.state.db
    created = inbox_store.active_for_user(conn, uid) is None
    box = inbox_store.get_or_create(conn, uid)
    if created:
        log.info("alerts inbox created", extra={"inbox_id": box.id, "user_id": uid})
        _track(request, "alerts_inbox_created")
    return JSONResponse(inbox_view(conn, request.app.state.settings, box))


@router.post("/inbox/confirmed")
async def confirmed(request: Request) -> JSONResponse:
    uid = _gate(request)
    if isinstance(uid, JSONResponse):
        return uid
    try:
        payload = json.loads(await request.body() or b"{}")
    except ValueError:
        payload = None
    pending_from = payload.get("pending_from") if isinstance(payload, dict) else None
    if not isinstance(pending_from, str) or not pending_from.strip():
        return _err(400, "bad_request", 'Send JSON {"pending_from": "<the Gmail address shown>"}.')
    conn = request.app.state.db
    if not inbox_store.confirm(conn, uid, expected_from=pending_from):
        box = inbox_store.active_for_user(conn, uid)
        if box is None or not box.pending_from:
            return _err(404, "nothing_pending", "There is no Gmail confirmation waiting.")
        return _err(
            409, "changed", "Gmail sent a newer forwarding request. Check the code and address again."
        )
    box = inbox_store.active_for_user(conn, uid)
    if box is None:  # turned off between the confirm and this read
        return _err(404, "no_inbox", "No forwarding address is on.", was_on=was_on(conn, uid))
    log.info("alerts inbox confirmed", extra={"inbox_id": box.id, "user_id": uid})
    _track(request, "alerts_inbox_confirmed")
    return JSONResponse(inbox_view(conn, request.app.state.settings, box))


@router.delete("/inbox")
def turn_off(request: Request) -> JSONResponse:
    uid = _gate(request)
    if isinstance(uid, JSONResponse):
        return uid
    conn = request.app.state.db
    box = inbox_store.active_for_user(conn, uid)
    if box is not None and inbox_store.disable(conn, uid):
        log.info("alerts inbox disabled", extra={"inbox_id": box.id, "user_id": uid})
        _track(request, "alerts_inbox_disabled")
    return JSONResponse({"ok": True})
