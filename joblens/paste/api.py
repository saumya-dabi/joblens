"""P6 paste API: fetch, parse, store and (optionally) score any job URL.

POST /api/paste   (jl_sid session required; guests allowed)
    JSON {"url": "https://...", "profile_id": optional int}
    200 {"job_id", "created", "public", "title", "company", "location", "url", "method", "match"}
        method: index (already in the public index: linked, nothing fetched) | greenhouse | lever | ashby |
                workable | smartrecruiters | recruitee | workday | jsonld | opengraph
        match: null, or {"score", "components", "evidence"} (Stage 2, joblens.match.score) when profile_id is given
        and belongs to this session
    401 {"error": "no_session"}
    422 {"error": "unsupported_url" | "blocked_host" | "fetch_failed" | "no_job_found", "detail": str}

The fetch rules (SSRF guard, redirects, caps, spacing) are in joblens.paste.fetch; routes and parsing in
joblens.paste.extract. The job is stored with userjobs.add_user_job(via="paste", platform=<ATS or "web">), which
links to the open public row when the canonical URL is already indexed. The whole request stays under ~22 s.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import time
from typing import Annotated, Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from joblens import analytics
from joblens.alerts.parse import job_ref, platform_for_host, unwrap_url
from joblens.catalog.local import public_id_for_url
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import canonical_url
from joblens.paste.extract import Route, classify, fetch_ats, from_page
from joblens.paste.fetch import PasteError, SafeFetcher, check_url
from joblens.userjobs.store import add_user_job, owner_from_request
from joblens.web.view import location_label

log = logging.getLogger("joblens.paste")

router = APIRouter(prefix="/api", tags=["paste"])

BUDGET_S = 22.0
_FETCHER: SafeFetcher | None = None


def get_fetcher() -> SafeFetcher:
    """Process-wide fetcher (tests override this dependency with a MockTransport-backed one)."""
    global _FETCHER
    if _FETCHER is None:
        _FETCHER = SafeFetcher()
    return _FETCHER


class PasteBody(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    profile_id: int | None = Field(default=None, ge=1)


def _err(status: int, error: str, detail: str) -> JSONResponse:
    return JSONResponse({"error": error, "detail": detail}, status_code=status)


def _url_variants(url: str) -> list[str]:
    """Canonical forms a pasted URL may be indexed under: as given, the platform's clean job URL (LinkedIn slugs,
    tracking params), and without a trailing /apply or /application (Lever, Ashby, Workable apply pages)."""
    out = [url]
    ref = job_ref(unwrap_url(url))
    if ref is not None:
        out.append(ref[2])
    p = urlsplit(url)
    stripped = re.sub(r"/(apply|application)/?$", "", p.path)
    if stripped != p.path:
        out.append(urlunsplit((p.scheme, p.netloc, stripped, p.query, "")))
    seen: list[str] = []
    for u in out:
        c = canonical_url(u)
        if c and c not in seen:
            seen.append(c)
    return seen


def index_lookup(conn: sqlite3.Connection, url: str) -> RawJob | None:
    """The open public job already indexed under this URL, as a RawJob that add_user_job links to (no fetch)."""
    variants = _url_variants(url)
    if not variants:
        return None
    for v in variants:  # catalog mode: copy the public twin in first, then the query below finds it (DR-033)
        if public_id_for_url(conn, v) is not None:
            break
    marks = ",".join("?" * len(variants))
    row = conn.execute(
        "SELECT title, company_name, location_raw, canonical_url, apply_url FROM jobs WHERE canonical_url IN"
        f" ({marks}) AND owner_user_id IS NULL AND closed_at IS NULL ORDER BY id LIMIT 1",
        variants,
    ).fetchone()
    if row is None:
        return None
    return RawJob(
        source_id="paste",
        external_id=row[3],
        title=row[0],
        company_name=row[1],
        location_raw=row[2],
        apply_url=row[4] or row[3],
        source_url=row[3],
    )


def resolve_job(
    url: str, fetcher: SafeFetcher, deadline: float, conn: sqlite3.Connection | None = None
) -> tuple[Any, str, Route]:
    """(RawJob, method, route) for a URL or PasteError. A job already in the public index needs no fetch at all
    (method "index"; this also covers LinkedIn jobs the guest connector indexed)."""
    check_url(url)
    if conn is not None:
        hit = index_lookup(conn, url)
        if hit is not None:
            return hit, "index", Route("index")
    route = classify(url)
    if route.kind != "page":
        raw = fetch_ats(route, fetcher, deadline)
        if raw is not None:
            return raw, route.kind, route
    r = fetcher.get(url, deadline=deadline)
    if r.status in (404, 410):
        raise PasteError("no_job_found", f"The page answered HTTP {r.status}; the job may be closed.")
    if r.status in (401, 403, 429, 999) or r.status >= 500:
        raise PasteError("fetch_failed", f"The site answered HTTP {r.status} to our server.")
    if r.status != 200:
        raise PasteError("fetch_failed", f"The site answered HTTP {r.status}.")
    if r.content_type and "html" not in r.content_type and "xml" not in r.content_type:
        raise PasteError("no_job_found", "The link is not a web page.")
    raw, method = from_page(r.url, r.text(), url)
    if raw is None:
        raise PasteError("no_job_found", "No job posting found on that page.")
    return raw, method, route


def classify_kind(url: str) -> str:
    try:
        kind = classify(url).kind
    except PasteError:
        return "web"
    return "web" if kind == "page" else kind


def _match(request: Request, owner, profile_id: int, job_id: int) -> dict[str, Any] | None:
    from joblens.match.retrieve import fetch_jobs
    from joblens.match.score import build_context, score_job, target_titles
    from joblens.profile.models import Preferences, Profile
    from joblens.profile.store import get_profile_row

    db = request.app.state.db
    if not owner.session_id:
        return None
    row = get_profile_row(db, profile_id, owner.session_id)
    if row is None:
        return None
    job = fetch_jobs(db, [job_id]).get(job_id)
    if job is None:
        return None
    profile = Profile.model_validate(json.loads(row["profile_json"]))
    prefs = Preferences.model_validate(json.loads(row["preferences_json"] or "{}"))
    ctx = build_context(profile, prefs)
    title_sim, target_sims = None, None
    titles = target_titles(profile, prefs)
    if titles:
        try:  # the feed's dense title similarity, when the embedder is available
            from joblens.match.embed import get_query_embedder, norm_title

            vecs = get_query_embedder().embed(
                [norm_title(job.get("title"))] + [norm_title(t) for t in titles]
            )
            sims = [float(x) for x in (vecs[1:] @ vecs[0])]
            if sims and not any(math.isnan(s) for s in sims):
                title_sim, target_sims = max(sims), sims
        except Exception:  # token overlap alone still scores the title
            log.info("paste match: no title embedding", exc_info=True)
    score, components, evidence = score_job(job, ctx, title_sim=title_sim, target_sims=target_sims)
    return {"score": score, "components": components, "evidence": evidence}


@router.post("/paste")
async def paste(request: Request, fetcher: Annotated[SafeFetcher, Depends(get_fetcher)]) -> JSONResponse:
    owner = owner_from_request(request)
    if owner is None:
        return _err(401, "no_session", "No active session. Upload a resume or sign in first.")
    try:
        body = PasteBody.model_validate(json.loads(await request.body() or b"{}"))
    except (ValueError, ValidationError):
        return _err(400, "bad_request", 'Send JSON {"url": "https://...", "profile_id": optional}.')
    from starlette.concurrency import run_in_threadpool

    return await run_in_threadpool(_paste_sync, request, owner, body, fetcher)


def _paste_sync(request: Request, owner, body: PasteBody, fetcher: SafeFetcher) -> JSONResponse:
    t0 = time.monotonic()
    url = body.url.strip()
    try:
        raw, method, _route = resolve_job(url, fetcher, deadline=t0 + BUDGET_S, conn=request.app.state.db)
    except PasteError as exc:
        log.info("paste refused", extra={"code": exc.code})
        analytics.track("link_pasted", request=request, props={"outcome": exc.code})
        return _err(422, exc.code, exc.detail)
    if not (raw.title or "").strip() or not (raw.company_name or "").strip():
        analytics.track("link_pasted", request=request, props={"outcome": "no_job_found"})
        return _err(422, "no_job_found", "The page has no job title or company.")
    platform = method if method not in ("jsonld", "opengraph", "index") else "web"
    if method == "index":
        platform = platform_for_host(urlsplit(url).hostname) or classify_kind(url)
    title, company, location = raw.title, raw.company_name, raw.location_raw
    res = add_user_job(
        request.app.state.db, owner, raw, via="paste", platform=platform, external_ref=url[:500]
    )
    row = request.app.state.db.execute(
        "SELECT title, company_name, location_raw, COALESCE(apply_url, canonical_url) FROM jobs WHERE id = ?",
        (res.job_id,),
    ).fetchone()
    if row is not None:
        title, company, location = row[0], row[1], row[2] or location
    match = None
    if body.profile_id is not None:
        try:
            match = _match(request, owner, body.profile_id, res.job_id)
        except Exception:
            log.exception("paste match failed")
    outcome = "linked" if res.public else "added" if res.created else "existing"
    analytics.track("link_pasted", request=request, props={"outcome": outcome, "public": bool(res.public)})
    return JSONResponse(
        {
            "job_id": res.job_id,
            "created": res.created,
            "public": res.public,
            "title": title,
            "company": company,
            "location": location_label(location),
            "url": row[3] if row is not None else raw.apply_url,
            "method": method,
            "match": match,
            "ms": round((time.monotonic() - t0) * 1000),
        }
    )
