"""P6 accounts API: OAuth sign-in (Google, GitHub, LinkedIn), guest-session upgrade, sign-out and Gmail sync.

GET  /api/auth/providers            -> {providers: [{id, name, enabled, gmail}], user: null | {id, display_name,
                                       email, google_gmail, providers}}
GET  /auth/login/{provider}?next=/p  -> 302 to the provider (state + PKCE verifier in a signed 10-minute cookie), or
                                       404 'coming soon' (JSON or HTML) when the provider's keys are absent.
                                       ?gmail=1 (Google only) also asks for gmail.readonly (offline, prompt=consent).
GET  /auth/callback/{provider}       -> checks state, exchanges the code (with the PKCE verifier), reads the
                                       userinfo, signs in (upgrading the guest session) and 303s to `next` (a
                                       profile or fit report page the user can't open, e.g. the guest's /demo
                                       left behind at sign-in, becomes the user's feed, or / without a profile).
                                       Any failure: a friendly 400 page (or JSON), never a stack trace. A sign-in
                                       method its owner unlinked is refused: 409, no session (RA4-I1).
POST /auth/logout                    -> ends a signed-in session (303 to `next`, or JSON for API clients).
GET  /auth/login/{provider}?link=1   -> link mode (DR-021): a signed-in user adds a sign-in method (a guest gets a
                                       303 to /connect). The signed state carries the uid ("l"); the callback checks
                                       the session still belongs to it, links the identity, keeps the session and
                                       303s to `next` (default /account). An identity of another user: 409.
                                       Link mode never asks for Gmail (?gmail=1 is ignored; Gmail is its own grant).
POST /auth/unlink/{provider}         -> removes a sign-in method (all of the user's identities of that provider),
                                       never the last one (409); Google also ends the Gmail grant. 303 /account or
                                       JSON {unlinked, google_revoked, providers}.
POST /api/gmail/sync                 -> 202 {run_id, poll}; 401 {error: sign_in}; 403 {error: connect_google}.
GET  /api/gmail/sync/{run_id}        -> {run_id, status: running|ok|error, items_seen, items_new, error, ...}
POST /api/gmail/disconnect           -> revokes the Google grant (best effort) and deletes it.

See docs/accounts.md.
"""

from __future__ import annotations

import hmac
import html
import logging
import re
import secrets
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders

from joblens import analytics
from joblens.analytics import deletions, identity
from joblens.auth import crypto, gmail, store, tokens
from joblens.auth.providers import (
    GMAIL_SCOPE,
    PROVIDERS,
    AuthError,
    Identity,
    authorize_url,
    credentials,
    exchange_code,
    fetch_identity,
    redirect_uri,
)
from joblens.config import Settings
from joblens.db import connect
from joblens.profile.store import latest_profile_id, owned_where, session_for_token, token_hash

log = logging.getLogger("joblens.auth")

router = APIRouter(tags=["auth"])

COOKIE = "jl_sid"  # same cookie as joblens.profile.api.COOKIE
HELD_COOKIE = "jl_held"  # same cookie as joblens.profile.api.HELD_COOKIE (DR-045)
HELD_MAX_AGE_S = 24 * 3600  # a held guest upload lives no longer than guest data does
STATE_COOKIE = "jl_oauth"
STATE_PATH = "/auth/callback"
STATE_MAX_AGE_S = 600


# ------------------------------------------------------------------------------------------------ helpers


def safe_next(value: str | None, default: str = "/") -> str:
    """Only same-site relative paths: '/x?y' yes; '//evil', '/\\evil', 'https://..', control chars no."""
    if not value or len(value) > 512 or not value.startswith("/") or value.startswith(("//", "/\\")):
        return default
    if any(ord(ch) < 0x20 or ch in "\\\x7f" for ch in value):
        return default
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return default
    return value


_OWNED_PAGE = re.compile(r"/(?:p/(\d+)|fit/([\w-]+))(?:[/?#]|$)")  # a profile's pages, a fit report's page


