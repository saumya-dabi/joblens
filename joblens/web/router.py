"""P5 web pages (DR-007): server-rendered Jinja + HTMX on top of the JSON APIs' Python functions.

Pages reuse the API handlers (profile upload/delete, feed, rerank) and the stores directly, so the browser and the
JSON clients see the same behaviour, and every form also works without JavaScript (normal POST + 303 redirect).
HTMX partial responses are always 200: htmx 2 doesn't swap 4xx/5xx and logs them as console errors, so errors are
rendered into the partial instead.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
from collections.abc import Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from joblens import analytics, digest, jobsteps
from joblens.analytics import identity
from joblens.catalog.local import ensure_job
from joblens.match import api as match_api
from joblens.match import rerank_jobs
from joblens.match.jdfit.engine import CAP_MULTI_GAP, CAP_ONE_GAP
from joblens.profile import api as profile_api
from joblens.profile import store as profile_store
from joblens.profile.models import SENIORITIES, Preferences
from joblens.profile.retention import purge_expired
from joblens.tracker.api import track_saved_change
from joblens.trial import GUEST_DAILY_LIMIT
from joblens.userjobs import api as userjobs_api
from joblens.userjobs import store as userjobs_store
from joblens.web import demo as web_demo
from joblens.web import notes as web_notes
from joblens.web import stats as web_stats
from joblens.web import view

log = logging.getLogger("joblens.web")

HERE = Path(__file__).resolve().parent
STATIC_DIR = HERE / "static"
templates = Jinja2Templates(directory=str(HERE / "templates"))
templates.env.globals.update(
    view=view,
    source_label=view.source_label,
    age_label=view.age_label,
    step_date_label=view.step_date_label,
    stage_since_label=view.stage_since_label,
    is_fresh=view.is_fresh,
    score_parts=view.score_parts,
    salary_label=view.salary_label,
    salary_range=view.salary_label,
    level_label=lambda v: view.SENIORITY_LABELS.get(v, v or ""),
    workplace_label=view.workplace_label,
    location_label=view.location_label,
    item_salary_label=view.item_salary_label,
    yours_label=view.yours_label,
    fallback_reason=view.fallback_reason,
    fit_reason=view.fit_reason,
    estimate_level=view.estimate_level,
    LEVEL_LABELS=view.LEVEL_LABELS,
    STATUS_LABELS=view.STATUS_LABELS,
    # the score bar's cap tick marks the must-have caps and the free-check meter counts dots from the real limits
    CAP_ONE_GAP=CAP_ONE_GAP,
    CAP_MULTI_GAP=CAP_MULTI_GAP,
    GUEST_DAILY_LIMIT=GUEST_DAILY_LIMIT,
    reset_countdown=view.reset_countdown,
    date_label=view.date_label,
)

router = APIRouter(include_in_schema=False)

PAGE_SIZE = 20
ACTIVE = ("queued", "running")
_SOURCE_RX = re.compile(r"^[a-z0-9_]{1,40}$")


_STATIC_VERSIONS: dict[str, tuple[tuple[int, int], str]] = {}


def _static_url(path: str) -> str:
    """`/static/<path>?v=<10 hex of the file's sha256>`. The version follows the bytes, not the mtime: every release
    writes fresh files, and an mtime version moved every icon URL on every deploy, while Google asks for a stable
    favicon URL (2026-11-06). Memoised per (mtime_ns, size), so an edited file gets its new URL at once."""
    f = STATIC_DIR / path
    try:
        st = f.stat()
    except OSError:
        return f"/static/{path}?v=0"
    stamp = (st.st_mtime_ns, st.st_size)
    hit = _STATIC_VERSIONS.get(path)
    if hit is None or hit[0] != stamp:
        try:
            digest = hashlib.sha256(f.read_bytes()).hexdigest()[:10]
        except OSError:
            return f"/static/{path}?v=0"
        hit = _STATIC_VERSIONS[path] = (stamp, digest)
    return f"/static/{path}?v={hit[1]}"


templates.env.globals["static"] = _static_url

# Citation-token popover ids (DESIGN.md v2): unique per page, so a line cited twice gets pop-L4 then pop-L4-2. One
# registry per render; render() starts a fresh one (a ContextVar keeps concurrent requests apart).
_POP_IDS: ContextVar[dict[str, int] | None] = ContextVar("joblens_pop_ids", default=None)


def reset_pop_ids() -> None:
    _POP_IDS.set({})


def pop_id(line_id: str, scope: str | None = None) -> str:
    seen = _POP_IDS.get()
    if seen is None:
        seen = {}
        _POP_IDS.set(seen)
    key = f"{scope}:{line_id}" if scope else line_id
    n = seen[key] = seen.get(key, 0) + 1
    if scope:
        base = scope if scope.startswith("pop-") else f"pop-{scope}-{line_id}"
        return base if n == 1 else f"{base}-{n}"
    return f"pop-{line_id}" if n == 1 else f"pop-{line_id}-{n}"


templates.env.globals["pop_id"] = pop_id
templates.env.globals["bg_steps"] = (
    jobsteps.steps_mode
)  # DR-034: active panels carry a tick URL in steps mode


# ------------------------------------------------------------------------------------------------ helpers


class PageError(Exception):
    def __init__(
        self,
        status: int,
        title: str,
        message: str,
        cta: tuple[str, str] | None = None,
        invite: str | None = None,  # D13: the sign-in invitation moment this page is (web_notes.INVITES)
        signin: tuple[str, str] | None = None,  # (next, reason): the cta opens the sign-in popup (DR-026)
    ):
        self.status, self.title, self.message, self.cta, self.invite = status, title, message, cta, invite
        self.signin = signin


def is_htmx(request: Request) -> bool:
    return request.headers.get("hx-request") == "true"


def _db(request: Request) -> sqlite3.Connection:
    return request.app.state.db


def _sid(request: Request) -> str | None:
    return profile_store.session_for_token(_db(request), request.cookies.get(profile_api.COOKIE))


def _latest_profile_id(request: Request, sid: str | None) -> int | None:
    return profile_store.latest_profile_id(_db(request), sid) if sid else None


def _tracker():
    """The tracker store (built in parallel, P5); None until it exists so the pages still render."""
    try:
        from joblens.tracker import store as tracker_store
    except ImportError:  # pragma: no cover - only before the tracker lands
        return None
    return tracker_store


def _owner(request: Request):
    t = _tracker()
    if t is None:
        return None
    try:
        return t.owner_from_request(request)
    except Exception:  # pragma: no cover - defensive: no session means no owner
        return None


def _is_demo_profile(request: Request, profile_id: int | None) -> bool:
    """True when the profile was cloned from the fictional sample resume (joblens/web/demo.py)."""
    return web_demo.is_demo_profile(_db(request), profile_id)


def _session_user_id(request: Request, sid: str | None) -> int | None:
    """The signed-in user behind a live session id, or None for a guest (one primary-key lookup, only with a session)."""
    if not sid:
        return None
    row = _db(request).execute("SELECT user_id FROM sessions WHERE id = ?", (sid,)).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def render(request: Request, name: str, code: int = 200, **ctx: Any) -> HTMLResponse:
    settings = request.app.state.settings
    reset_pop_ids()
    sid = ctx.pop("_sid", None) or _sid(request)
    if analytics.enabled():  # PostHog B2: the page's owner (u_ or g_) for the $pageview the middleware sends
        request.state.analytics_id = identity.for_session(_db(request), sid)
    nav_profile_id = ctx.get("profile_id") or _latest_profile_id(request, sid)
    base = {
        "settings": settings,
        "canonical": settings.absolute_url(request.url.path),
        # privacy/account copy: "oracle-india" or "aws-mumbai" (JOBLENS_HOSTING_REGION, W5-R1); flipped at the cutover
        "hosting_region": settings.hosting_region,
        "og_image": settings.absolute_url(
            _static_url("og.png")
        ),  # versioned: edge caches keep unversioned PNGs a day
        "nav_profile_id": nav_profile_id,
        "has_session": bool(sid),
        # QA-26: the top bar's "Sign in" shows for every guest on every page, not only where the meter is
        "signed_in": False,
        "account": None,
        "path": request.url.path,
        "htmx": is_htmx(request),
        "demo_profile": bool(sid) and _is_demo_profile(request, nav_profile_id),
    }
    uid = _session_user_id(request, sid)
    if uid is not None:
        base["signed_in"] = True
        base["account"] = _account_brief(request, uid)
    else:
        # v3 sign-in popup: every guest page carries the dialog; its links come back to this page (path + query).
        # Never echo an /auth/* URL: its query is an OAuth code and state.
        query = request.url.query
        here = (
            "/"
            if request.url.path.startswith("/auth/")
            else request.url.path + ("?" + query if query else "")
        )
        base["signin_next"] = _signin_next(here)
        base["signin_providers"] = _sign_in_providers(request)
    base.update(ctx)
    resp = templates.TemplateResponse(request, name, base, status_code=code)
    # D13: an invitation or welcome line shown now is remembered (jl_notes), so each shows at most once
    shown = [n["key"] for n in base.get("notes") or [] if n.get("kind") in ("invite", "welcome")]
    web_notes.remember(resp, request, shown)
    return resp


def _supa_backup(request: Request) -> bool:
    """True only while the encrypted Supabase backup actually runs: the same fact as /healthz `supa.enabled` (audit
    SA-12), read once per request through the health probe (sqlite only). Drives every Supabase sentence (I1)."""
    if not hasattr(request.state, "supa_backup"):
        probe = getattr(request.app.state, "health", None)
        try:
            request.state.supa_backup = bool(probe and probe.supa_enabled())
        except Exception:  # pragma: no cover - the copy then says "not switched on yet", the safe claim
            log.exception("supa status failed")
            request.state.supa_backup = False
    return request.state.supa_backup


def _append_html(out: HTMLResponse, extra: str) -> HTMLResponse:
    """`out` with `extra` appended to its body, keeping every header (repeated Set-Cookie included, M2)."""
    body = bytes(out.body) + extra.encode()
    new = HTMLResponse(body, status_code=out.status_code, background=out.background)
    new.raw_headers = [(k, v) for k, v in out.raw_headers if k.lower() != b"content-length"]
    new.raw_headers.append((b"content-length", str(len(body)).encode()))
    return new


def _invite_notes(request: Request, key: str, nxt: str, *, signed_in: bool) -> list[dict[str, Any]]:
    """D13: the guest sign-in invitation for moment `key`, unless the user is signed in or has seen it already."""
    if signed_in or key in web_notes.seen(request):
        return []
    return [web_notes.invite(key, nxt)]


def _account_brief(request: Request, uid: int) -> dict[str, str] | None:
    """The top-bar account menu's facts (DESIGN.md Top bar): the email and the initial on the account button."""
    row = _db(request).execute("SELECT email, display_name FROM users WHERE id = ?", (uid,)).fetchone()
    if row is None:
        return None
    email, name = row[0] or "", row[1] or ""
    return {"email": email, "name": name, "initial": view.initial(name, email)}


