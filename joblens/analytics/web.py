"""Server-side `$pageview` (spec 2026-11-05 section 6.1): one event per full-page HTML GET, sent by a middleware after
the handler answered. The page is named by its route template (`/fit/:rid`, never the token; `(not found)` for a 404,
never the requested path), the referrer is sent only when it is another site and never with its query, and HTMX
partials, static files, icons, robots/sitemap/healthz, HEAD requests and bots send nothing."""

from __future__ import annotations

import logging
import re
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from starlette.background import BackgroundTask

from joblens import analytics

log = logging.getLogger("joblens.analytics")

NOT_FOUND = "(not found)"
UTM_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term")
UTM_MAX = 80
PAGE_STATUSES = frozenset({200, 404})
SKIP_PREFIXES = ("/static/", "/api/", "/auth/", "/apple-touch-icon")
SKIP_PATHS = frozenset({"/healthz", "/favicon.ico", "/robots.txt", "/sitemap.xml", "/manifest.webmanifest"})
# Headless QA and scripted clients; crawlers and link previews are `notes.is_crawler`.
_HEADLESS = re.compile(r"headless|lighthouse|playwright|puppeteer|prerender|python-|curl/|wget|httpx", re.I)
_PARAM = re.compile(r"\{([^}:]+)(?::[^}]*)?\}")
REFERRER_PATH_MAX = 120


def route_template(request: Request) -> str:
    """The matched route's path with `{x}` / `{x:conv}` as `:x`; "(not found)" when no route matched."""
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    if not isinstance(path, str) or not path:
        return NOT_FOUND
    return _PARAM.sub(lambda m: ":" + m.group(1), path)


def is_bot(request: Request) -> bool:
    """Crawlers, link previews and headless/scripted clients (they are never counted as visitors)."""
    from joblens.web.notes import is_crawler

    return is_crawler(request) or bool(_HEADLESS.search(request.headers.get("user-agent", "")))


def _skipped_path(path: str) -> bool:
    return path in SKIP_PATHS or path.startswith(SKIP_PREFIXES)


def _wanted(request: Request, status: int, content_type: str) -> bool:
    return (
        request.method == "GET"
        and status in PAGE_STATUSES
        and content_type.lower().startswith("text/html")
        and "hx-request" not in request.headers
        and not _skipped_path(request.url.path)
        and not is_bot(request)
    )


def _host(netloc: str) -> str:
    return netloc.rsplit("@", 1)[-1].split(":", 1)[0].lower()


def _same_site(host: str, own: str) -> bool:
    bare = lambda h: h.removeprefix("www.")  # noqa: E731
    return bare(host) == bare(own)


def _referrer(request: Request, own: str) -> dict[str, str]:
    """`$referrer` (scheme, host and path; never the query or fragment) and `$referring_domain`, for another site
    only. A path that looks like content (an email, a fit report, a long token) is cut to the origin."""
    raw = request.headers.get("referer", "")
    if not raw:
        return {}
    try:
        parts = urlsplit(raw)
    except ValueError:
        return {}
    host = _host(parts.netloc)
    if parts.scheme not in ("http", "https") or not host or _same_site(host, own):
        return {}
    origin = f"{parts.scheme}://{host}"
    path = parts.path.rstrip("/")
    if "@" in path or "%40" in path.lower() or "/fit/" in path or len(path) > REFERRER_PATH_MAX:
        path = ""
    return {"$referrer": origin + path, "$referring_domain": host}


def pageview_props(request: Request, status: int) -> dict:
    settings = request.app.state.settings
    base = settings.public_base_url.rstrip("/")
    own = _host(urlsplit(base).netloc)
    template = route_template(request)
    props: dict = {
        "$current_url": base + (template if template.startswith("/") else "/" + template),
        "$pathname": template,
        "$host": own,
        "status": status,
    }
    props.update(_referrer(request, own))
    for key in UTM_KEYS:
        value = request.query_params.get(key)
        if value:
            props[key] = value[:UTM_MAX]
    return props


def install_pageviews(app: FastAPI) -> None:
    """Send `$pageview` after each full-page HTML response. Never raises into the request; a no-op while analytics
    is off. The pageview carries `server_ms` (the handler's time) and `cold` (the first request this process served),
    so slow first hits (J8) show up per page. With `analytics_flush` on, queued events are sent after the response
    (DR-049)."""
    served = {"n": 0}

    @app.middleware("http")
    async def pageviews(request: Request, call_next):
        t0 = time.perf_counter()
        cold = served["n"] == 0
        served["n"] += 1
        response = await call_next(request)
        if analytics.enabled():
            try:
                if _wanted(request, response.status_code, response.headers.get("content-type", "")):
                    props = pageview_props(request, response.status_code)
                    props["server_ms"] = int((time.perf_counter() - t0) * 1000)
                    props["cold"] = cold
                    analytics.track("$pageview", request=request, props=props)
            except Exception:  # noqa: BLE001 - analytics must never break a page
                log.debug("pageview_failed", exc_info=True)
            if getattr(request.app.state.settings, "analytics_flush", False):
                _flush_after(response)
        return response


def _flush_after(response) -> None:
    """Run `analytics.flush` once the response has been sent, after any background work the handler queued."""
    try:
        before = response.background

        async def run() -> None:
            if before is not None:
                await before()
            from starlette.concurrency import run_in_threadpool

            await run_in_threadpool(analytics.flush)

        response.background = BackgroundTask(run)
    except Exception:  # noqa: BLE001
        log.debug("flush_attach_failed", exc_info=True)