def _landing(conn: sqlite3.Connection, nxt: str, sid: str) -> str:
    """Where the callback sends the signed-in session `sid`: `nxt`, unless it is a profile or fit report page the
    session can't open. That happens when a guest signs in from a page of the /demo profile (the fit check's sign-in
    link on the demo feed, a report made from the demo): the demo stays with the guest session (R11b). The user then
    lands on their own feed, or on the home page when they have no profile."""
    m = _OWNED_PAGE.match(nxt)
    if m is None:
        return nxt
    table, key = ("profiles", m[1]) if m[1] else ("fit_reports", m[2])
    where, args = owned_where(sid)
    if conn.execute(f"SELECT 1 FROM {table} WHERE id = ? AND {where}", (key, *args)).fetchone():
        return nxt
    pid = latest_profile_id(conn, sid)
    return f"/p/{pid}/feed" if pid else "/"


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _wants_json(request: Request) -> bool:
    accept = request.headers.get("accept", "")
    return "application/json" in accept and "text/html" not in accept


def _error(
    request: Request, status: int, code: str, title: str, message: str, cta: tuple[str, str] | None = None
) -> Response:
    if _wants_json(request):
        return JSONResponse({"error": code, "detail": message}, status_code=status)
    try:
        from joblens.web.router import PageError, error_page  # the site's error page, when available

        return error_page(request, PageError(status, title, message, cta or ("/", "Go to the start")))
    except Exception:  # never fail the error page
        link = f'<p><a href="{html.escape((cta or ("/", ""))[0])}">Continue</a></p>'
        return HTMLResponse(
            f"<!doctype html><title>{html.escape(title)}</title><h1>{html.escape(title)}</h1>"
            f"<p>{html.escape(message)}</p>{link}",
            status_code=status,
        )


def _coming_soon(request: Request, what: str) -> Response:
    return _error(
        request,
        404,
        "coming_soon",
        f"{what} is coming soon",
        f"{what} isn't switched on yet. Guest mode works without an account: upload a resume to get your feed.",
        ("/start", "Continue as a guest"),
    )


def _set_session_cookie(response: Response, token: str) -> None:
    """The signed-in session cookie, Max-Age USER_TTL (30 days): set at sign-in, re-set on renewal
    (renew_session_cookie)."""
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(store.USER_TTL.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


def renew_session_cookie(headers: MutableHeaders, token: str) -> None:
    """A session that store.touch renewed keeps its token: add the same cookie (_set_session_cookie) to a response's
    headers again, so its Max-Age starts again at 30 days and the browser keeps it as long as the server keeps the
    session (no new token, no new session row). `headers`: a Response's, or an ASGI http.response.start message's
    (MutableHeaders(scope=message), joblens.main.SessionTouch). A response that already sets or clears jl_sid
    (sign-in, sign-out, a new guest session) keeps its own cookie."""
    if any(v.startswith(f"{COOKIE}=") for v in headers.getlist("set-cookie")):
        return
    renewed = Response()
    _set_session_cookie(renewed, token)
    for value in renewed.headers.getlist("set-cookie"):
        headers.append("set-cookie", value)


def _clear_state(response: Response) -> None:
    response.delete_cookie(STATE_COOKIE, path=STATE_PATH, secure=True, httponly=True, samesite="lax")


def _db_opener(request: Request):
    settings = _settings(request)
    shared = request.app.state.db

    def open_conn() -> tuple[sqlite3.Connection, bool]:
        if str(settings.db_path) == ":memory:":
            return shared, False
        return connect(settings.db_path), True

    return open_conn


# ------------------------------------------------------------------------------------------------ analytics


def _user_analytics_id(conn: sqlite3.Connection, uid: int) -> str | None:
    """`u_<users.uid>` (spec 5): the only analytics id with a PostHog person. Never raises."""
    try:
        row = conn.execute("SELECT uid FROM users WHERE id = ?", (uid,)).fetchone()
    except Exception:  # noqa: BLE001 - analytics never breaks a handler
        log.debug("analytics user id failed", exc_info=True)
        return None
    return identity.user_id(row[0]) if row and row[0] else None


def _guest_before_sign_in(conn: sqlite3.Connection, token: str | None) -> str | None:
    """The `g_` id of the browser's guest session, read before sign_in replaces it (`prev_guest`, spec 5.1).
    Never raises."""
    try:
        sid = session_for_token(conn, token)
        if sid is None:
            return None
        row = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (sid,)).fetchone()
    except Exception:  # noqa: BLE001 - analytics never breaks a sign-in
        log.debug("prev_guest lookup failed", exc_info=True)
        return None
    return identity.guest_id(sid) if row and row[0] is None else None