def error_page(request: Request, err: PageError, **extra: Any) -> HTMLResponse:
    notes = _invite_notes(request, err.invite, "/start", signed_in=False) if err.invite else []
    return render(
        request,
        "error.html",
        err.status,
        title=err.title,
        message=err.message,
        cta=err.cta,
        cta_signin=err.signin,
        status_code=err.status,
        notes=notes,
        _sid=None,
        **extra,
    )


def _no_session() -> PageError:
    return PageError(
        401,
        "Your session has ended",
        "Guest sessions last 24 hours, and this one has ended or was deleted. Upload your resume again for a fresh"
        " feed, or sign in if you saved your jobs to an account.",
        ("/start", "Upload again"),
        invite="ended",
    )


def _profile_gone() -> PageError:
    """DR-044: a feed or profile link whose guest data has expired. It says what happened and offers both ways back
    (upload again; sign in, for anyone who kept their jobs in an account) instead of the generic 404."""
    return PageError(
        404,
        "This feed has expired",
        "Guest feeds are deleted after 24 hours. Upload your resume again for a fresh one, or sign in if you saved"
        " your jobs to an account.",
        ("/start", "Upload again"),
        invite="ended",
    )


def _not_found(what: str = "page") -> PageError:
    """DESIGN.md states: the 404 is "This page isn't here", one sentence and links (error.html), no buttons."""
    return PageError(
        404,
        "This page isn't here",
        f"We couldn't find that {what}. It may have expired with a guest session, or the link is wrong.",
    )


def _retry_href(request: Request) -> str:
    """The failing request's own path and query, for the 500 page's "Try again". Only a same-site absolute path
    (never `//host` or `/\\host`, which browsers read as another host); anything else retries from the start."""
    path = request.url.path or ""
    if not path.startswith("/") or path.startswith("//") or path.startswith("/\\"):
        return "/"
    return path + (f"?{request.url.query}" if request.url.query else "")


def _owned_profile(request: Request, profile_id: int) -> tuple[str, sqlite3.Row]:
    sid = _sid(request)
    if sid is None:
        raise _no_session()
    row = profile_store.get_profile_row(_db(request), profile_id, sid)
    if row is None:
        raise _profile_gone()
    return sid, row


def _use_llm(request: Request, profile_id: int) -> bool:
    row = _db(request).execute("SELECT use_llm FROM profiles WHERE id = ?", (profile_id,)).fetchone()
    return bool(row and row[0]) and bool(request.app.state.settings.llm_enabled)


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _safe_next(value: str | None, default: str) -> str:
    """Only same-site relative paths (no scheme, no //host)."""
    if value and value.startswith("/") and not value.startswith("//") and "\\" not in value:
        return value
    return default


def _signin_next(value: str | None) -> str:
    """Where a sign-in comes back to: a same-site relative path (auth.api.safe_next), never /signin itself."""
    from urllib.parse import urlsplit

    from joblens.auth.api import safe_next

    nxt = safe_next(value, "/")
    return "/" if urlsplit(nxt).path.rstrip("/") == "/signin" else nxt


def _saved_map(request: Request, job_ids: list[int]) -> dict[int, str]:
    t, owner = _tracker(), _owner(request)
    if t is None or owner is None or not job_ids:
        return {}
    try:
        return dict(t.saved_status_map(_db(request), owner, job_ids))
    except Exception:  # pragma: no cover - the page still renders without save states
        log.exception("saved_status_map failed")
        return {}


# ------------------------------------------------------------------------------------------------ static pages


def _returning(request: Request) -> tuple[Response | None, list[dict[str, Any]]]:
    """Spec §7 on `/` (Plan D D13): a signed-in user with a profile goes to their feed (303); a guest with a live
    session and a profile gets the "Continue where you left off" bar. Crawlers, guests without a session and
    `/?landing=1` (the footer's way back to the landing) get the plain landing."""
    if is_crawler_or_landing(request):
        return None, []
    sid = _sid(request)
    if sid is None:
        return None, []
    pid = _latest_profile_id(request, sid)
    if pid is None:
        return None, []
    if _session_user_id(request, sid) is not None:
        return _redirect(f"/p/{pid}/feed"), []
    row = _db(request).execute("SELECT expires_at FROM sessions WHERE id = ?", (sid,)).fetchone()
    left = web_notes.time_left(row[0] if row else None)
    if left is None:
        return None, []
    note = {
        "kind": "continue",
        "href": f"/p/{pid}/feed",
        "left": left,
        "demo": _is_demo_profile(request, pid),
    }
    return None, [note]


def is_crawler_or_landing(request: Request) -> bool:
    return web_notes.is_crawler(request) or request.query_params.get("landing") == "1"


LIVE_HERO_ROWS = 3  # DR-026 R1: exactly this many checked sample rows, or the fictional window


def _cited_requirement(fit: dict[str, Any]) -> dict[str, Any] | None:
    """The requirement a card cites, chosen like partials/fit_badge.html (strong must-have, then strong, then any
    cited), counting only requirements with a quote AND a line id (a token needs both; never a made-up [L4])."""
    cited = [
        r
        for r in fit.get("requirements") or []
        if r.get("evidence_text")
        and (r.get("evidence_line_id") or r.get("evidence_line"))
        and r.get("verdict") != "gap"
    ]
    strong = [r for r in cited if r.get("verdict") == "strong"]
    for group in ([r for r in strong if r.get("must")], strong, cited):
        if group:
            return group[0]
    return None


