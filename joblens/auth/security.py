"""HTTP hardening for the whole app (evals/SECURITY.md): security headers, a CSRF origin check and per-IP rate limits.

One middleware, installed by `joblens.main.create_app` inside the request-logging middleware (so 403/429 answers are
logged and get `Cache-Control: no-store` too).

Origin lock (AWS: Vercel rewrite -> CloudFront -> EC2), checked first. CloudFront adds the secret header
X-JobLens-Origin-Key to every request it forwards. When JOBLENS_ORIGIN_KEY is set, a request whose header does not
match (constant-time compare) gets 403 `origin_key`, unless its socket peer is 127.0.0.1 or ::1 (health checks, local
tools). Loopback is the socket peer, never client_ip(): X-Vercel-Forwarded-For is a header any caller can set (and
uvicorn rewrites the peer from X-Forwarded-For only for --forwarded-allow-ips peers, so never allow '*' there).
Neither the key nor the presented header is logged or echoed. Unset or blank: no lock.

Read-only maintenance mode (the Oracle -> AWS cutover), checked right after the origin lock: when JOBLENS_READ_ONLY is
on, POST/PUT/PATCH/DELETE on any path and sign-in (GET /auth/login/*, /auth/callback/*) get 503 `read_only` with
Retry-After: 600, before CSRF, rate limits or the body cap, so a refused write never reads a body or spends rate-limit
budget. Other GETs (and /healthz, which then reports read_only: true) work. A request without the origin key is still
a 403.

Security headers (every response):
- Content-Security-Policy: scripts, fonts, images, XHR and frames only from this origin. There are no inline scripts
  or on*= handlers in the templates (tests/test_security_web.py checks it). `style-src` keeps 'unsafe-inline'
  because two templates set a CSS custom property in a style attribute (`--w`) and htmx injects its indicator
  <style>; inline style cannot run script. `form-action` also allows the three OAuth providers because a form
  submission's redirects are checked against it.
- X-Content-Type-Options: nosniff, Referrer-Policy: strict-origin-when-cross-origin, X-Frame-Options: DENY (plus
  CSP frame-ancestors 'none'), Permissions-Policy (no camera, microphone, geolocation, payment),
  Cross-Origin-Opener-Policy: same-origin. HSTS is set by the Vercel edge (max-age 2 years, preload), not here: the
  origin only ever speaks plain HTTP to the tunnel.

CSRF (state-changing methods: POST, PUT, PATCH, DELETE). Session cookies are already SameSite=Lax; this is the
second layer. A browser request is refused (403 `csrf`) when `Sec-Fetch-Site` says cross-site or same-site, or when
`Origin` is present and is neither PUBLIC_BASE_URL's origin nor the request's own Host. Requests that carry neither
header (curl, server-to-server, very old browsers) pass. `/api/ext/*` is exempt: it authenticates with a bearer
token, never a cookie, and is called from chrome-extension:// origins (joblens.pairing.api handles its CORS).

Body size (pure ASGI, innermost): POST/PUT/PATCH/DELETE bodies over the route's cap get 413 before a handler buffers
them: resume uploads max_upload_mb + 64 KB, alert emails 2 MB + 64 KB, extension batches 4 MB, everything else 1 MB.

Rate limits (sliding window, per client IP from X-Vercel-Forwarded-For, in process memory like the pairing throttle):
see LIMITS. 429 with Retry-After; JSON for /api/*, the site's error page otherwise.
"""

from __future__ import annotations

import hmac
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import SecretStr

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_EXEMPT_PREFIXES = ("/api/ext/",)
OAUTH_FORM_HOSTS = "https://accounts.google.com https://github.com https://www.linkedin.com"

CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        f"form-action 'self' {OAUTH_FORM_HOSTS}",
        "frame-ancestors 'none'",
    ]
)

SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


# ------------------------------------------------------------------------------------------------ rate limits


@dataclass(frozen=True)
class Limit:
    name: str
    methods: frozenset[str]
    pattern: re.Pattern[str]
    max_hits: int
    window_s: float