def _track_signed_in(
    request: Request,
    provider: str,
    uid: int,
    ident: Identity,
    info: dict[str, Any],
    gmail_granted: bool,
    prev_guest: str | None,
) -> None:
    """`signed_in` under the account's `u_` id. No $identify / alias is ever sent: the guest session is followed
    only through `prev_guest`. The email decides the internal flag and is never sent itself."""
    if not analytics.enabled():
        return  # analytics off: no id or user_info reads (I5)
    try:
        conn = request.app.state.db
        did = _user_analytics_id(conn, uid)
        if did is None:
            return
        info_now = store.user_info(conn, uid) or {}
        props: dict[str, Any] = {
            "provider": provider,
            "new_user": bool(info["created"]),
            "moved_guest_data": any(info.get("moved", {}).values()),
            "gmail_granted": gmail_granted,
        }
        if prev_guest:
            props["prev_guest"] = prev_guest
        person: dict[str, Any] = {
            "last_provider": provider,
            "gmail_connected": bool(info_now.get("google_gmail")),
            "providers_linked": sorted(set(info_now.get("providers") or [])),
        }
        if analytics.internal_email(info_now.get("email")) or analytics.internal_email(ident.email):
            person["$internal_or_test_user"] = True
        set_once = None
        if info["created"]:
            set_once = {"signup_provider": provider, "signup_date": datetime.now(UTC).date().isoformat()}
        analytics.track(
            "signed_in", request=request, distinct_id=did, props=props, set_props=person, set_once=set_once
        )
    except Exception:  # noqa: BLE001 - analytics never breaks a sign-in
        log.debug("signed_in event failed", exc_info=True)


# ------------------------------------------------------------------------------------------------ sign-in


@router.get("/api/auth/providers")
def providers(request: Request) -> dict[str, Any]:
    settings = _settings(request)
    conn = request.app.state.db
    can_store = tokens.grant_storage_available(settings)
    out = []
    for p in PROVIDERS.values():
        enabled = credentials(settings, p.id) is not None
        out.append(
            {
                "id": p.id,
                "name": p.name,
                "enabled": enabled,
                "gmail": p.id == "google" and enabled and can_store and settings.gmail_connect,
            }
        )
    uid = store.session_user(conn, request.cookies.get(COOKIE))
    return {"providers": out, "user": store.user_info(conn, uid) if uid is not None else None}


def _same_site_referer(request: Request, settings) -> bool:
    from urllib.parse import urlsplit

    try:
        ref = urlsplit(request.headers.get("referer", "")).netloc.rsplit("@", 1)[-1].split(":", 1)[0].lower()
        own = urlsplit(settings.public_base_url).netloc.split(":", 1)[0].lower()
    except ValueError:
        return False
    return bool(ref) and ref.removeprefix("www.") == own.removeprefix("www.")


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