def _live_hero_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The landing's live rows from the cached sample feed: in cached order, the first items whose fit is a real deep
    check (not a fallback estimate) with a cited line or a cap. Exactly LIVE_HERO_ROWS of them, else None (the
    template then keeps the fictional window)."""
    rows: list[dict[str, Any]] = []
    for it in items:
        fit = it.get("fit")
        if not fit or fit.get("source") == "fallback":
            continue
        capped = bool(fit.get("capped"))
        best = None if capped else _cited_requirement(fit)
        if not capped and best is None:
            continue
        gaps = [str(g).strip().rstrip(".").strip() for g in fit.get("must_gaps") or []]
        sources = it.get("sources") or []
        rows.append(
            {
                "it": it,
                "fit": fit,
                "cap": (CAP_ONE_GAP if len(gaps) <= 1 else CAP_MULTI_GAP) if capped else None,
                "gap": next((g for g in gaps if g), ""),
                "more_gaps": max(len(gaps) - 1, 0),
                "best": best,
                "line_id": str((best.get("evidence_line_id") or best.get("evidence_line")) if best else ""),
                "source": (sources[0].get("id") or sources[0].get("source_id")) if sources else None,
            }
        )
        if len(rows) == LIVE_HERO_ROWS:
            return rows
    return None


@router.get("/", response_class=HTMLResponse)
def landing(request: Request):
    away, notes = _returning(request)
    if away is not None:
        return away
    from joblens.match import warmup
    from joblens.web import sample as web_sample  # sample.py imports this module

    settings = request.app.state.settings
    stats = web_stats.index_stats(match_api._read_conn(request), key=str(settings.db_path))
    # Parse the sample and warm the ranking caches in the background, so the first demo click (and the first
    # upload) after a restart is fast. Not under pytest: a warm-up ranking would load the real embedder.
    warm_db = None if os.environ.get("PYTEST_CURRENT_TEST") else str(settings.db_path)
    warm_started = web_demo.warm(profile_api._as_of(), warm_db)
    # DR-026 R1: the hero shows the sample feed's CACHED checked rows when there are 3; never ranks here. A cold
    # cache starts one background ranking, through the app's one background-work switch (warmup.enabled: off under
    # pytest, for :memory: and with JOBLENS_WARMUP=0), and only when nothing else is ranking: not next to the startup
    # warm-up (it claims the demo warm-up to keep one ranking inside its memory guard) nor next to the demo warm
    # thread this request just started. A prime racing their pre-check would also cache a fit-less feed for TTL_S.
    warming = getattr(request.app.state, "warmup", None)
    busy = warm_started or (warming is not None and not warming.done.is_set())
    live: dict[str, Any] = {}
    try:
        feed = web_sample.cached_sample_feed(request, refresh=warmup.enabled(settings.db_path) and not busy)
        if feed is not None and (live_rows := _live_hero_rows(feed.items)):
            live = {"live_rows": live_rows, "live_total": feed.total, "sample_name": web_demo.SAMPLE_NAME}
            # rendered here so a bad cached fit fails inside this guard, not in the response
            return render(request, "landing.html", stats=stats, page="home", notes=notes, **live)
    except Exception:  # / must never fail on the live card: R1's safe default is the fictional window
        log.warning("landing live hero failed, showing the fictional window", exc_info=True)
    return render(request, "landing.html", stats=stats, page="home", notes=notes)


# The browser extension downloads as static/extension/joblens-extension-<version>.zip, built from extension/ by
# scripts/build_extension_zip.py (`make ext-zip`); /connect shows the manifest's version and links that zip.
EXTENSION_MANIFEST = HERE.parents[1] / "extension" / "manifest.json"


def _extension_download() -> tuple[str, str]:
    """(version, versioned /static URL of the zip) for the browser extension, read from extension/manifest.json.

    A deploy that ships only the joblens package (Vercel, DR-033) has no extension/ folder: there the version comes
    from the newest zip in static/extension/, so /connect never fails on a missing manifest."""
    try:
        version = str(json.loads(EXTENSION_MANIFEST.read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError, TypeError):
        zips = sorted((STATIC_DIR / "extension").glob("joblens-extension-*.zip"))
        if not zips:
            return "", ""
        version = zips[-1].stem.removeprefix("joblens-extension-")
    return version, _static_url(f"extension/joblens-extension-{version}.zip")


def _sign_in_providers(request: Request) -> list[dict[str, Any]]:
    """Google, GitHub, LinkedIn: a working sign-in button when the provider's client id and secret are configured,
    "coming soon" otherwise (one rule for all three; joblens.auth.providers.credentials)."""
    from joblens.auth.providers import PROVIDERS, credentials

    settings = request.app.state.settings
    return [
        {"id": p.id, "name": p.name, "enabled": credentials(settings, p.id) is not None}
        for p in PROVIDERS.values()
    ]


@router.get("/connect", response_class=HTMLResponse)
def connect_page(request: Request):
    """The P6 connect page. Server-side it only needs the session; paste, alert import, pairing, sign-in and Gmail
    sync call their JSON APIs from the browser (static/app.js), which degrades to "not available yet" on a 404/405,
    so the page renders while those APIs are being built."""
    sid = _sid(request)
    mine: list[dict[str, Any]] = []
    owner = userjobs_store.owner_from_request(request) if sid else None
    if owner is not None:
        try:
            mine = userjobs_api.my_jobs(_db(request), owner, limit=100)
        except Exception:  # pragma: no cover - the page still renders; the browser refreshes the list
            log.exception("my_jobs failed")
    extension_version, extension_zip_url = _extension_download()
    from joblens.alerts import inbox_api

    # DR-030: the owner's forwarding-address card, server-rendered (no flash); empty for guests or with the flag off
    inbox_card = inbox_api.card_context(
        _db(request), request.app.state.settings, _session_user_id(request, sid)
    )
    return render(
        request,
        "connect.html",
        _sid=sid,
        page="connect",
        connect_profile_id=_latest_profile_id(request, sid),
        sign_in_providers=_sign_in_providers(request),
        extension_version=extension_version,
        extension_zip_url=extension_zip_url,
        my_jobs=mine,
        inbox_card=inbox_card,
        filter_query=inbox_api.FILTER_QUERY,
    )


# ------------------------------------------------------------------------------------------------ account (D12)


def _account_methods(request: Request, linked: set[str], last_one: bool) -> list[dict[str, Any]]:
    """Google, GitHub, LinkedIn on /account: linked (remove, unless it is the last one: A4 refuses that) or not
    (add through A4's link mode when the provider has keys, "coming soon" otherwise)."""
    return [
        {**p, "linked": p["id"] in linked, "removable": p["id"] in linked and not last_one}
        for p in _sign_in_providers(request)
    ]


@router.get("/account", response_class=HTMLResponse)
def account_page(request: Request):
    """Spec §7 account page (signed in only; a guest goes to /signin and comes back here)."""
    sid = _sid(request)
    uid = _session_user_id(request, sid)
    if uid is None:
        return _redirect("/signin?next=/account")
    from joblens.auth import store as auth_store

    conn = _db(request)
    info = auth_store.user_info(conn, uid)
    if info is None:  # pragma: no cover - a session row always has its user (ON DELETE CASCADE)
        return _redirect("/signin?next=/account")
    linked = set(info["providers"])
    row = conn.execute("SELECT MAX(created_at) FROM sessions WHERE user_id = ?", (uid,)).fetchone()
    return render(
        request,
        "account.html",
        _sid=sid,
        page="account",
        user=info,
        methods=_account_methods(request, linked, last_one=len(linked) <= 1),
        last_sign_in=row[0] if row else None,
        supa_backup=_supa_backup(request),
        counts=profile_store.session_data_counts(conn, sid) if sid else {},
        inbox_live=_inbox_live(request, uid),
        digest_on=digest.enabled(),
        digest_choice=digest.get_choice(conn, uid) if digest.enabled() else None,
        digest_saved=request.query_params.get("digest") == "saved",
    )


@router.post("/account/digest")
async def account_digest(request: Request):
    """DR-047: the signed-in user's digest choice (off, daily, weekly). 404 while the digest is switched off."""
    if not digest.enabled():
        return error_page(request, _not_found())
    sid = _sid(request)
    uid = _session_user_id(request, sid)
    if uid is None:
        return _redirect("/signin?next=/account")
    form = await request.form()
    choice = str(form.get("digest") or "off")
    digest.set_choice(_db(request), uid, choice)
    log.info("digest choice", extra={"user_id": uid, "digest": choice if choice in digest.FREQS else "off"})
    return _redirect("/account?digest=saved#digest")


@router.get("/digest/unsubscribe", response_class=HTMLResponse)
def digest_unsubscribe_page(request: Request, t: str = ""):
    """The link in every digest: a confirm button (a GET never changes anything; link scanners follow GETs)."""
    return render(request, "digest_unsubscribe.html", page="account", token=t[:100], done=None)


@router.post("/digest/unsubscribe", response_class=HTMLResponse)
async def digest_unsubscribe(request: Request, t: str = ""):
    """One-click unsubscribe (RFC 8058: mail apps POST List-Unsubscribe=One-Click to the link) and the page's
    button. The token comes from the query (mail apps) or the form."""
    form = await request.form()
    token = (t or str(form.get("t") or ""))[:100]
    done = digest.unsubscribe(_db(request), token)
    return render(request, "digest_unsubscribe.html", page="account", token="", done=done)


def _inbox_live(request: Request, uid: int | None) -> bool:
    """DR-030: the signed-in user has a live alert forwarding address (and the feature is on)."""
    from joblens.alerts import inbox_api

    return inbox_api.has_live_inbox(_db(request), request.app.state.settings, uid)


def _alert_inbox_count(request: Request, uid: int | None) -> int:
    """DR-030: the live forwarding address (0 or 1) the delete page names; never the address. Delete my data still
    removes every row, turned-off ones included (the result page counts those)."""
    if uid is None:
        return 0
    return int(
        _db(request)
        .execute("SELECT COUNT(*) FROM alert_inboxes WHERE user_id = ? AND disabled_at IS NULL", (uid,))
        .fetchone()[0]
    )


@router.get("/signin", response_class=HTMLResponse)
def signin_page(request: Request):
    """v3: the sign-in popup's body as a page (no-JS fallback and direct URL; noindex). Signed in: /account."""
    sid = _sid(request)
    if _session_user_id(request, sid) is not None:
        return _redirect("/account")
    return render(
        request,
        "signin.html",
        _sid=sid,
        page="signin",
        signin_page=True,
        signin_next=_signin_next(request.query_params.get("next")),
    )


@router.get("/privacy", response_class=HTMLResponse)
def privacy_page(request: Request):
    return render(request, "privacy.html", page="privacy", supa_backup=_supa_backup(request))


@router.api_route("/terms", methods=["GET", "HEAD"], response_class=HTMLResponse)
def terms_page(request: Request):
    return render(request, "terms.html", page="terms")


@router.api_route("/favicon.ico", methods=["GET", "HEAD"])
def favicon():
    """Served directly (no redirect): crawlers and link unfurlers ask for /favicon.ico before reading the HTML. A real
    16/32/48 px ICO of the J-loupe (Google Search lists ICO and PNG favicons, not SVG; 2026-11-06)."""
    return FileResponse(
        STATIC_DIR / "favicon.ico",
        media_type="image/x-icon",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.api_route("/apple-touch-icon.png", methods=["GET", "HEAD"])
@router.api_route("/apple-touch-icon-precomposed.png", methods=["GET", "HEAD"])
def apple_touch_icon():
    """QA-31: iOS asks for this root path for home-screen icons even when the HTML names it."""
    return FileResponse(
        STATIC_DIR / "apple-touch-icon.png",
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.api_route("/manifest.webmanifest", methods=["GET", "HEAD"])
def web_manifest():
    """QA-31: install metadata (name, theme colour, icons) for Android home-screen installs."""
    return FileResponse(
        STATIC_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
        headers={"Cache-Control": "public, max-age=86400"},
    )


# Public, indexable pages, in sitemap order. Everything per-session (/p/, /saved, /tracker, /delete) is noindex.
SITEMAP_PATHS = ("/", "/start", "/check", "/connect", "/privacy", "/terms", "/jobs/sample")
ROBOTS_DISALLOW = ("/demo", "/p/", "/api/")  # /demo creates a guest profile on GET: keep crawlers off it


@router.api_route("/robots.txt", methods=["GET", "HEAD"], response_class=PlainTextResponse)
def robots_txt(request: Request):
    settings = request.app.state.settings
    lines = ["User-agent: *", "Allow: /", *(f"Disallow: {p}" for p in ROBOTS_DISALLOW), ""]
    lines.append(f"Sitemap: {settings.absolute_url('/sitemap.xml')}")
    # no-store (the app default): an edge-cached copy came back gzip-encoded to clients that never asked for gzip
    return PlainTextResponse("\n".join(lines) + "\n")


@router.api_route("/sitemap.xml", methods=["GET", "HEAD"])
def sitemap_xml(request: Request):
    from xml.sax.saxutils import escape

    settings = request.app.state.settings
    urls = "".join(f"<url><loc>{escape(settings.absolute_url(p))}</loc></url>" for p in SITEMAP_PATHS)
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n'
    )
    return Response(body, media_type="application/xml")


# ------------------------------------------------------------------------------------------------ demo


def _client_ip(request: Request) -> str | None:
    """Same rule as joblens.main.client_ip (X-Vercel-Forwarded-For only, never the spoofable X-Forwarded-For);
    not imported because importing joblens.main builds the app."""
    value = request.headers.get("x-vercel-forwarded-for")
    if value and value.split(",")[0].strip():
        return value.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


def _start_demo(request: Request, *, replace: bool) -> Response:
    """Clone the cached fictional sample profile into the visitor's guest session and open its feed.

    A session that already shows the demo reuses it. A session with its own profile is asked first (GET), because
    a session holds one profile and the demo would replace it; the confirm form POSTs here with replace=True."""
    conn = _db(request)
    purge_expired(conn)
    sid = _sid(request)
    current = _latest_profile_id(request, sid)
    if current is not None and _is_demo_profile(request, current):
        return _redirect(f"/p/{current}/feed")
    if current is not None and _session_user_id(request, sid) is not None:
        # D13 (Plan A: the demo never replaces a signed-in user's own profile): show the public sample instead
        return _redirect("/jobs/sample")
    if current is not None and not replace:
        return render(
            request,
            "demo_confirm.html",
            _sid=sid,
            page="demo",
            profile_id=current,
            demo_role=web_demo.SAMPLE_ROLE,
        )
    new_token = None
    if sid is None:
        if not web_demo.limiter.allow(_client_ip(request)):
            return error_page(
                request,
                PageError(
                    429,
                    "Too many demo sessions",
                    "This network started a lot of demo sessions in the last hour. Try again later, or upload your"
                    " own resume.",
                    ("/start", "Upload a resume"),
                ),
            )
        new_token, sid = profile_store.new_guest_session(conn)
    s = web_demo.sample(profile_api._as_of())
    profile_id = profile_store.insert_profile(
        conn, sid, s.sha256, s.profile, s.prefs, "disabled", resume_text=s.text, use_llm=True
    )
    web_demo.seed_demo_rerank(conn, profile_id)
    out = _redirect(f"/p/{profile_id}/feed")
    if new_token:
        profile_api._set_cookie(out, new_token)
    log.info("demo profile", extra={"profile_id": profile_id, "new_session": bool(new_token)})
    request.state.analytics_is_demo = True
    analytics.track(
        "demo_started",
        request=request,
        distinct_id=analytics.lazy(lambda: identity.for_session(conn, sid)),
        props={
            "new_session": bool(new_token),
            "replaced_profile": current is not None,
            "visitor_id": analytics.lazy(
                lambda: identity.visitor_id(_client_ip(request), request.headers.get("user-agent", ""))
            ),
        },
    )
    return out


@router.get("/demo")
def demo_start(request: Request):
    return _start_demo(request, replace=False)


@router.post("/demo")
def demo_replace(request: Request):
    return _start_demo(request, replace=True)


# ------------------------------------------------------------------------------------------------ upload


@router.get("/start", response_class=HTMLResponse)
def start_page(request: Request):
    settings = request.app.state.settings
    sid = _sid(request)
    current = _latest_profile_id(request, sid) if sid else None
    replacing = None
    if current is not None and not _is_demo_profile(request, current):
        # DR-045: say before the file is picked what a new upload replaces and what it keeps
        replacing = {"kept": profile_store.kept_preferences(_db(request), sid) is not None}
    return render(
        request, "start.html", page="start", max_mb=settings.max_upload_mb, error=None, replacing=replacing
    )


@router.post("/start")
async def start_upload(request: Request):
    """No-JavaScript fallback: the same handler as POST /api/profile, then a redirect to the feed (DR-026: the upload
    lands on the ranked jobs; the profile form stays at /p/{id}, linked from the feed header)."""
    settings = request.app.state.settings
    try:
        resp = await profile_api.upload_profile(
            request, BackgroundTasks(), profile_api.get_llm_client(request)
        )
    except HTTPException as exc:
        return render(
            request,
            "start.html",
            exc.status_code,
            page="start",
            max_mb=settings.max_upload_mb,
            error=exc.detail,
        )
    body = json.loads(bytes(resp.body))
    out = _redirect(f"/p/{body['profile_id']}/feed" + ("?read=rules" if body.get("read_limited") else ""))
    out.background = resp.background
    for key, value in resp.raw_headers:
        if key.lower() == b"set-cookie":
            out.raw_headers.append((key, value))
    return out


# ------------------------------------------------------------------------------------------------ held upload


def _resume_summary(conn: sqlite3.Connection, profile_id: int) -> dict[str, Any]:
    """What the choice page shows of one resume: titles, years, skill count and when it was read. Never its text."""
    row = conn.execute(
        "SELECT profile_json, preferences_user_set, created_at FROM profiles WHERE id = ?", (profile_id,)
    ).fetchone()
    prof = json.loads(row["profile_json"]) if row else {}
    return {
        "titles": (prof.get("titles") or [])[:2],
        "years": prof.get("total_years"),
        "skills": len(prof.get("skills") or []),
        "read_on": (row["created_at"] or "")[:10] if row else "",
        "prefs_set": bool(row and row["preferences_user_set"]),
    }


def _held(request: Request) -> tuple[str | None, int | None, Any]:
    from joblens.auth import store as auth_store

    sid = _sid(request)
    uid = _session_user_id(request, sid)
    held = auth_store.held_upload(_db(request), request.cookies.get(profile_api.HELD_COOKIE)) if uid else None
    return sid, uid, held


def _clear_held(resp: Response) -> Response:
    resp.delete_cookie(profile_api.HELD_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return resp


@router.get("/resume/choose", response_class=HTMLResponse)
def resume_choose_page(request: Request, next: str = "/"):
    """DR-045: signed in with a guest upload while the account already has a different resume. Nothing was replaced;
    the person picks which resume the account keeps."""
    sid, uid, held = _held(request)
    nxt = _safe_next(next, "/")
    if held is None or sid is None:
        return _clear_held(_redirect(nxt))
    conn = _db(request)
    current = profile_store.latest_profile_id(conn, sid)
    if current is None:
        return _clear_held(_redirect(nxt))
    return render(
        request,
        "resume_choose.html",
        _sid=sid,
        page="profile",
        saved=_resume_summary(conn, current),
        upload=_resume_summary(conn, held.profile_id),
        next=nxt,
    )


@router.post("/resume/choose")
async def resume_choose(request: Request):
    from joblens.auth import store as auth_store

    form = await request.form()
    nxt = _safe_next(str(form.get("next") or "/"), "/")
    sid, uid, held = _held(request)
    if held is None or sid is None or uid is None:
        return _clear_held(_redirect(nxt))
    use_upload = str(form.get("keep") or "") == "upload"
    pid = auth_store.resolve_held(_db(request), held, uid, sid, use_upload)
    log.info("held upload resolved", extra={"user_id": uid, "kept": "upload" if use_upload else "saved"})
    if use_upload and pid is not None:
        return _clear_held(_redirect(f"/p/{pid}/feed"))
    return _clear_held(_redirect(nxt))


# ------------------------------------------------------------------------------------------------ profile


def _profile_ctx(request: Request, profile_id: int, row: sqlite3.Row, **extra: Any) -> dict[str, Any]:
    payload = profile_store.row_payload(row)
    return {
        "page": "profile",
        "profile_id": profile_id,
        "profile": extra.pop("profile", payload["profile"]),
        "prefs": extra.pop("prefs", payload["preferences"]),
        "llm": payload["llm"],
        "parser": payload["status"],
        "prefs_set": bool(row["preferences_user_set"]),
        "use_llm": _use_llm(request, profile_id),
        "errors": extra.pop("errors", {}),
        "saved": extra.pop("saved", False),
        "SENIORITIES": SENIORITIES,
        **extra,
    }


@router.get("/p/{profile_id}", response_class=HTMLResponse)
async def profile_page(profile_id: int, request: Request):
    try:
        sid, row = _owned_profile(request, profile_id)
    except PageError as err:
        return error_page(request, err)
    ctx = _profile_ctx(request, profile_id, row, saved=request.query_params.get("saved") == "1")
    return render(request, "profile.html", _sid=sid, **ctx)


@router.get("/p/{profile_id}/status", response_class=HTMLResponse)
async def profile_status(profile_id: int, request: Request):
    """Polled while the LLM merge runs; the banner stops polling once it has finished (no forced reload, so
    unsaved preference edits survive)."""
    try:
        sid, row = _owned_profile(request, profile_id)
    except PageError:
        return HTMLResponse("", headers={"HX-Refresh": "true"})
    return render(request, "partials/llm_banner.html", _sid=sid, profile_id=profile_id, llm=row["llm_status"])


def _errors_from(exc: ValidationError, default_field: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for e in exc.errors():
        loc = e.get("loc") or ()
        field = str(loc[0]) if loc else default_field
        msg = str(e.get("msg", "Invalid value")).removeprefix("Value error, ")
        msg = msg.replace("salary_currency", "The currency").replace("salary_floor", "the salary floor")
        out.setdefault(field, msg[:200])
    return out


def _form_lists(form: Any, name: str, *, commas: bool = False) -> list[str]:
    return view.lines(str(form.get(name) or ""), split_commas=commas)


# profile_edited names only these form fields (never their values, never an unknown key a client made up)
_PROFILE_FIELDS = frozenset(
    {
        "target_titles", "locations", "remote_ok", "countries", "seniority", "salary_floor", "salary_currency",
        "job_types", "industries", "dealbreakers", "work_authorization", "titles", "total_years",
        "seniority_level", "skills",
    }
)  # fmt: skip


@router.post("/p/{profile_id}", response_class=HTMLResponse)
async def profile_save(profile_id: int, request: Request):
    try:
        sid, row = _owned_profile(request, profile_id)
    except PageError as err:
        return error_page(request, err)
    form = await request.form()
    conn = _db(request)
    errors: dict[str, str] = {}

    floor_raw = re.sub(r"[,\s_]", "", str(form.get("salary_floor") or ""))
    prefs_data: dict[str, Any] = {
        "target_titles": _form_lists(form, "target_titles"),
        "locations": _form_lists(form, "locations"),
        "remote_ok": form.get("remote_ok") == "1",
        "countries": _form_lists(form, "countries", commas=True),
        "seniority": [s for s in form.getlist("seniority") if s],
        "salary_floor": floor_raw or None,
        "salary_currency": (str(form.get("salary_currency") or "").strip() or None),
        "job_types": [s for s in form.getlist("job_types") if s],
        "industries": _form_lists(form, "industries"),
        "dealbreakers": _form_lists(form, "dealbreakers", commas=True),
        "work_authorization": _form_lists(form, "work_authorization", commas=True),
    }
    if floor_raw and not floor_raw.isdigit():
        errors["salary_floor"] = "Use a whole number, for example 90000."
        prefs_data["salary_floor"] = None
    prefs = None
    try:
        prefs = Preferences.model_validate(prefs_data)
    except ValidationError as exc:
        errors.update(_errors_from(exc, "salary_currency"))

    profile_data = json.loads(row["profile_json"])
    profile_edit: dict[str, Any] | None = None
    if row["llm_status"] != "pending" and "skills" in form:
        years_raw = str(form.get("total_years") or "").strip()
        profile_edit = {
            "titles": _form_lists(form, "titles"),
            "total_years": years_raw or 0,
            "seniority": str(form.get("seniority_level") or "") or None,
            "skills": _form_lists(form, "skills", commas=True),
        }
        try:
            profile_store.validate_profile_edit(**profile_edit)
        except profile_store.ProfileEditError as exc:
            for field, msg in exc.errors.items():
                errors.setdefault("seniority_level" if field == "seniority" else field, msg)
        profile_data = {**profile_data, **profile_edit}

    analytics.track(
        "profile_edited",
        request=request,
        props={"fields": sorted(_PROFILE_FIELDS.intersection(form.keys())), "errors": len(errors)},
    )
    if errors:
        ctx = _profile_ctx(
            request, profile_id, row, errors=errors, prefs={**prefs_data, "salary_floor": floor_raw},
            profile=profile_data,
        )  # fmt: skip
        if is_htmx(request):
            return render(request, "partials/profile_form.html", _sid=sid, **ctx)
        return render(request, "profile.html", 422, _sid=sid, **ctx)

    assert prefs is not None
    if profile_edit is not None:
        # ProfileBusy: the AI step started meanwhile; its result wins and the fields stay locked until it's done
        with contextlib.suppress(profile_store.ProfileBusy):
            profile_store.update_profile_fields(conn, profile_id, sid, **profile_edit)
    profile_store.update_preferences(conn, profile_id, sid, prefs)
    match_api.invalidate_profile(profile_id)
    if form.get("next") == "feed":
        if is_htmx(request):
            return HTMLResponse("", headers={"HX-Redirect": f"/p/{profile_id}/feed"})
        return _redirect(f"/p/{profile_id}/feed")
    if is_htmx(request):
        row = profile_store.get_profile_row(conn, profile_id, sid)
        return render(
            request,
            "partials/profile_form.html",
            _sid=sid,
            **_profile_ctx(request, profile_id, row, saved=True),
        )
    return _redirect(f"/p/{profile_id}?saved=1")


# ------------------------------------------------------------------------------------------------ feed


def _feed_filters(age: str, remote: str, seniority: list[str], source: str, min_fit: str) -> dict[str, Any]:
    ages = {v for v, _ in view.AGE_CHOICES if v}
    fits = {v for v, _ in view.FIT_CHOICES}
    return {
        "age": age if age in ages else "",
        "remote": remote == "1",
        "seniority": [s for s in seniority if s in SENIORITIES],
        "source": source if _SOURCE_RX.match(source or "") else "",
        "min_fit": min_fit if min_fit in fits else "0",
    }


def _filter_query(f: dict[str, Any]) -> str:
    from urllib.parse import urlencode

    pairs: list[tuple[str, str]] = []
    if f["age"]:
        pairs.append(("age", f["age"]))
    if f["remote"]:
        pairs.append(("remote", "1"))
    pairs += [("seniority", s) for s in f["seniority"]]
    if f["source"]:
        pairs.append(("source", f["source"]))
    if f["min_fit"] != "0":
        pairs.append(("min_fit", f["min_fit"]))
    return urlencode(pairs)


def _card_fits(
    request: Request, profile_id: int, window_ids: Callable[[], list[int]]
) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """(rerank body, job id -> fit) exactly as the feed cards show them: the profile's rerank row, or for a demo
    profile whose row holds none, the cached sample fits for the rerank window only (the row's job ids, else the
    first top-N of `window_ids()`, page 1 in Stage 2 order; called only when needed). The feed's cards, its bar and
    the detail pane all read this one source (RA-4, DR-022: one score per job)."""
    # Read-only (RA-27): the demo's rerank_jobs row is seeded once, when /demo creates the profile.
    body = match_api.get_rerank(profile_id, request)
    fits_by_id = {int(it["job_id"]): it["fit"] for it in body.get("items", []) if it.get("fit")}
    if (
        _is_demo_profile(request, profile_id)
        and not fits_by_id
        and body.get("status", "none") not in rerank_jobs.ACTIVE
    ):
        window = [int(it["job_id"]) for it in body.get("items", []) if it.get("job_id")]
        window = window or window_ids()[: rerank_jobs.top_n_setting()]
        demo_fits = web_demo.get_sample_fits(_db(request), window)
        if demo_fits:
            fits_by_id = {int(j): f for j, f in demo_fits.items()}
            body = {"status": "done", "n_done": len(demo_fits), "n_total": len(demo_fits), "items": []}
    return body, fits_by_id


def _deep_state(
    request: Request,
    profile_id: int,
    window_ids: list[int] | None = None,
    page_ids: list[int] | None = None,
) -> dict[str, Any]:
    """The deep-check bar's state AND the fits the cards show (audit RA-4: one set for both).

    Fits come from the profile's rerank row. A demo profile whose row holds none (created on a cold cache, or no row
    at all) shows the cached real sample fits, but only for the rerank window: the row's job ids, else the first
    top-N of `window_ids` (page 1 in Stage 2 order). With `page_ids`, only fits for jobs on the page reach the cards;
    the bar's counts cover every fit the check produced (DR-044)."""
    body, fits_by_id = _card_fits(request, profile_id, lambda: list(window_ids or []))
    # DR-044 (RESEARCH-3 F6): the bar counts every job the check scored, wherever it sits, so the live bar and the
    # reloaded page say the same number. Only the cards are limited to the page.
    fits = list(fits_by_id.values())
    if page_ids is not None:
        on_page = set(page_ids)
        fits_by_id = {j: f for j, f in fits_by_id.items() if j in on_page}

    from joblens.auth.store import session_for_token, session_user
    from joblens.main import client_ip
    from joblens.profile.api import COOKIE
    from joblens.trial import check_guest_trial

    conn = request.app.state.db
    token = request.cookies.get(COOKIE)
    sid = session_for_token(conn, token)
    user_id = session_user(conn, token)
    is_signed_in = user_id is not None
    ip = client_ip(request)

    if is_signed_in:
        trial_info = {"is_guest": False, "allowed": True, "remaining": None}
    else:
        allowed, remaining = check_guest_trial(conn, "deep_check", sid, ip)
        from joblens.auth.providers import PROVIDERS, credentials

        settings = request.app.state.settings
        signin = [
            {"id": p.id, "name": p.name}
            for p in PROVIDERS.values()
            if credentials(settings, p.id) is not None
        ]
        trial_info = {"is_guest": True, "allowed": allowed, "remaining": remaining, "providers": signin}

    return {
        "status": body.get("status", "none"),
        "n_done": body.get("n_done") or 0,
        "n_total": body.get("n_total") or body.get("top_n") or 10,
        "error": body.get("error"),
        "fits": fits_by_id,
        "n_checked": len(fits),
        "counts": {
            "High": sum(1 for f in fits if f.get("band") == "High"),
            "Medium": sum(1 for f in fits if f.get("band") == "Medium"),
            "Low": sum(1 for f in fits if f.get("band") == "Low"),
            "r80": sum(1 for f in fits if (f.get("score") or 0) >= 80),
            "r60": sum(1 for f in fits if 60 <= (f.get("score") or 0) < 80),
            "r_low": sum(1 for f in fits if (f.get("score") or 0) < 60),
            "capped": sum(1 for f in fits if f.get("capped")),
            "fallback": sum(1 for f in fits if f.get("source") == "fallback"),
        },
        "trial": trial_info,
    }


# Serializes the auto-start from its "no rerank_jobs row yet" check through start_rerank, so two first renders at once
# start (and charge) one check: the second waits, then sees the row. One worker process, so a process lock suffices.
_auto_start_lock = threading.Lock()


def _auto_start_deep_check(request: Request, profile_id: int, sid: str, f: dict[str, Any]) -> None:
    """DR-026 rule R2: the first full render of a profile's feed starts the fit check of its top 10 by itself, through
    the "Fit check top 10" button's own path (match_api.start_rerank: one guest trial, charged only when the job
    starts), but only when the AI step can actually run, so it never starts a no-AI fallback run. Once per profile:
    any rerank_jobs row (running, done, partial, fallback, error) means a check was already asked for. A failure here
    is logged and the feed renders as if nothing was tried (the bar then offers the button)."""
    try:
        db = _db(request)
        if request.app.state.settings.read_only:
            return  # maintenance mode lets this GET through but refuses every write (auth.security)
        with _auto_start_lock:
            if rerank_jobs.status_row(db, profile_id) is not None or _is_demo_profile(request, profile_id):
                return
            llm = profile_api.get_llm_client(request)
            if not match_api._ai_step_runs(db, profile_id, llm):
                return
            from joblens.trial import check_global_budget, check_guest_trial

            if not check_global_budget(db, request.app.state.settings.llm_daily_calls) or llm.all_cooling():
                return
            if _session_user_id(request, sid) is None:
                ip = _client_ip(request)
                # DR-044: the first automatic check is free; after that it needs one of the guest's fit checks
                if not (
                    check_guest_trial(db, "first_check", sid, ip)[0]
                    or check_guest_trial(db, "deep_check", sid, ip)[0]
                ):
                    return
            request.state.deep_check_trigger = "auto"  # analytics: deep_check_requested.trigger
            resp = match_api.start_rerank(
                profile_id,
                request,
                llm,
                min_fit=float(f["min_fit"]),
                max_age_days=int(f["age"]) if f["age"] else None,
                remote=f["remote"],
                seniority=",".join(f["seniority"]) or None,
                source=f["source"] or None,
            )
        if resp.status_code == 202 and json.loads(bytes(resp.body)).get("started"):
            log.info("fit check auto-started", extra={"profile_id": profile_id})
    except Exception:
        log.exception("fit check auto-start failed", extra={"profile_id": profile_id})


@router.get("/p/{profile_id}/feed", response_class=HTMLResponse)
def feed_page(
    profile_id: int,
    request: Request,
    age: str = "",
    remote: str = "",
    seniority: list[str] = Query(default=[]),  # noqa: B008 - FastAPI query list
    source: str = "",
    min_fit: str = "0",
    offset: int = 0,
    fragment: str = "",
    read: str = "",
):
    try:
        sid, _row = _owned_profile(request, profile_id)
    except PageError as err:
        if is_htmx(request):
            return HTMLResponse("", headers={"HX-Refresh": "true"})
        return error_page(request, err)
    f = _feed_filters(age, remote, seniority, source, min_fit)
    offset = max(0, min(offset, 1000))
    if not is_htmx(request) and offset == 0:
        _auto_start_deep_check(request, profile_id, sid, f)  # R2: the one ruled GET side effect
    body = match_api.get_feed(
        profile_id,
        request,
        limit=PAGE_SIZE,
        offset=offset,
        min_fit=float(f["min_fit"]),
        max_age_days=int(f["age"]) if f["age"] else None,
        remote=f["remote"],
        seniority=",".join(f["seniority"]) or None,
        source=f["source"] or None,
    )
    items = body["items"]
    stage2_ids = [int(it["job_id"]) for it in items]
    # RA-4: the cards show exactly the fits the bar counts. DR-037: page 1 is the checked group (best checked score
    # first), then the rest in Stage 2 order; the two never share one sort (the rerank window sits inside page 1, so
    # later pages keep Stage 2 order).
    deep = _deep_state(
        request,
        profile_id,
        window_ids=stage2_ids if offset == 0 else [],
        page_ids=stage2_ids,
    )
    for it in items:
        it["fit"] = deep["fits"].get(int(it["job_id"]))
    n_checked_first = 0
    if offset == 0:
        checked, rest = view.split_checked(items)
        items, n_checked_first = checked + rest, len(checked)
    ids = [int(it["job_id"]) for it in items]
    saved = _saved_map(request, ids)
    for it in items:
        it["saved_status"] = saved.get(int(it["job_id"]))
    stats = web_stats.index_stats(match_api._read_conn(request), key=str(request.app.state.settings.db_path))
    ctx = {
        "page": "feed",
        "profile_id": profile_id,
        "items": items,
        "n_checked_first": n_checked_first,
        "total": body["total"],
        "offset": offset,
        "next_offset": offset + PAGE_SIZE if offset + PAGE_SIZE < body["total"] else None,
        "filters": f,
        "filter_query": _filter_query(f),
        "deep": deep,
        "use_llm": _use_llm(request, profile_id),
        "your_jobs": body.get("your_jobs") or [],
        "your_jobs_total": body.get("your_jobs_total") or 0,
        "ids": ",".join(str(i) for i in stage2_ids),  # Stage 2 order: the bar's window fallback reads it
        "sources": (stats or {}).get("sources", []),
        "timing": body.get("timing_ms", {}),
        "SENIORITIES": SENIORITIES,
    }
    if is_htmx(request) and fragment == "more":
        trigger = "more"
    elif is_htmx(request) and request.headers.get("hx-target") == "results":
        trigger = "filter"
    else:
        trigger = "page"
    request.state.analytics_is_demo = analytics.lazy(
        lambda: _is_demo_profile(request, profile_id), default=False
    )
    analytics.track(
        "feed_viewed",
        request=request,
        props={
            "trigger": trigger, "offset": offset, "results": int(body["total"]), "age": f["age"],
            "remote": f["remote"], "seniority": f["seniority"], "source": f["source"], "min_fit": f["min_fit"],
        },
    )  # fmt: skip
    if trigger == "more":
        return render(request, "partials/feed_more.html", _sid=sid, **ctx)
    if trigger == "filter":
        return render(request, "partials/feed_results.html", _sid=sid, **ctx)
    if not is_htmx(request) and offset == 0:
        ctx["notes"] = _feed_notes(request, sid, profile_id)
    ctx["read_limited"] = read == "rules"
    return render(request, "feed.html", _sid=sid, **ctx)


def _feed_notes(request: Request, sid: str, profile_id: int) -> list[dict[str, Any]]:
    """D13 on a full feed render: a signed-in user's "Welcome back" once per visit (Plan A A3 prev_seen), or a
    guest's sign-in invitation (never on the demo: sign-in doesn't keep the demo). DR-026 rule R3: the guest
    invitation waits until the profile's fit check finished with checked results (done or partial); until then it
    is neither shown nor remembered, so it shows once, on the first render after the cited scores land."""
    nxt = f"/p/{profile_id}/feed"
    uid = _session_user_id(request, sid)
    if uid is None:
        if _is_demo_profile(request, profile_id):
            return []
        st = rerank_jobs.status_row(_db(request), profile_id)
        if st is None or st["status"] not in ("done", "partial"):
            return []
        return _invite_notes(request, "feed", nxt, signed_in=False)
    from joblens.auth import store as auth_store

    prev = auth_store.prev_seen(_db(request), uid)
    if not prev:
        return []
    key = web_notes.welcome_key(uid, prev)
    if key in web_notes.seen(request):
        return []
    try:
        n = match_api.new_matches_since(request, profile_id, prev)
    except Exception:  # pragma: no cover - the greeting is optional; the feed has already rendered
        log.exception("new matches count failed")
        return []
    row = _db(request).execute("SELECT display_name, email FROM users WHERE id = ?", (uid,)).fetchone()
    first = view.first_name(row[0], row[1]) if row else ""
    return [
        {
            "kind": "welcome",
            "key": key,
            "next": nxt,
            "first": first,
            "n": n,
            "since": web_notes.since_label(prev),
            "href": f"{nxt}?age={_age_since(prev)}" if n else "",  # DR-047: straight to the new jobs
        }
    ]


def _age_since(prev: str) -> str:
    """The narrowest Posted filter that still covers everything since the last visit (24 hours, 3, 7, 14, 30 days)."""
    from joblens.match.score import parse_ts

    seen = parse_ts(prev)
    days = 1.0 if seen is None else max(0.0, (datetime.now(UTC) - seen).total_seconds() / 86400)
    for v, _ in view.AGE_CHOICES:
        if v and float(v) >= days:
            return v
    return "30"


def _deep_response(
    request: Request,
    profile_id: int,
    sid: str,
    ids: str,
    f: dict[str, Any],
    message: str | None = None,
    *,
    poll: bool = False,
):
    id_list = [int(x) for x in ids.split(",") if x.strip().isdigit()][:100]
    deep = _deep_state(request, profile_id, window_ids=id_list, page_ids=id_list or None)
    # DR-037: a finished check no longer reloads the results under the reader. Checked scores land in place on their
    # cards (out-of-band swaps below); the finished bar offers "Show checked jobs first", which regroups on request.
    reload_results = False
    regroup = poll and deep["status"] not in rerank_jobs.ACTIVE and bool(deep["fits"])
    return render(
        request,
        "partials/deep_check.html",
        _sid=sid,
        profile_id=profile_id,
        deep=deep,
        ids=",".join(str(i) for i in id_list),
        oob_ids=[i for i in id_list if i in deep["fits"]],
        use_llm=_use_llm(request, profile_id),
        message=message,
        filters=f,
        filter_query=_filter_query(f),
        reload_results=reload_results,
        regroup=regroup,
    )


@router.post("/p/{profile_id}/deep-check", response_class=HTMLResponse)
def deep_check_start(
    profile_id: int,
    request: Request,
    ids: str = "",
    age: str = "",
    remote: str = "",
    seniority: list[str] = Query(default=[]),  # noqa: B008 - FastAPI query list
    source: str = "",
    min_fit: str = "0",
):
    """Reranks the top 10 of the feed AS FILTERED ON SCREEN (the filters ride in the query string)."""
    try:
        sid, _row = _owned_profile(request, profile_id)
    except PageError as err:
        if is_htmx(request):
            return HTMLResponse("", headers={"HX-Refresh": "true"})
        return error_page(request, err)
    f = _feed_filters(age, remote, seniority, source, min_fit)
    message = None
    try:
        resp = match_api.start_rerank(
            profile_id,
            request,
            profile_api.get_llm_client(request),
            min_fit=float(f["min_fit"]),
            max_age_days=int(f["age"]) if f["age"] else None,
            remote=f["remote"],
            seniority=",".join(f["seniority"]) or None,
            source=f["source"] or None,
        )
        if resp.status_code == 429:
            message = "Lots of fit checks are running right now. Try again in a few seconds."
    except HTTPException:
        message = "That profile is gone. Upload your resume again."
    if not is_htmx(request):
        q = _filter_query(f)
        return _redirect(f"/p/{profile_id}/feed{'?' + q if q else ''}#deep-check")
    return _deep_response(request, profile_id, sid, ids, f, message)


@router.get("/p/{profile_id}/deep-check", response_class=HTMLResponse)
def deep_check_poll(
    profile_id: int,
    request: Request,
    ids: str = "",
    age: str = "",
    remote: str = "",
    seniority: list[str] = Query(default=[]),  # noqa: B008 - FastAPI query list
    source: str = "",
    min_fit: str = "0",
):
    try:
        sid, _row = _owned_profile(request, profile_id)
    except PageError as err:
        if is_htmx(request):
            return HTMLResponse("", headers={"HX-Refresh": "true"})
        return error_page(request, err)
    f = _feed_filters(age, remote, seniority, source, min_fit)
    if not is_htmx(request):
        q = _filter_query(f)
        return _redirect(f"/p/{profile_id}/feed{'?' + q if q else ''}#deep-check")
    return _deep_response(request, profile_id, sid, ids, f, poll=True)


# ------------------------------------------------------------------------------------------------ job detail


@router.get("/jobs/{job_id}/pane", response_class=HTMLResponse)
def job_pane(job_id: int, request: Request, p: int | None = None):
    """v3 R3: the desktop feed's detail pane (partials/job_pane.html), loaded by HTMX beside the list. Same access
    rules as job_page (registered before it): `?p=` scores only for a profile this session owns, else the session's
    own newest profile; a private job another session brought in is a 404. Never indexed; a non-HTMX request (no JS,
    a copied URL) goes to the job page."""
    if not is_htmx(request):
        return _redirect(f"/jobs/{job_id}" + (f"?p={p}" if p is not None else ""))
    noindex = {"X-Robots-Tag": "noindex"}
    sid = _sid(request)
    profile_id = None
    if p is not None and sid and profile_store.get_profile_row(_db(request), p, sid) is not None:
        profile_id = p  # only score against a profile this session owns
    elif sid:
        profile_id = profile_store.latest_profile_id(_db(request), sid)
    from joblens.jobs.detail import job_detail

    job = job_detail(
        _db(request),
        job_id,
        profile_id=profile_id,
        owner=_owner(request),
        llm_enabled=bool(request.app.state.settings.llm_enabled),
    )
    if job is None:
        miss = render(request, "partials/job_pane.html", 404, _sid=sid, job=None, profile_id=profile_id)
        return _with_headers(miss, noindex)
    if (pane_pid := job.get("profile_id")) is not None:
        # DR-022: the pane shows the card's fit, never job_detail's out-of-window cached check (the card says
        # "estimate" for it). A cold-created demo's window is the unfiltered page 1, as the feed renders it.
        def _page1() -> list[int]:
            feed = match_api.get_feed(pane_pid, request, limit=PAGE_SIZE, offset=0)
            return [int(it["job_id"]) for it in feed["items"]]

        job["fit"] = _card_fits(request, pane_pid, _page1)[1].get(job_id)
    _track_job_viewed(request, job, "pane")
    out = render(
        request,
        "partials/job_pane.html",
        _sid=sid,
        job=job,
        profile_id=profile_id,
        saved_status=job.get("saved"),
        use_llm=_use_llm(request, profile_id) if profile_id else False,
    )
    return _with_headers(out, noindex)


def _with_headers(resp: Response, headers: dict[str, str]) -> Response:
    for k, v in headers.items():
        resp.headers[k] = v
    return resp


def _fit_state(job: dict[str, Any]) -> str:
    fit = job.get("fit")
    if fit and fit.get("source") != "fallback":
        return "checked"
    return "estimate" if job.get("score") else "none"


def _track_job_viewed(request: Request, job: dict[str, Any], via: str) -> None:
    """job_viewed (spec 6.1): ids, the source key and the score the page shows; never the job text or its URLs."""
    fit, sc = job.get("fit") or {}, job.get("score") or {}
    score = fit.get("score") if _fit_state(job) == "checked" else sc.get("score")
    sources = job.get("sources") or []
    request.state.analytics_is_demo = analytics.lazy(
        lambda: _is_demo_profile(request, job.get("profile_id")), default=False
    )
    analytics.track(
        "job_viewed",
        request=request,
        props={
            "job_id": int(job["id"]),
            "via": via,
            "job_source": sources[0].get("source_id") if sources else None,
            "fit_state": _fit_state(job),
            "score": score,
        },
    )


@router.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(job_id: int, request: Request, p: int | None = None):
    sid = _sid(request)
    profile_id = None
    if p is not None and sid and profile_store.get_profile_row(_db(request), p, sid) is not None:
        profile_id = p  # only score against a profile this session owns
    elif sid:
        # RA-8: no (or a foreign) ?p falls back to the session's own newest profile, as /jobs/{id}/fit does; never
        # another session's. A visitor without a session (crawlers) still gets the public page.
        profile_id = profile_store.latest_profile_id(_db(request), sid)
    try:
        from joblens.jobs.detail import job_detail
    except ImportError:  # pragma: no cover - before the jobs module lands
        return error_page(request, _not_found("job"))
    owner = _owner(request)
    job = job_detail(
        _db(request),
        job_id,
        profile_id=profile_id,
        owner=owner,
        llm_enabled=bool(request.app.state.settings.llm_enabled),
    )
    if job is None:
        return error_page(request, _not_found("job"))
    note = None
    saved_item: dict[str, Any] = {}
    t = _tracker()
    if job.get("saved") and t is not None and owner is not None:
        saved_item = next((r for r in t.list_saved(_db(request), owner) if r.get("job_id") == job_id), {})
        note = saved_item.get("note")
    from joblens.web.fit import _trial_info  # lazy: fit.py imports this module

    _track_job_viewed(request, job, "page")
    if (
        request.query_params.get("from") == "digest"
    ):  # DR-047: a click from the email, counted without content
        analytics.track("digest_click", request=request)
    return render(
        request,
        "job.html",
        _sid=sid,
        page="job",
        job=job,
        profile_id=profile_id,
        saved_status=job.get("saved"),
        saved_note=note,
        saved_item=saved_item,
        use_llm=_use_llm(request, profile_id) if profile_id else False,
        trial=_trial_info(request, sid),  # the top bar's free-check meter and the side panel
        can_save=owner is not None,  # activation R4: no session -> Save is a sign-in trigger, not a POST form
    )


# ------------------------------------------------------------------------------------------------ save / track


def _tracker_or_error(request: Request):
    t, owner = _tracker(), _owner(request)
    if t is None:
        raise PageError(503, "Tracking is warming up", "Saving jobs isn't available yet. Try again shortly.")
    if owner is None:
        # a GET page (/saved, /tracker) comes back to itself; a POST endpoint is not a page: back to /saved
        raise _save_signin(_here(request) if request.method == "GET" else APPS)
    return t, owner


def _save_origin(nxt: str, variant: str) -> str:
    """The save button's place, from its own `next` (job_card/job_pane: the feed; job.html; fit_report.html)."""
    if nxt.startswith("/p/"):
        return "pane" if variant == "text" else "feed"
    if nxt.startswith("/jobs/"):
        return "job_page"
    if nxt.startswith("/fit/"):
        return "fit_report"
    return "saved"


def _here(request: Request) -> str:
    return request.url.path + ("?" + request.url.query if request.url.query else "")


def _save_signin(back: str) -> PageError:
    """Activation R4: no session at a save/keep moment asks to sign in (never an "Upload a resume" wall). `back` is
    the page the sign-in returns to; app.js opens the popup for any a[href^="/signin"] (error.html's cta link)."""
    from urllib.parse import quote

    nxt = _signin_next(back)
    return PageError(
        401,
        "Sign in to save jobs",
        "Saved jobs and the tracker belong to your account, or to a guest session that starts when you upload a"
        " resume (kept for 24 hours).",
        (f"/signin?next={quote(nxt, safe='/')}", "Sign in"),
        signin=(nxt, "save-signin"),
    )


@router.post("/saved/{job_id}", response_class=HTMLResponse)
async def save_toggle(job_id: int, request: Request):
    form = await request.form()
    nxt = _safe_next(str(form.get("next") or ""), APPS_LIST)
    variant = (
        "text" if form.get("variant") == "text" else "icon"
    )  # the job page's text "Save" button keeps its form
    try:
        t, owner = _tracker_or_error(request)
    except PageError as err:
        if err.status == 401:
            # activation R4: no session. No-JS: the 401 "Sign in to save jobs" page back to `next`; HTMX: the button
            # in its sign-in-trigger form (a click opens the popup), focus kept on it. Nothing is saved.
            if is_htmx(request):
                return render(
                    request, "partials/save_button.html", job_id=job_id, status=None, error=None, nxt=nxt,
                    variant=variant, can_save=False, focus=True,
                )  # fmt: skip
            return error_page(request, _save_signin(nxt))
        if is_htmx(request):
            return render(
                request, "partials/save_button.html", job_id=job_id, status=None, error=err.title, nxt=nxt,
                variant=variant,
            )  # fmt: skip
        return error_page(request, err)
    conn = _db(request)
    action = form.get("action", "save")
    status = None
    changed = True
    if action == "unsave":
        changed = t.unsave(conn, owner, job_id)
    else:
        try:
            t.save_job(conn, owner, job_id, status="saved")
        except Exception as exc:  # unknown job id or a constraint
            log.info("save failed", extra={"job_id": job_id, "error": type(exc).__name__})
            if is_htmx(request):
                return render(
                    request, "partials/save_button.html", job_id=job_id, status=None,
                    error="Couldn't save this job.", nxt=nxt, variant=variant,
                )  # fmt: skip
            return error_page(request, _not_found("job"))
        status = t.saved_status_map(conn, owner, [job_id]).get(job_id, "saved")
    if changed:
        analytics.track(
            "job_unsaved" if action == "unsave" else "job_saved",
            request=request,
            props={"job_id": job_id, "from": _save_origin(nxt, variant)},
        )
    if is_htmx(request):
        # RA-2 (DR-014): the button names the job only when the caller may see it; anything else (another
        # session's private job, a missing id) gets the same "this job" label, so an id walk learns nothing.
        title = None
        ensure_job(conn, job_id)  # catalog mode (DR-033)
        if userjobs_store.can_view_job(conn, job_id, owner.session_id, owner.user_id):
            title_row = conn.execute("SELECT title FROM jobs WHERE id = ?", (job_id,)).fetchone()
            title = title_row[0] if title_row else None
        out = render(
            request,
            "partials/save_button.html",
            job_id=job_id,
            status=status,
            title=title,
            error=None,
            nxt=nxt,
            variant=variant,
        )
        if action != "unsave" and owner.user_id is None:  # D13: the first save invites a guest to sign in
            notes = _invite_notes(request, "save", nxt, signed_in=False)
            if notes:
                oob = templates.get_template("partials/notes.html").render(notes=notes)
                out = _append_html(out, f'<div hx-swap-oob="afterbegin:#main">{oob}</div>')
                web_notes.remember(out, request, ["save"])
        return out
    return _redirect(nxt)


def _board_ctx(request: Request, t: Any, owner: Any, **extra: Any) -> dict[str, Any]:
    rows = t.list_saved(_db(request), owner)
    columns = {s: [] for s in t.STATUSES}
    for r in rows:
        columns.setdefault(r.get("status") or "saved", []).append(r)
    return {"columns": columns, "statuses": list(t.STATUSES), "rows": rows, **extra}


def _with_scores(request: Request, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int | None]:
    """DESIGN.md Saved (RA-15): each saved job carries the one score the feed and the job page show, scored for the
    session's own newest profile (job_detail: the cached fit check when there is one, else the estimate)."""
    sid = _sid(request)
    profile_id = profile_store.latest_profile_id(_db(request), sid) if sid else None
    if not rows or profile_id is None:
        return rows, profile_id
    from joblens.jobs.detail import job_detail

    owner = _owner(request)
    llm = bool(request.app.state.settings.llm_enabled)
    out = []
    for r in rows:
        r = dict(r)
        try:
            d = job_detail(
                _db(request), int(r["job_id"]), profile_id=profile_id, owner=owner, llm_enabled=llm
            )
        except Exception:  # pragma: no cover - the list still renders, unscored
            log.exception("saved score failed")
            d = None
        if d:
            sc = d.get("score") or {}
            r["score"] = sc.get("score")
            r["evidence"] = sc.get("evidence") or {}
            r["fit"] = d.get("fit")
            r["sources"] = d.get("sources") or []
            r["pay"] = view.salary_label(d)
        out.append(r)
    return out, profile_id


def _saved_view(request: Request, status: str = ""):
    t, owner = _tracker(), _owner(request)
    if t is not None and owner is None:
        return error_page(request, _save_signin(_here(request)))  # activation R4: 401, asks to sign in
    rows: list[dict[str, Any]] = []
    statuses = list(t.STATUSES) if t else list(view.STATUS_LABELS)
    if t is not None and owner is not None:
        rows = t.list_saved(_db(request), owner, status=status if status in statuses else None)
    rows, profile_id = _with_scores(request, rows)
    return render(
        request,
        "saved.html",
        page="applications",
        page_view="list",
        profile_id=profile_id,
        rows=rows,
        statuses=statuses,
        status=status if status in statuses else "",
        has_owner=owner is not None,
        notes=_invite_notes(
            request, "saved", APPS_LIST, signed_in=owner is None or owner.user_id is not None
        ),
    )


def _board_view(request: Request):
    t, owner = _tracker(), _owner(request)
    if t is not None and owner is None:
        return error_page(request, _save_signin(_here(request)))  # activation R4: 401, asks to sign in
    if t is None or owner is None:
        return render(
            request, "tracker.html", page="applications", has_owner=False, columns={}, statuses=[], rows=[]
        )
    notes = _invite_notes(request, "tracker", APPS, signed_in=owner.user_id is not None)
    return render(
        request,
        "tracker.html",
        page="applications",
        has_owner=True,
        notes=notes,
        **_board_ctx(request, t, owner),
    )


# DR-043: one Applications page with a Board and a List view. /saved and /tracker were two pages over the same rows;
# they stay as permanent redirects (old links, bookmarks), while the save and stage forms keep their POST paths.
APPS = "/applications"
APPS_LIST = "/applications?view=list"


@router.get("/applications", response_class=HTMLResponse)
def applications_page(request: Request, v: str = Query("board", alias="view"), status: str = ""):
    if v == "list":
        return _saved_view(request, status)
    return _board_view(request)


@router.get("/saved")
def saved_page(request: Request, status: str = ""):
    url = APPS_LIST + (f"&status={quote(status)}" if status else "")
    return RedirectResponse(url, status_code=301)


@router.get("/tracker")
def tracker_page(request: Request):
    return RedirectResponse(APPS, status_code=301)


async def _tracker_update(job_id: int, request: Request):
    form = await request.form()
    try:
        t, owner = _tracker_or_error(request)
    except PageError as err:
        if is_htmx(request):
            return HTMLResponse("", headers={"HX-Refresh": "true"})
        return error_page(request, err)
    conn = _db(request)
    nxt = _safe_next(str(form.get("next") or ""), APPS)
    announce = None
    kwargs_saved: dict[
        str, Any
    ] = {}  # V-4: the swapped /saved row puts focus back on the control that was used
    if form.get("action") == "remove":
        if t.unsave(conn, owner, job_id):
            analytics.track("job_unsaved", request=request, props={"job_id": job_id, "from": "saved"})
        announce = "Removed from your tracker."
    else:
        status = str(form.get("status") or "")
        note = form.get("note")
        kwargs: dict[str, Any] = {}
        if status in t.STATUSES:
            kwargs["status"] = status
        if note is not None:
            kwargs["note"] = str(note)[:2000]
        for field, cap in (("next_step_on", 10), ("next_step", t.NEXT_STEP_MAX)):  # DR-046
            value = form.get(field)
            if value is not None:
                kwargs[field] = str(value)[:cap]
        kwargs_saved = kwargs
        failed = None
        if kwargs:
            # analytics only: tracker_stage_changed's from_stage (I5: no read while analytics is off)
            before = analytics.lazy(lambda: t.saved_status_map(conn, owner, [job_id]).get(job_id))
            try:
                t.update_saved(conn, owner, job_id, **kwargs)
            except Exception as exc:
                log.info("tracker update failed", extra={"job_id": job_id, "error": type(exc).__name__})
                failed = (
                    "That date or next step wasn't saved. Pick the date again."
                    if isinstance(exc, ValueError)
                    else None
                )
            else:
                track_saved_change(request, before, kwargs.get("status"), kwargs.get("note"))
                if kwargs.get("next_step") or kwargs.get("next_step_on"):  # DR-046: whether, never what
                    analytics.track(
                        "tracker_next_step_saved",
                        request=request,
                        props={"has_date": bool(kwargs.get("next_step_on"))},
                    )
        if failed:
            announce = failed
        elif "status" in kwargs and "note" in kwargs:
            announce = "Changes saved."
        elif "next_step_on" in kwargs or "next_step" in kwargs:
            announce = "Note and next step saved."
        elif "status" in kwargs:
            announce = f"Moved to {view.STATUS_LABELS.get(kwargs['status'], kwargs['status'])}."
        elif "note" in kwargs:
            announce = "Note saved."
    if not is_htmx(request):
        return _redirect(nxt)
    target = request.headers.get("hx-target", "")
    if target.startswith("saved-row-"):
        rows, profile_id = _with_scores(
            request, [r for r in t.list_saved(conn, owner) if int(r.get("job_id", 0)) == job_id]
        )
        return render(
            request, "partials/saved_row.html", r=rows[0] if rows else None, job_id=job_id, statuses=list(t.STATUSES),
            announce=announce, profile_id=profile_id,
            focus="note" if ("note" in kwargs_saved or "next_step" in kwargs_saved) else "stage",
        )  # fmt: skip
    return render(
        request,
        "partials/board.html",
        **_board_ctx(
            request,
            t,
            owner,
            focus_job=job_id,
            announce=announce,
            focus_note=any(k in kwargs_saved for k in ("note", "next_step", "next_step_on")),
        ),
    )


@router.post("/tracker/{job_id}", response_class=HTMLResponse)
async def tracker_post(job_id: int, request: Request):
    return await _tracker_update(job_id, request)


@router.patch("/tracker/{job_id}", response_class=HTMLResponse)
async def tracker_patch(job_id: int, request: Request):
    return await _tracker_update(job_id, request)


# ------------------------------------------------------------------------------------------------ notes (D13)


@router.post("/notes/dismiss")
async def dismiss_note(request: Request):
    """Dismiss a returning-user note (D13): remember its key in jl_notes so it never shows again. No-JS: 303 back to
    `next`; HTMX: 200 with an empty body (the note swaps itself away)."""
    from joblens.auth.api import safe_next

    form = await request.form()
    key = str(form.get("key") or "")
    out: Response = (
        HTMLResponse("") if is_htmx(request) else _redirect(safe_next(str(form.get("next") or "")))
    )
    if web_notes.is_key(key):
        web_notes.remember(out, request, [key])
    return out


# ------------------------------------------------------------------------------------------------ delete my data


@router.get("/delete", response_class=HTMLResponse)
def delete_page(request: Request):
    sid = _sid(request)
    counts: dict[str, Any] = {"signed_in": False, "profiles": 0, "saved": 0}
    if sid:
        counts = profile_store.session_data_counts(_db(request), sid)
        counts["alert_inboxes"] = _alert_inbox_count(request, _session_user_id(request, sid))
    return render(request, "delete.html", _sid=sid, page="delete", counts=counts, deleted=None)


@router.post("/delete", response_class=HTMLResponse)
async def delete_confirm(request: Request):
    resp = await profile_api.delete_me(request)
    deleted = json.loads(bytes(resp.body)).get("deleted", {})
    out = render(request, "delete.html", page="delete", counts=None, deleted=deleted)
    for key, value in resp.raw_headers:
        if key.lower() == b"set-cookie":
            out.raw_headers.append((key, value))
    return out


# ------------------------------------------------------------------------------------------------ errors


def install_error_pages(app: Any) -> None:
    from fastapi.exception_handlers import http_exception_handler
    from starlette.exceptions import HTTPException as StarletteHTTPException

    async def http_error(request: Request, exc: StarletteHTTPException) -> Response:
        path = request.url.path
        if path.startswith("/api/") or path.startswith("/static/") or path == "/healthz":
            return await http_exception_handler(request, exc)
        if exc.status_code == 404:
            err = _not_found()
        elif exc.status_code == 405:
            err = PageError(405, "That action isn't available here", "Go back and try again from the page.")
        else:
            err = PageError(exc.status_code, "Something went wrong", str(exc.detail or "Please try again."))
        try:
            return error_page(request, err)
        except Exception:  # pragma: no cover - never fail the error page
            return HTMLResponse(f"<h1>{err.title}</h1>", status_code=err.status)

    async def server_error(request: Request, exc: Exception) -> Response:
        log.exception("unhandled error", extra={"path": request.url.path})
        if request.url.path.startswith("/api/"):
            from fastapi.responses import JSONResponse

            return JSONResponse({"detail": "Internal Server Error"}, status_code=500)
        # DESIGN.md states: "Something broke on our side" + "Try again" (the same request) + "Your data is unchanged."
        err = PageError(
            500,
            "Something broke on our side",
            "The error is logged and we'll look at it. Your data is unchanged.",
            ("/", "Go to the start"),
        )
        try:
            return error_page(request, err, retry=_retry_href(request))
        except Exception:  # pragma: no cover
            return HTMLResponse("<h1>Something broke on our side</h1>", status_code=500)

    app.add_exception_handler(StarletteHTTPException, http_error)
    app.add_exception_handler(Exception, server_error)