LIMITS: tuple[Limit, ...] = (
    # New profiles (resume upload, no-JS upload, sample-resume demo): each parses a file and may queue an LLM parse.
    Limit("profile", frozenset({"POST"}), re.compile(r"^/(api/profile|start|demo)$"), 40, 3600.0),
    # GET /demo also creates a guest session and clones the sample profile into it (same bucket).
    Limit("profile", frozenset({"GET"}), re.compile(r"^/demo$"), 40, 3600.0),
    # Pasted links: each can fetch up to 6 outside URLs.
    Limit("paste", frozenset({"POST"}), re.compile(r"^/api/paste$"), 60, 3600.0),
    # Stage 3 fit checks and Fit reports: each can spend free-tier LLM calls (/check may also fetch a link).
    Limit(
        "deep_check",
        frozenset({"POST"}),
        re.compile(r"^/(api/feed/\d+/rerank|p/\d+/deep-check|check|jobs/\d+/fit)$"),
        30,
        600.0,
    ),
    # Pasted alert emails: parsing only, but each can add up to a few hundred jobs.
    Limit("alerts", frozenset({"POST"}), re.compile(r"^/api/alerts/import$"), 60, 3600.0),
    # The alert forwarding address (DR-030): each Turn off -> Turn on mints a new address row.
    Limit(
        "alerts_inbox",
        frozenset({"POST", "DELETE"}),
        re.compile(r"^/api/alerts/inbox(/confirmed)?$"),
        30,
        3600.0,
    ),
    # The same-origin UX beacon (joblens.analytics.beacon): cheap, but each hit is a PostHog event.
    Limit("ux", frozenset({"POST"}), re.compile(r"^/api/ux$"), 120, 3600.0),
    # DR-050: the sample refresher ranks at most once per 10 minutes anyway; this caps the calls themselves.
    Limit("sample_refresh", frozenset({"POST"}), re.compile(r"^/api/sample/refresh$"), 30, 3600.0),
)


class RateLimiter:
    """Sliding-window hit counter keyed by (limit name, client key). Thread-safe; bounded memory."""

    MAX_KEYS = 20_000

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._hits: dict[tuple[str, str], deque[float]] = {}
        # (limit name, key) -> the first refusal of the current window (limit_reached is sent once per window)
        self._refused: dict[tuple[str, str], float] = {}
        self._lock = threading.Lock()

    def hit(self, limit: Limit, key: str) -> float | None:
        """Record a hit. None when allowed, else the seconds until the oldest hit leaves the window."""
        now = self.clock()
        with self._lock:
            q = self._hits.setdefault((limit.name, key), deque())
            while q and q[0] <= now - limit.window_s:
                q.popleft()
            if len(q) >= limit.max_hits:
                return max(1.0, q[0] + limit.window_s - now)
            q.append(now)
            if len(self._hits) > self.MAX_KEYS:
                self._prune(now)
            return None

    def first_refusal(self, limit: Limit, key: str) -> bool:
        """True once per (limit, key) per window: the first refused hit, which is reported (`limit_reached`); the
        refusals after it in the same window are not, so a client hammering past a limit sends one event."""
        now = self.clock()
        with self._lock:
            at = self._refused.get((limit.name, key))
            if at is not None and now - at < limit.window_s:
                return False
            self._refused[(limit.name, key)] = now
            if len(self._refused) > self.MAX_KEYS:
                longest = max(lim.window_s for lim in LIMITS)
                self._refused = {k: t for k, t in self._refused.items() if t > now - longest}
            return True

    def _prune(self, now: float) -> None:
        longest = max(lim.window_s for lim in LIMITS)
        self._hits = {k: q for k, q in self._hits.items() if q and q[-1] > now - longest}

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._refused.clear()


def match_limit(method: str, path: str) -> Limit | None:
    for lim in LIMITS:
        if method in lim.methods and lim.pattern.match(path):
            return lim
    return None


# ------------------------------------------------------------------------------------------------ CSRF


def _origin_of(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}".lower() if p.scheme and p.netloc else ""


def csrf_ok(request: Request, public_base_url: str) -> bool:
    """False for a cross-site browser request that changes state (see the module docstring)."""
    if request.method not in UNSAFE_METHODS or request.url.path.startswith(CSRF_EXEMPT_PREFIXES):
        return True
    site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if site in ("cross-site", "same-site"):
        return False
    origin = (request.headers.get("origin") or "").strip().lower()
    if not origin:
        return True
    if origin == "null":
        return False
    if origin == _origin_of(public_base_url):
        return True
    host = (request.headers.get("host") or "").strip().lower()
    return bool(host) and urlsplit(origin).netloc == host


# ------------------------------------------------------------------------------------------------ body size


DEFAULT_BODY_MAX = 1024 * 1024  # forms, JSON edits, pasted links, pairing
BODY_MAX_BY_PATH: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"^/api/ext/jobs$"), 4 * 1024 * 1024),  # 100 jobs x 20k-char descriptions
    (re.compile(r"^/api/alerts/import$"), 2 * 1024 * 1024 + 64 * 1024),  # joblens.alerts.api.MAX_BYTES
)
UPLOAD_PATHS = re.compile(r"^/(api/profile|start)$")


def body_limit(path: str, max_upload_mb: int) -> int:
    if UPLOAD_PATHS.match(path):
        return max_upload_mb * 1024 * 1024 + 64 * 1024  # joblens.profile.api.MULTIPART_OVERHEAD
    for pattern, limit in BODY_MAX_BY_PATH:
        if pattern.match(path):
            return limit
    return DEFAULT_BODY_MAX