@router.get("/auth/login/{provider}")
def login(
    provider: str,
    request: Request,
    next: str | None = None,
    gmail: str | None = None,
    link: str | None = None,
) -> Response:
    settings = _settings(request)
    p = PROVIDERS.get(provider)
    if p is None:
        return _error(request, 404, "unknown_provider", "Nothing here", "That sign-in option doesn't exist.")
    creds = credentials(settings, p.id)
    if creds is None:
        return _coming_soon(request, f"Sign in with {p.name}")
    linking = _truthy(link)
    want_gmail = _truthy(gmail) and not linking  # link mode never asks for Gmail (RA4-X): it is its own grant
    # DR-029: never ask Google for gmail.readonly while Gmail connect is off (the unverified-app screen).
    if want_gmail and (
        p.id != "google" or not tokens.grant_storage_available(settings) or not settings.gmail_connect
    ):
        return _coming_soon(request, "Gmail job-alert sync")
    link_uid: int | None = None
    if linking:  # link mode (DR-021): only a signed-in user can add a sign-in method
        link_uid = store.session_user(request.app.state.db, request.cookies.get(COOKIE))
        if link_uid is None:
            return RedirectResponse("/connect", status_code=303)
    nxt = safe_next(next, "/account" if link_uid is not None else "/connect" if want_gmail else "/")
    state = secrets.token_urlsafe(24)
    verifier, challenge = crypto.pkce_pair()
    data: dict[str, Any] = {"p": p.id, "s": state, "v": verifier, "n": nxt, "g": want_gmail}
    if link_uid is not None:
        data["l"] = link_uid
    cookie = crypto.sign(settings, data)
    url = authorize_url(p, creds[0], redirect_uri(settings, p.id), state, challenge, gmail=want_gmail)
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(
        STATE_COOKIE,
        cookie,
        max_age=STATE_MAX_AGE_S,
        path=STATE_PATH,
        secure=True,
        httponly=True,
        samesite="lax",
    )
    analytics.track(
        "signin_started",
        request=request,
        props={
            "provider": p.id,
            "gmail": want_gmail,
            "link_mode": link_uid is not None,
            # DR-049: a click on a JobLens page sends a same-site Referer; scanners that GET every sign-in link do not
            "from_page": _same_site_referer(request, settings),
        },
    )
    return response


def _exchange_and_identify(provider_id: str, creds: tuple[str, str], code: str, redirect: str, verifier: str):
    p = PROVIDERS[provider_id]
    token_resp = exchange_code(p, creds, code, redirect, verifier)
    return token_resp, fetch_identity(p, token_resp)


def _finish_link(request: Request, provider_id: str, uid: int, ident: Identity, nxt: str) -> Response:
    """The callback's link mode (DR-021): attach the identity to the signed-in user `uid` and keep the current
    session (no new session, no cookie, no guest data moved). It never stores a Gmail grant: link mode doesn't ask
    for one (RA4-X). Logs carry the provider and uid only, never a token or code (R16)."""
    p = PROVIDERS[provider_id]
    conn = request.app.state.db
    try:
        result = store.link_identity(conn, uid, ident)
    except store.IdentityTaken:
        log.info("identity link refused", extra={"provider": p.id, "user_id": uid, "reason": "taken"})
        analytics.track(
            "signin_failed", request=request, props={"provider": p.id, "reason": "identity_taken"}
        )
        resp = _error(
            request,
            409,
            "identity_taken",
            f"{p.name} is linked to another account",
            f"That {p.name} account is already linked to another JobLens account.",
            (nxt, "Back to your account"),
        )
        _clear_state(resp)
        return resp
    log.info("identity linked", extra={"provider": p.id, "user_id": uid, "result": result})
    response = RedirectResponse(nxt, status_code=303)
    _clear_state(response)
    return response


# Restore-on-sign-in remote timeouts (seconds); the worker/CLI keep PgRemote's defaults (10 s / 15 s).
SIGN_IN_CONNECT_TIMEOUT_S = 3
SIGN_IN_STATEMENT_TIMEOUT_S = 5


