"""FastAPI application factory."""

from __future__ import annotations

import logging
import os
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from joblens import __version__, analytics
from joblens.auth import store as auth_store
from joblens.auth.api import COOKIE as SESSION_COOKIE
from joblens.auth.api import renew_session_cookie
from joblens.config import Settings, get_settings
from joblens.db import connect, migrate
from joblens.health import HealthProbe
from joblens.logging import setup_logging
from joblens.profile.api import router as profile_router
from joblens.profile.store import token_hash

log = logging.getLogger("joblens.api")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level, settings.log_json)

    def startup(app: FastAPI) -> None:
        """Open the database and the probes. Runs from the ASGI lifespan, or once at import on a serverless
        platform whose runtime may not send lifespan events (deploy/vercel/app). JOBLENS_MIGRATE_ON_START=0 skips
        the migration pass (run once at deploy instead): on a remote database it costs a round trip per migration."""
        if getattr(app.state, "db", None) is not None:
            return
        conn = connect(settings.db_path)
        applied = migrate(conn) if os.environ.get("JOBLENS_MIGRATE_ON_START", "1") != "0" else []
        app.state.db = conn
        app.state.health = HealthProbe(
            settings.db_path, conn, settings=settings
        )  # QA-05: own read connection + cached count
        log.info("startup", extra={"db": str(settings.db_path), "migrations_applied": applied})
        analytics.init(settings)
        # S5: load the ranking caches (job snapshot, vector index, query model) in a background thread, read-only,
        # so the first feed after a restart is fast. Returns at once; off under pytest and with JOBLENS_WARMUP=0.
        from joblens.match import warmup

        def demo_sample():
            from joblens.profile.api import _as_of
            from joblens.web import demo as web_demo

            s = web_demo.sample(_as_of())  # parses once (~1 s) and caches it
            return s.profile, s.prefs

        def demo_precheck(conn):
            # The demo's budget-bounded real pre-check of the sample's top jobs, as the warm-up's last step: after
            # its ranking, in its thread, behind its memory guard (one ranking at a time). Writes go through a
            # connection on the configured database; the warm-up's own connection stays read-only.
            from joblens.web import demo as web_demo

            web_demo.warm_sample_deep_check(conn, db_path=str(settings.db_path))

        if warmup.enabled(settings.db_path):
            from joblens.profile.api import _as_of
            from joblens.web import demo as web_demo

            # The warm-up owns this month's demo warm-up, so the landing page doesn't start a second ranking (and
            # pre-check) in its own thread next to it, outside the memory guard.
            web_demo.claim_warm(_as_of())
        app.state.warmup = warmup.start_if_enabled(settings.db_path, demo_sample, demo_precheck)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        startup(app)
        yield
        analytics.shutdown()
        app.state.health.close()
        app.state.db.close()
        app.state.db = None  # a later lifespan (tests reuse the app) opens a fresh connection

    # redirect_slashes=False: the slash redirect builds an absolute URL from Host and leaks the tunnel
    # host behind the Vercel proxy (S4).
    app = FastAPI(title="JobLens", version=__version__, lifespan=lifespan, redirect_slashes=False)
    app.state.settings = settings
    app.state.startup = lambda: startup(app)
    app.include_router(profile_router)
    from joblens.match.api import router as feed_router  # P4 ranked feed

    app.include_router(feed_router)
    from joblens.jobs.api import router as jobs_router  # P5 job detail
    from joblens.tracker.api import router as tracker_router  # P5 saved jobs + tracker

    app.include_router(jobs_router)
    app.include_router(tracker_router)
    # P6 per-user sync: sign-in, Gmail alerts, extension pairing, pasted links.
    from joblens.alerts.api import router as alerts_router
    from joblens.alerts.inbox_api import router as alerts_inbox_router  # DR-030 forwarding address
    from joblens.auth.api import router as auth_router
    from joblens.pairing.api import router as pairing_router
    from joblens.paste.api import router as paste_router

    for r in (auth_router, alerts_router, alerts_inbox_router, pairing_router, paste_router):
        app.include_router(r)
    from joblens.web.prep import router as prep_router  # DR-035 interview prep

    app.include_router(prep_router)
    # PostHog B6: the same-origin UX beacon (POST /api/ux).
    from joblens.analytics.beacon import router as ux_router

    app.include_router(ux_router)

    # Sliding signed-in sessions and last seen (Plan A, task A3). Added before the security middleware, so it runs
    # inside it: a request refused with 403 or 429 never touches a session (test_refused_request_never_touches_a_session).
    app.state.touch_throttle = auth_store.TouchThrottle()
    app.add_middleware(SessionTouch)

    # Security headers, CSRF origin check, per-IP rate limits (evals/SECURITY.md). Added first so the logging
    # middleware below wraps it and also logs its 403/429 answers.
    from joblens.auth.security import install as install_security

    install_security(app, client_ip)

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        start = time.perf_counter()
        request_id = request.headers.get("x-vercel-id") or uuid.uuid4().hex[:16]
        response = await call_next(request)
        # Dynamic responses must never be cached by the Vercel edge (S4).
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["X-Request-Id"] = request_id
        log.info(
            "request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "ms": round((time.perf_counter() - start) * 1000, 1),
                "request_id": request_id,
                "client_ip": client_ip(request),
            },
        )
        return response

    # PostHog B2: `$pageview` for full-page HTML GETs (route templates, no bots, no query strings).
    from joblens.analytics.web import install_pageviews

    install_pageviews(app)

    @app.get("/healthz")
    def healthz(request: Request):
        # Not on the shared connection: it queued /healthz behind any request busy on it (QA-05). The probe runs
        # one tiny query on its own read-only connection and caches the open-job count for 60 s.
        try:
            snap = request.app.state.health.check()
        except Exception as exc:  # surfaced to the uptime check
            log.exception("healthz failed")
            return JSONResponse({"status": "error", "error": type(exc).__name__}, status_code=503)
        return {
            "status": "ok",
            "version": __version__,
            "schema": snap.schema,
            "open_jobs": snap.open_jobs,
            "supa": snap.supa,
        } | ({"read_only": True} if request.app.state.settings.read_only else {})

    from joblens.web import mount as mount_web  # P5 web pages, /static and HTML error pages

    mount_web(app)

    return app


