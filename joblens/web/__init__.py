"""P5 web app: server-rendered pages (Jinja + HTMX, DR-007). `mount(app)` adds the pages, /static and HTML error
pages (API paths keep their JSON errors)."""

from __future__ import annotations

from typing import Any

from starlette.staticfiles import StaticFiles


class CachedStatic(StaticFiles):
    """Static files are versioned (?v=mtime) in the templates, so they may be cached; the app's middleware only
    adds no-store when Cache-Control is absent."""

    async def get_response(self, path: str, scope: Any):  # type: ignore[override]
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=86400"
        return response


def mount(app: Any) -> None:
    from joblens.userjobs.api import router as userjobs_router  # P6: GET /api/my-jobs
    from joblens.web.router import STATIC_DIR, install_error_pages, router

    app.include_router(userjobs_router)
    app.include_router(router)
    app.mount("/static", CachedStatic(directory=str(STATIC_DIR)), name="static")
    install_error_pages(app)