class BodyLimit:
    """Pure ASGI: refuse request bodies over the route's cap (413) before any handler buffers them. Starlette reads
    a whole JSON body into memory before validation, and the Vercel rewrite passes bodies up to ~120 MB (DR-002)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        settings = scope["app"].state.settings
        limit = body_limit(scope["path"], int(settings.max_upload_mb))
        declared = next((v for k, v in scope["headers"] if k == b"content-length"), b"")
        if declared.isdigit() and int(declared) > limit:
            response = JSONResponse(
                {"error": "too_large", "detail": f"The request body is larger than {limit // 1024} KB."},
                status_code=413,
            )
            return await response(scope, receive, send)
        seen = 0

        async def capped_receive():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise HTTPException(413, f"The request body is larger than {limit // 1024} KB.")
            return message

        return await self.app(scope, capped_receive, send)


# ------------------------------------------------------------------------------------------------ origin lock


ORIGIN_KEY_HEADER = "x-joblens-origin-key"
LOOPBACK_PEERS = frozenset({"127.0.0.1", "::1"})


def origin_ok(request: Request, origin_key: SecretStr | None) -> bool:
    """False when an origin key is set and the request neither carries it nor comes from a loopback socket peer."""
    expected = origin_key.get_secret_value().strip() if origin_key else ""
    if not expected:
        return True
    # The socket peer, never client_ip(): X-Vercel-Forwarded-For is a header any caller can send.
    if request.client is not None and request.client.host in LOOPBACK_PEERS:
        return True
    presented = request.headers.get(ORIGIN_KEY_HEADER, "")
    # As bytes: compare_digest raises on non-ASCII str, and header values arrive latin-1 decoded.
    return hmac.compare_digest(presented.encode(), expected.encode())


# ------------------------------------------------------------------------------------------------ read-only mode


READ_ONLY_RETRY_AFTER_S = 600
READ_ONLY_MESSAGE = (
    "JobLens is moving to a new server. Browsing works; uploads, saves and sign-in are back in a few minutes."
)
SIGN_IN_PREFIXES = ("/auth/login/", "/auth/callback/")  # GETs, but signing in writes a user and a session


def read_only_refuses(request: Request, read_only: bool) -> bool:
    """True when maintenance mode is on and the request would write: an unsafe method on any path, or sign-in."""
    if not read_only:
        return False
    return request.method in UNSAFE_METHODS or request.url.path.startswith(SIGN_IN_PREFIXES)


# ------------------------------------------------------------------------------------------------ middleware


def _refuse(request: Request, status: int, code: str, title: str, message: str, headers: dict | None = None):
    from joblens.auth.api import _error  # JSON for API clients, the site's error page for browsers

    if request.url.path.startswith("/api/"):
        response: Response = JSONResponse({"error": code, "detail": message}, status_code=status)
    else:
        response = _error(request, status, code, title, message)
    for k, v in (headers or {}).items():
        response.headers[k] = v
    return response


def apply_headers(response: Response) -> Response:
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    return response


def install(app: FastAPI, client_ip: Callable[[Request], str | None]) -> None:
    """Register the hardening middleware. Call it BEFORE the request-logging middleware is added."""
    limiter = RateLimiter()
    app.state.rate_limiter = limiter
    app.add_middleware(BodyLimit)  # inside the middleware below, so its 413s get the headers too

    @app.middleware("http")
    async def security(request: Request, call_next):
        settings = request.app.state.settings
        if not origin_ok(request, settings.origin_key):
            return apply_headers(
                _refuse(
                    request,
                    403,
                    "origin_key",
                    "This address is not public",
                    f"Open JobLens at {settings.public_base_url}.",
                )
            )
        if read_only_refuses(request, settings.read_only):
            return apply_headers(
                _refuse(
                    request,
                    503,
                    "read_only",
                    "Back in a few minutes",
                    READ_ONLY_MESSAGE,
                    {"Retry-After": str(READ_ONLY_RETRY_AFTER_S)},
                )
            )
        if not csrf_ok(request, settings.public_base_url):
            return apply_headers(
                _refuse(
                    request,
                    403,
                    "csrf",
                    "That request came from another site",
                    "For your safety JobLens only accepts changes made from its own pages. Go back and try again.",
                )
            )
        lim = match_limit(request.method, request.url.path)
        if lim is not None:
            wait = limiter.hit(lim, client_ip(request) or "unknown")
            if wait is not None:
                from joblens import analytics  # lazy: keeps this module's imports as they are

                if analytics.enabled() and limiter.first_refusal(lim, client_ip(request) or "unknown"):
                    analytics.track(
                        "limit_reached", request=request, props={"limit": "rate_limit", "where": lim.name}
                    )
                return apply_headers(
                    _refuse(
                        request,
                        429,
                        "rate_limited",
                        "Slow down a little",
                        f"Too many requests of this kind from your network. Try again in {int(wait // 60) + 1}"
                        " minute(s).",
                        {"Retry-After": str(int(wait) + 1)},
                    )
                )
        return apply_headers(await call_next(request))