class SessionTouch:
    """Sliding signed-in sessions and last seen (Plan A, task A3), a pure ASGI middleware.

    When the handler's response starts, touch the request's jl_sid session (auth.store.touch) unless the throttle
    (app.state.touch_throttle, keyed by sessions.id) saw it in the last minute: in a worker thread, never on the
    event loop, on a short-lived connection of its own with a 250 ms busy timeout (auth.store.touch_session). A
    renewed session gets the same token back in its cookie with a 30-day Max-Age (auth.api.renew_session_cookie).
    Only responses no shared cache may store (`touch_allowed`) touch or carry that cookie; static files and icons
    (`Cache-Control: public`) leave the touch to the next private response.
    Best effort: a failed touch is logged and the response goes out unchanged.

    Not @app.middleware("http"): it runs inside joblens.auth.security's BodyLimit, whose 413 for an oversized
    chunked body is an HTTPException raised from receive(); BaseHTTPMiddleware reads the body inside a task group,
    which turns that exception into an ExceptionGroup and the 413 into a 500."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        token = HTTPConnection(scope).cookies.get(SESSION_COOKIE) if scope["type"] == "http" else None
        if not token or len(token) > 200:  # what profile.store.session_for_token accepts
            await self.app(scope, receive, send)
            return
        sid = token_hash(token)
        state = scope["app"].state

        async def send_touched(message: Message) -> None:
            if (
                message["type"] == "http.response.start"
                # never on a response a shared cache may store (static files, icons): the renewal cookie is the
                # session's bearer token. Checked before the throttle, so the slot and the renewal wait for the
                # next private response (review A3-I1).
                and touch_allowed(_cache_control(message))
                and state.touch_throttle.due(sid)
            ):
                try:
                    touched = await run_in_threadpool(
                        auth_store.touch_session, state.settings.db_path, state.db, sid
                    )
                except Exception:
                    log.exception("session touch failed")
                else:
                    if touched.renewed:
                        message.setdefault("headers", [])
                        renew_session_cookie(MutableHeaders(scope=message), token)
            await send(message)

        await self.app(scope, receive, send_touched)


def touch_allowed(cache_control: str | None) -> bool:
    """May a response with this Cache-Control touch the session (and carry its renewed cookie)? Only when no shared
    cache may store it: the header is absent (a dynamic response; the app's middleware adds no-store later) or has
    a `no-store` or an unqualified `private` directive. Anything else (public, s-maxage, a bare max-age, no-cache,
    `private="field"`) may be shared, so the touch waits for the next private response (ruling RA3-I1)."""
    if cache_control is None:
        return True
    directives = {d.strip().lower() for d in cache_control.split(",")}
    return "no-store" in directives or "private" in directives


def _cache_control(message: Message) -> str | None:
    """The http.response.start message's Cache-Control (repeated headers joined), None when it has none."""
    values = Headers(raw=message.get("headers", [])).getlist("cache-control")
    return ", ".join(values) if values else None


def client_ip(request: Request) -> str | None:
    """Real client IP behind Vercel and the tunnel (DR-002): X-Vercel-Forwarded-For only, else the socket peer.

    X-Forwarded-For is NOT read: any client can send it, so trusting it would let one client pick a fresh IP per
    request and walk around the per-IP limits (pairing-code throttle, joblens.auth.security rate limits)."""
    value = request.headers.get("x-vercel-forwarded-for")
    if value and value.split(",")[0].strip():
        return value.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


app = create_app()
