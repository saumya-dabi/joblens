"""P5 web app: server-rendered pages (Jinja + HTMX, DR-007). `mount(app)` adds the pages, /static and HTML error
pages (API paths keep their JSON errors)."""

from __future__ import annotations

from typing import Any

from starlette.staticfiles import StaticFiles

STATIC_DEFAULT = "public, max-age=86400"
STATIC_IMMUTABLE = "public, max-age=31536000, immutable"


def static_cache_control(path: str, query_string: bytes) -> str:
    """Cache policy for a /static file (dynamic pages stay no-store via the app middleware).

    - `?v=<mtime>` URLs come from the templates' `static()` helper and change whenever the file does: cache a year.
    - fonts/ are content-stable: a font changes by getting a new file name (app.css and base.html's preloads
      reference them unversioned so the preload and the @font-face URL match): cache a year.
    - anything else (og.png, unversioned links from outside): one day.
    """
    if path.replace("\\", "/").startswith("fonts/") or any(
        part.startswith(b"v=") for part in query_string.split(b"&")
    ):
        return STATIC_IMMUTABLE
    return STATIC_DEFAULT


class CachedStatic(StaticFiles):
    """Static files may be cached (see `static_cache_control`); the app's middleware only adds no-store when
    Cache-Control is absent."""

    async def get_response(self, path: str, scope: Any):  # type: ignore[override]
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = static_cache_control(path, scope.get("query_string", b""))
        return response


def mount(app: Any) -> None:
    from joblens.userjobs.api import router as userjobs_router  # P6: GET /api/my-jobs
    from joblens.web.fit import router as fit_router  # JD Fit reports: /check, /jobs/{id}/fit, /fit/{id}
    from joblens.web.router import STATIC_DIR, install_error_pages, router
    from joblens.web.sample import router as sample_router  # public sample feed /jobs/sample (S6 option B)

    app.include_router(userjobs_router)
    app.include_router(sample_router)  # before `router`: /jobs/sample must win over /jobs/{job_id}
    app.include_router(router)
    app.include_router(fit_router)
    app.mount("/static", CachedStatic(directory=str(STATIC_DIR)), name="static")
    install_error_pages(app)