def _restore_before_sign_in(state, settings: Settings, provider: str, subject: str) -> None:
    """Restore-on-sign-in (Plan A A9), called only with `settings.supa_restore` on.

    Runs on a short-lived connection of its own (audit SA-8): the import's transaction must never meet another
    request's open transaction on the shared `state.db` (it waits for the write lock instead)."""
    from joblens.supa import config as supa_config
    from joblens.supa import crypto as supa_crypto
    from joblens.supa.restore import maybe_restore_on_sign_in

    remote_factory = getattr(state, "supa_remote_factory", None)
    if remote_factory is None and hasattr(state, "supa_remote"):

        def make_app_remote():
            return state.supa_remote

        remote_factory = make_app_remote
    if remote_factory is None:
        dsn = supa_config.sync_dsn(supa_config.settings_env(settings))
        if dsn:
            from joblens.supa.pg import PgRemote

            def make_remote() -> PgRemote:  # short timeouts: a user is waiting on this (audit SA-7)
                return PgRemote(
                    dsn,
                    connect_timeout=SIGN_IN_CONNECT_TIMEOUT_S,
                    statement_timeout_s=SIGN_IN_STATEMENT_TIMEOUT_S,
                )

            remote_factory = make_remote

    restore_conn = connect(settings.db_path)
    try:
        maybe_restore_on_sign_in(restore_conn, remote_factory, supa_crypto.box(settings), provider, subject)
    finally:
        restore_conn.close()


