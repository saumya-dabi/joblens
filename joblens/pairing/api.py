"""P6 browser-extension pairing API.

Web (jl_sid cookie session; 401 without one):
  POST   /api/pairing               -> 201 {"code": "ABCD-2345", "expires_at"}   one-time, 10 minutes
  GET    /api/pairing               -> {"devices": [{"id", "label", "created_at", "last_used_at", "expires_at"}]}
  DELETE /api/pairing               -> {"revoked": n}   every device token (and pending code) of this owner
  DELETE /api/pairing/{id}          -> {"revoked": 1}   one device (404 if not this owner's)

Extension (CORS for chrome-extension:// origins, handled here; errors are JSON {"detail"}):
  POST   /api/ext/pair  {"code", "label"?} -> 201 {"token", "expires_at"}
         400 wrong/expired/used code; 429 after 5 failed codes per client IP in 10 minutes.
  DELETE /api/ext/pair  Authorization: Bearer <token> -> {"revoked": 1}   the extension's own "Unpair"
  POST   /api/ext/jobs  Authorization: Bearer <token>
         {"platform", "page_url", "jobs": [{"external_id", "title", "company", "location", "url", "posted_text",
         "description", "salary_text", "workplace"}]}  (1..100 jobs)
         -> {"seen", "added", "linked_public", "skipped"}
         401 bad/revoked/expired token; 429 when the owner's extension jobs in the last 24 h would pass 1000.

Each job goes through `joblens.userjobs.store.add_user_job(via="extension", platform, external_ref=external_id)`;
each batch is one sync_runs row. Tokens: secrets.token_urlsafe(32); only sha256 is stored (see store.py).
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, field_validator

from joblens import analytics
from joblens.ingest.models import RawJob
from joblens.pairing import store
from joblens.profile.store import now_utc
from joblens.userjobs.store import Owner, add_user_job, finish_sync_run, owner_from_request, start_sync_run

log = logging.getLogger("joblens.pairing")

PLATFORMS = ("linkedin", "naukri", "indeed", "wellfound", "instahyre")
Platform = Literal["linkedin", "naukri", "indeed", "wellfound", "instahyre"]
MAX_JOBS_PER_CALL = 100
MAX_JOBS_PER_DAY = 1000
FAIL_LIMIT = 5
FAIL_WINDOW_S = 600.0
_clock = time.monotonic  # tests patch this


def _client_ip(request: Request) -> str:
    from joblens.main import client_ip  # lazy: joblens.main imports this module while building the app

    return client_ip(request) or "unknown"


# --- CORS for the extension ---------------------------------------------------------------------------------


def _cors_headers(request: Request) -> dict[str, str]:
    origin = request.headers.get("origin") or ""
    if not origin.startswith("chrome-extension://") or len(origin) > 120:
        return {}
    return {
        "Access-Control-Allow-Origin": origin,
        "Access-Control-Allow-Methods": "POST, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
        "Access-Control-Max-Age": "600",
        "Vary": "Origin",
    }


class ExtRoute(APIRoute):
    """Adds the extension CORS headers to every response, errors included (HTTPException and 422)."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                response = await handler(request)
            except HTTPException as exc:
                response = JSONResponse(
                    {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
                )
            except RequestValidationError as exc:
                response = JSONResponse({"detail": jsonable_encoder(exc.errors())}, status_code=422)
            for k, v in _cors_headers(request).items():
                response.headers[k] = v
            return response

        return wrapped


router = APIRouter(prefix="/api", tags=["pairing"])
ext = APIRouter(prefix="/ext", tags=["extension"], route_class=ExtRoute)


# --- web: codes and devices ---------------------------------------------------------------------------------


def _owner_or_401(request: Request) -> Owner:
    owner = owner_from_request(request)
    if owner is None:
        raise HTTPException(401, "No active session. Upload a resume or sign in first.")
    return owner


@router.post("/pairing", status_code=201)
def post_pairing(request: Request) -> JSONResponse:
    owner = _owner_or_401(request)
    code, expires_at = store.issue_code(request.app.state.db, owner)
    return JSONResponse({"code": code, "expires_at": expires_at}, status_code=201)


@router.get("/pairing")
def get_pairing(request: Request) -> dict[str, Any]:
    owner = _owner_or_401(request)
    return {"devices": store.list_devices(request.app.state.db, owner)}


@router.delete("/pairing")
def delete_pairing(request: Request) -> dict[str, Any]:
    owner = _owner_or_401(request)
    return {"revoked": store.revoke(request.app.state.db, owner)}


@router.delete("/pairing/{device_id}")
def delete_device(device_id: int, request: Request) -> dict[str, Any]:
    owner = _owner_or_401(request)
    n = store.revoke(request.app.state.db, owner, device_id=device_id)
    if not n:
        raise HTTPException(404, "No such device.")
    return {"revoked": n}


# --- extension: pair ----------------------------------------------------------------------------------------


class PairBody(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    label: str | None = Field(default=None, max_length=200)


_fail_lock = threading.Lock()


def _failures(request: Request) -> dict[str, deque]:
    state = request.app.state
    if not hasattr(state, "pairing_failures"):
        state.pairing_failures = {}
    return state.pairing_failures


def _throttled(request: Request, ip: str) -> bool:
    now = _clock()
    with _fail_lock:
        fails = _failures(request)
        q = fails.get(ip)
        if q is None:
            return False
        while q and now - q[0] >= FAIL_WINDOW_S:
            q.popleft()
        if not q:
            fails.pop(ip, None)
            return False
        return len(q) >= FAIL_LIMIT


def _record_failure(request: Request, ip: str) -> None:
    with _fail_lock:
        fails = _failures(request)
        if len(fails) > 10_000:  # bound memory: drop the oldest entries
            for k in list(fails)[:1000]:
                fails.pop(k, None)
        fails.setdefault(ip, deque()).append(_clock())


@ext.options("/pair", include_in_schema=False)
@ext.options("/jobs", include_in_schema=False)
def ext_preflight() -> Response:
    return Response(status_code=204)


@ext.post("/pair", status_code=201)
def ext_pair(body: PairBody, request: Request) -> JSONResponse:
    ip = _client_ip(request)
    if _throttled(request, ip):
        raise HTTPException(429, "Too many wrong codes. Wait 10 minutes and get a new code.")
    result = store.redeem_code(request.app.state.db, body.code, body.label)
    if result is None:
        _record_failure(request, ip)
        raise HTTPException(
            400, "That code is wrong, expired or already used. Get a new one on the Connect page."
        )
    token, expires_at = result
    log.info("extension paired", extra={"expires_at": expires_at})
    if analytics.enabled():
        try:
            info = store.token_owner(request.app.state.db, token)
        except Exception:  # noqa: BLE001 - analytics never breaks pairing
            info = None
        analytics.track("extension_paired", request=request, distinct_id=_analytics_id(request, info))
    return JSONResponse({"token": token, "expires_at": expires_at}, status_code=201)


def _analytics_id(request: Request, info: store.TokenInfo | None) -> str | None:
    """The extension sends no cookie: its events belong to the pairing token's owner (`u_` or the guest's `g_`)."""
    if info is None:
        return None
    from joblens.analytics import identity

    try:
        conn = request.app.state.db
        if info.owner.user_id is not None:
            row = conn.execute("SELECT uid FROM users WHERE id = ?", (info.owner.user_id,)).fetchone()
            return identity.user_id(row[0]) if row and row[0] else None
        return identity.guest_id(info.owner.session_id) if info.owner.session_id else None
    except Exception:  # noqa: BLE001 - analytics never breaks the extension's calls
        log.debug("extension analytics id failed", exc_info=True)
        return None


@ext.delete("/pair")
def ext_unpair(request: Request) -> dict[str, Any]:
    conn = request.app.state.db
    info = store.token_owner(conn, _bearer(request))
    if info is None:
        raise HTTPException(401, "This extension isn't paired.", {"WWW-Authenticate": "Bearer"})
    return {"revoked": store.revoke(conn, info.owner, device_id=info.device_id)}


# --- extension: jobs ----------------------------------------------------------------------------------------


def _http_url(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    if not v.lower().startswith(("https://", "http://")):
        raise ValueError("must be an http(s) URL")
    return v


class ExtJob(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    external_id: str | None = Field(default=None, max_length=200)
    title: str = Field(min_length=1, max_length=300)
    company: str = Field(min_length=1, max_length=200)
    location: str | None = Field(default=None, max_length=300)
    url: str | None = Field(default=None, max_length=2048)
    posted_text: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=20_000)
    salary_text: str | None = Field(default=None, max_length=200)
    workplace: str | None = Field(default=None, max_length=60)

    @field_validator("url")
    @classmethod
    def _check_url(cls, v: str | None) -> str | None:
        return _http_url(v)


class ExtBatch(BaseModel):
    model_config = ConfigDict(extra="ignore")

    platform: Platform
    page_url: str | None = Field(default=None, max_length=2048)
    jobs: Annotated[list[ExtJob], Field(min_length=1, max_length=MAX_JOBS_PER_CALL)]

    @field_validator("page_url")
    @classmethod
    def _check_page(cls, v: str | None) -> str | None:
        return _http_url(v)


def _bearer(request: Request) -> str | None:
    auth = request.headers.get("authorization") or ""
    scheme, _, token = auth.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def _raw_job(j: ExtJob, platform: str) -> RawJob:
    url = store.clean_job_url(platform, j.url)
    raw = RawJob(
        source_id="user_extension",
        external_id=j.external_id or "",
        title=j.title,
        company_name=j.company,
        location_raw=j.location or None,
        description_html=j.description or None,
        apply_url=url,
        source_url=url,
        posted_at=store.posted_at_from_text(j.posted_text),
        workplace_raw=j.workplace or None,
        salary_raw=j.salary_text or None,
    )
    lakhs = store.inr_lakhs(j.salary_text)
    if lakhs:
        raw.salary_min, raw.salary_max = lakhs
        raw.salary_currency, raw.salary_period = "INR", "year"
    return raw


@ext.post("/jobs")
def ext_jobs(batch: ExtBatch, request: Request) -> dict[str, Any]:
    conn = request.app.state.db
    info = store.token_owner(conn, _bearer(request))
    if info is None:
        raise HTTPException(
            401,
            "This extension isn't paired (or was unpaired). Pair it again.",
            {"WWW-Authenticate": "Bearer"},
        )
    owner = info.owner
    used = store.extension_items_since(conn, owner, now_utc() - timedelta(hours=24))
    if used + len(batch.jobs) > MAX_JOBS_PER_DAY:
        left = max(0, MAX_JOBS_PER_DAY - used)
        raise HTTPException(
            429, f"Daily limit of {MAX_JOBS_PER_DAY} synced jobs reached ({left} left today)."
        )
    store.touch(conn, info.token_sha256)
    run_id = start_sync_run(conn, owner, "extension", batch.platform)
    seen = added = linked = skipped = 0
    error = None
    try:
        for j in batch.jobs:
            seen += 1
            try:
                r = add_user_job(
                    conn,
                    owner,
                    _raw_job(j, batch.platform),
                    "extension",
                    batch.platform,
                    j.external_id or None,
                )
            except ValueError:
                skipped += 1
                continue
            added += int(r.new_link)
            linked += int(r.public)
    except Exception as exc:  # recorded on the run, then surfaced as a 500
        error = type(exc).__name__
        raise
    finally:
        finish_sync_run(conn, run_id, seen, added, error)
    log.info(
        "extension batch", extra={"platform": batch.platform, "seen": seen, "added": added, "linked": linked}
    )
    analytics.track(
        "extension_jobs_received",
        request=request,
        distinct_id=analytics.lazy(lambda: _analytics_id(request, info)),
        props={"platform": batch.platform, "seen": seen, "added": added},
    )
    return {"seen": seen, "added": added, "linked_public": linked, "skipped": skipped}


router.include_router(ext)
