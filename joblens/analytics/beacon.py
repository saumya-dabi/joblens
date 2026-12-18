"""The same-origin UX beacon (spec 6.1): `POST /api/ux` with JSON `{"e": name, "p": {...}}`, sent by app.js with
`navigator.sendBeacon` for the actions only the browser sees.

An allow-list of event names, and per event of property keys with their type and allowed values. Unknown events,
unknown keys, wrongly typed or out-of-range values, bad JSON and bodies over `MAX_BODY` are dropped. The answer is
always 204, so the page learns nothing and never retries. The distinct id and `$ip` come from the request (the session
cookie, else the visitor id) through `analytics.track`; the browser never names a user. CSRF same-origin rules and the
`ux` rate limit (joblens.auth.security.LIMITS) apply before this handler runs. The path is neutral on purpose: ad
blockers match `/track`, `/collect` and `/beacon`.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import Response

from joblens import analytics

log = logging.getLogger("joblens.analytics")

router = APIRouter()

MAX_BODY = 2048  # the largest real beacon (apply_clicked) is under 150 bytes

# The `page` names render() passes (body class `page-*`), plus "other" (base.html's default).
PAGES = frozenset(
    {
        "home",
        "start",
        "sample",
        "demo",
        "feed",
        "profile",
        "job",
        "fit",
        "check",
        "saved",
        "tracker",
        "connect",
        "account",
        "signin",
        "delete",
        "privacy",
        "terms",
        "other",
    }
)


def _int_in(lo: int, hi: int) -> Callable[[Any], bool]:
    return lambda v: type(v) is int and lo <= v <= hi


def _one_of(*allowed: str) -> Callable[[Any], bool]:
    values = frozenset(allowed)
    return lambda v: isinstance(v, str) and v in values


ALLOWED: dict[str, dict[str, Callable[[Any], bool]]] = {
    "apply_clicked": {
        "job_id": _int_in(1, 2**53),
        "from": _one_of("job_page", "pane", "fit_report"),
        "fit_state": _one_of("estimate", "checked", "none"),
        "score": _int_in(0, 100),
    },
    "bullets_copied": {"count": _int_in(0, 50)},
    "signin_prompt_opened": {
        # save_signin: activation R4, Save without a session (the popup's data-signin-reason="save-signin")
        "reason": _one_of("save", "save_signin", "limit", "keep", "none"),
        "page": lambda v: isinstance(v, str) and v in PAGES,
    },
    "extension_downloaded": {},
    # DR-049: a page that ran app.js, once per browser tab session. Server pageviews also count clients that never run
    # JavaScript (scanners with a browser user agent: 2026-12-18, 3,388 landing ids, 288 with a second page), so this
    # is the visit a funnel starts from.
    "page_ready": {"page": lambda v: isinstance(v, str) and v in PAGES},
    # DR-049: a resume file picked on the landing page or /start, before any upload: intent, and why it stopped
    "resume_file_chosen": {
        "page": lambda v: isinstance(v, str) and v in PAGES,
        "kind": _one_of("pdf", "docx", "txt", "other"),
        "ok": lambda v: type(v) is bool,
        "too_big": lambda v: type(v) is bool,
    },
}


def clean(body: Any) -> tuple[str, dict[str, Any]] | None:
    """(event, props) for an allowed beacon, keeping only allowed keys with valid values; None to drop it."""
    if not isinstance(body, dict):
        return None
    event = body.get("e")
    if not isinstance(event, str) or event not in ALLOWED:
        return None
    given = body.get("p", {})
    if not isinstance(given, dict):
        return None
    rules = ALLOWED[event]
    props = {k: v for k, v in given.items() if k in rules and rules[k](v)}
    return event, props


@router.post("/api/ux", include_in_schema=False)
async def ux(request: Request) -> Response:
    try:
        raw = await request.body()
        if len(raw) <= MAX_BODY:
            found = clean(json.loads(raw))
            if found is not None:
                event, props = found
                analytics.track(event, request=request, props=props)
    except Exception:  # noqa: BLE001 - bad JSON or a broken body: drop it, answer 204 all the same
        log.debug("ux_beacon_dropped", exc_info=False)
    return Response(status_code=204)