@router.get("/auth/callback/{provider}")
async def callback(
    provider: str,
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> Response:
    settings = _settings(request)
    p = PROVIDERS.get(provider)
    if p is None:
        return _error(request, 404, "unknown_provider", "Nothing here", "That sign-in option doesn't exist.")
    creds = credentials(settings, p.id)
    if creds is None:
        return _coming_soon(request, f"Sign in with {p.name}")

    def fail(code_: str, message: str, nxt: str = "/") -> Response:
        analytics.track("signin_failed", request=request, props={"provider": p.id, "reason": code_})
        # the reason in the server log too: a 400 here with no trace could not be explained on 2026-12-05
        log.info(
            "sign-in failed",
            extra={"provider": p.id, "reason": code_, "provider_error": (error or "")[:60] or None},
        )
        resp = _error(request, 400, code_, "Sign-in didn't complete", message, (nxt, "Back to JobLens"))
        _clear_state(resp)
        return resp

    payload = crypto.unsign(settings, request.cookies.get(STATE_COOKIE), STATE_MAX_AGE_S)
    if payload is None or payload.get("p") != p.id:
        return fail(
            "state_expired", "This sign-in link has expired or was started in another browser. Try again."
        )
    nxt = safe_next(payload.get("n"))
    if not state or not hmac.compare_digest(str(payload.get("s", "")), state):
        return fail(
            "state_mismatch", "The sign-in response didn't match the request we sent. Try again.", nxt
        )
    link_uid = payload.get("l")
    if link_uid is not None and (
        type(link_uid) is not int
        or store.session_user(request.app.state.db, request.cookies.get(COOKIE)) != link_uid
    ):  # signed out, or someone else signed in, since the link started: link nothing, exchange nothing
        return fail(
            "link_session_changed",
            f"You signed out or switched accounts before {p.name} answered. Sign in and add {p.name} again.",
            nxt,
        )
    if error:
        return fail("cancelled", f"{p.name} sign-in was cancelled.", nxt)
    if not code or len(code) > 2048:
        return fail("no_code", f"{p.name} didn't send a sign-in code. Try again.", nxt)
    try:
        token_resp, ident = await run_in_threadpool(
            _exchange_and_identify, p.id, creds, code, redirect_uri(settings, p.id), str(payload.get("v", ""))
        )
    except AuthError as exc:
        return fail("provider_error", str(exc), nxt)
    except Exception:
        log.exception("oauth callback failed", extra={"provider": p.id})
        return fail("provider_error", f"Something went wrong talking to {p.name}. Try again.", nxt)
    conn = request.app.state.db
    if link_uid is not None:  # link mode: never signs in, never mints a session, never moves guest data
        del token_resp
        return _finish_link(request, p.id, link_uid, ident, nxt)

    # Plan A Task A9: maybe restore the account from Supabase before sign_in. Only behind JOBLENS_SUPA_RESTORE
    # (audit SA-12): the worker's SUPABASE_* in the shared env file alone build no remote and open no connection.
    if settings.supa_restore:
        await run_in_threadpool(_restore_before_sign_in, request.app.state, settings, p.id, ident.subject)

    old_token = request.cookies.get(COOKIE)
    prev_guest = analytics.lazy(lambda: _guest_before_sign_in(conn, old_token))  # analytics only (I5)
    try:
        uid, sid_token, info = store.sign_in(conn, ident, old_token)
    except store.UnlinkedIdentity:  # its owner removed it (RA4-I1): no email linking, no user, no session
        del token_resp
        log.info("sign-in refused", extra={"provider": p.id, "reason": "unlinked"})
        analytics.track(
            "signin_failed", request=request, props={"provider": p.id, "reason": "identity_unlinked"}
        )
        resp = _error(
            request,
            409,
            "identity_unlinked",
            f"This {p.name} account was removed",
            f"This {p.name} account was removed from a JobLens account. Sign in another way, then link it again"
            " from your account.",
            ("/connect", "Sign in another way"),
        )
        _clear_state(resp)
        return resp
    gmail_stored = False
    if p.id == "google" and GMAIL_SCOPE in str(token_resp.get("scope") or "").split():
        gmail_stored = tokens.store_google_grant(conn, settings, uid, token_resp)
    del token_resp
    log.info(
        "signed in",
        extra={
            "provider": p.id,
            "user_id": uid,
            "new_user": info["created"],
            "moved": info["moved"],
            "gmail": gmail_stored,
        },
    )
    _track_signed_in(request, p.id, uid, ident, info, gmail_stored, prev_guest)
    landing = _landing(conn, nxt, token_hash(sid_token))
    if info["moved"].get("held") and old_token:
        # DR-045: the account has a different resume; ask which to keep before anything is replaced
        response = RedirectResponse(f"/resume/choose?next={quote(landing, safe='/')}", status_code=303)
        response.set_cookie(
            HELD_COOKIE,
            old_token,
            max_age=int(HELD_MAX_AGE_S),
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
    else:
        response = RedirectResponse(landing, status_code=303)
    _set_session_cookie(response, sid_token)
    _clear_state(response)
    return response


@router.post("/auth/logout")
def logout(request: Request, next: str | None = None) -> Response:
    conn = request.app.state.db
    uid = analytics.lazy(lambda: store.session_user(conn, request.cookies.get(COOKIE)))  # analytics only (I5)
    ended = store.sign_out(conn, request.cookies.get(COOKIE))
    if ended and uid is not None:
        analytics.track("signed_out", request=request, distinct_id=_user_analytics_id(conn, uid))
    if _wants_json(request):
        response: Response = JSONResponse({"signed_out": ended})
    else:
        response = RedirectResponse(safe_next(next), status_code=303)
    if ended:
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return response


@router.post("/auth/unlink/{provider}")
async def unlink(provider: str, request: Request) -> Response:
    """Remove a sign-in method from the signed-in user (DR-021); never the last one. Unlinking Google also ends the
    Gmail grant: its token is read first, the grant deleted with the identity, then revoked at Google (best effort,
    as gmail_disconnect does; R5). The CSRF origin check is the app's (joblens.auth.security)."""
    p = PROVIDERS.get(provider)
    if p is None:
        return _error(request, 404, "unknown_provider", "Nothing here", "That sign-in option doesn't exist.")
    conn = request.app.state.db
    uid = store.session_user(conn, request.cookies.get(COOKIE))
    if uid is None:
        if _wants_json(request):
            return JSONResponse(
                {"error": "sign_in", "detail": "Sign in to manage your sign-in methods."}, status_code=401
            )
        return RedirectResponse("/connect", status_code=303)
    token = tokens.grant_token_for_revoke(conn, _settings(request), uid) if p.id == "google" else None
    try:
        removed = store.unlink_identity(conn, uid, p.id)
    except store.LastIdentity:
        log.info("identity unlink refused", extra={"provider": p.id, "user_id": uid, "reason": "last"})
        return _error(
            request,
            409,
            "last_identity",
            f"{p.name} is your only sign-in method",
            "You can't remove your only sign-in method.",
            ("/account", "Back to your account"),
        )
    revoked = await run_in_threadpool(tokens.revoke_google_token, token) if removed and token else False
    del token
    log.info(
        "identity unlinked",
        extra={"provider": p.id, "user_id": uid, "removed": removed, "google_revoked": revoked},
    )
    if _wants_json(request):
        info = store.user_info(conn, uid) or {}
        return JSONResponse(
            {"unlinked": removed, "google_revoked": revoked, "providers": info.get("providers", [])}
        )
    return RedirectResponse("/account", status_code=303)


# ------------------------------------------------------------------------------------------------ Gmail sync


def _gmail_user(request: Request) -> tuple[int | None, Response | None]:
    uid = store.session_user(request.app.state.db, request.cookies.get(COOKIE))
    if uid is None:
        return None, JSONResponse(
            {"error": "sign_in", "detail": "Sign in with Google to sync job alerts."}, status_code=401
        )
    return uid, None


@router.post("/api/gmail/sync", status_code=202)
def gmail_sync(request: Request) -> Response:
    uid, err = _gmail_user(request)
    if err is not None or uid is None:
        return err  # type: ignore[return-value]
    conn = request.app.state.db
    if not tokens.grant_storage_available(_settings(request)) or not tokens.has_gmail_grant(conn, uid):
        return JSONResponse(
            {
                "error": "connect_google",
                "detail": "Connect Gmail first.",
                "connect": "/auth/login/google?gmail=1",
            },
            status_code=403,
        )
    run_id = gmail.start(conn, _db_opener(request), _settings(request), uid)
    return JSONResponse({"run_id": run_id, "poll": f"/api/gmail/sync/{run_id}"}, status_code=202)


@router.get("/api/gmail/sync/{run_id}")
def gmail_sync_status(run_id: int, request: Request) -> Response:
    uid, err = _gmail_user(request)
    if err is not None or uid is None:
        return err  # type: ignore[return-value]
    status = gmail.run_status(request.app.state.db, uid, run_id)
    if status is None:
        return JSONResponse({"error": "not_found", "detail": "No such sync run."}, status_code=404)
    return JSONResponse(status)


@router.post("/api/gmail/disconnect")
async def gmail_disconnect(request: Request) -> Response:
    uid, err = _gmail_user(request)
    if err is not None or uid is None:
        return err  # type: ignore[return-value]
    conn = request.app.state.db
    token = tokens.grant_token_for_revoke(conn, _settings(request), uid)
    revoked = await run_in_threadpool(tokens.revoke_google_token, token) if token else False
    deleted = tokens.delete_grant(conn, uid)
    return JSONResponse({"disconnected": bool(deleted), "revoked": revoked})


async def delete_signed_in_user(request: Request, uid: int) -> dict[str, int]:
    """Delete-my-data for a signed-in user (called from DELETE /api/me): revoke the Google grant (best effort),
    queue the PostHog deletion of the account's analytics id (spec 5.1; before the users row and its uid go), then
    delete everything. `data_deleted` is sent under a fresh random id, never the account's."""
    conn = request.app.state.db
    token = tokens.grant_token_for_revoke(conn, _settings(request), uid)
    revoked = await run_in_threadpool(tokens.revoke_google_token, token) if token else False
    did = _user_analytics_id(conn, uid)
    if did is not None:
        try:
            deletions.queue(conn, did)
        except Exception:  # noqa: BLE001 - analytics never blocks the user's own deletion (spec 3, 5.1)
            log.error("analytics deletion not queued", exc_info=True)
    deleted = store.delete_user_data(conn, uid)
    deleted["google_revoked"] = int(revoked)
    log.info("user deleted", extra={"user_id": uid, "google_revoked": revoked})
    track_data_deleted(request, "account")
    return deleted


def track_data_deleted(request: Request, scope: str) -> None:
    """`data_deleted` (spec 6.1) under a one-off `d_` id: personless, and never tied to the deleted account or
    guest session."""
    analytics.track(
        "data_deleted",
        request=request,
        distinct_id="d_" + uuid.uuid4().hex[:16],
        props={"scope": scope},
    )
