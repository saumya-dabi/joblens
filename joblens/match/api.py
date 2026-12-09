"""Feed API (P4, P5, P6): the ranked jobs for a profile the caller's session owns, plus the Stage 3 rerank (DR-013).

GET  /api/feed/{profile_id}          Stage 1+2 ranked items. Each item carries the card fields (title, company_name,
                                     location, url, posted_at, fresh_at, workplace, seniority, employment_type,
                                     salary {min, max, currency, period} | null, sources [{id, url}]), the score with
                                     its components and evidence, `yours` ({via, platform, added_at} for a job the
                                     user brought in through Gmail alerts, the extension or a pasted link, else
                                     null) and `fit`: the Stage 3 FitResult when the profile's latest rerank covered
                                     that job (else null). The body has `rerank` ({status, n_done, n_total, poll} or
                                     {status: "none", start}), `your_jobs` (up to YOUR_JOBS_MAX of the jobs the user
                                     brought in, newest first, NOT filtered: {job_id, title, company_name, location,
                                     workplace, url, score, yours}) and `your_jobs_total`. Brought-in jobs also stay in
                                     `items` at the place their score earns (the ranked list is never boosted).
POST /api/feed/{profile_id}/rerank   202: queues the background JD Fit rerank of the top N (JOBLENS_RERANK_TOP_N,
                                     default 10) of the feed WITH THE SAME FILTER PARAMETERS as GET; returns at once.
                                     If one is already queued or running for the profile, 202 with its status and
                                     started=false. 429 when the process has too many queued.
GET  /api/feed/{profile_id}/rerank   200: {status: none|queued|running|done|partial|fallback|error, n_done, n_total,
                                     top_n, started_at, finished_at, error, poll_after_ms, items: [{job_id, title,
                                     company_name, stage2_score, fit}]}; fit is null until that job is done.
FitResult: {score, band, capped, requirements: [{text, must, category, verdict, evidence_line_id, evidence_text,
reason}], must_gaps, models, source: llm|fallback, cached, note}. Fallbacks carry the Stage 2 score, no
requirements and a `note` saying why (web.view.fallback_reason words it). Only the background job calls the LLM.

Query parameters: limit (1-100, default 20), offset (0-1000), min_fit (0-100), max_age_days (1-45), remote (only
remote jobs), seniority (comma list overriding the saved preference), source (only jobs seen on that source id).

Filters never change retrieval (see match.feed: the capped retrieval channels made a narrower filter return more
jobs). One candidate pool per profile (retrieval + preference hard filters + Stage 2 + the user's brought-in jobs)
is cached for 2 minutes per (profile, updated_at, pool seniority, the user's brought-in job ids); the on-screen
filters and min_fit are applied to it with match.feed.filter_feed, so a narrower filter always yields a subset and
filter changes and paging don't re-run retrieval. Profile or preference edits drop the profile's entries
(invalidate_profile). Brought-in jobs skip retrieval and the preference filters but respect the on-screen ones;
private jobs are only ever loaded for their owner.

The owner check is the profile API's: the jl_sid cookie must map to a live session, and the profile must belong to
it (401 without a session, 404 for someone else's profile). Ranking runs in the threadpool on a per-thread
read-only connection; the vector index is a lazy per-process mmap singleton reloaded when its manifest changes.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections import OrderedDict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from joblens import analytics
from joblens import db as db_mod
from joblens.catalog.local import ensure_jobs
from joblens.llm import LLMClient
from joblens.match import rerank_jobs
from joblens.match.feed import RankedJob, filter_feed, pool_seniority, rank_feed
from joblens.match.retrieve import FeedOptions
from joblens.profile import api as profile_api
from joblens.profile import store
from joblens.profile.api import COOKIE, _db_opener, get_llm_client
from joblens.profile.models import SENIORITIES, Preferences, Profile
from joblens.userjobs.store import Owner, list_user_jobs
from joblens.web import demo as web_demo

router = APIRouter(prefix="/api", tags=["feed"])
log = logging.getLogger("joblens.match")

CACHE_TTL_S = 120.0
YOUR_JOBS_MAX = 10
_cache: OrderedDict[tuple, tuple[float, list[RankedJob], dict[str, Any]]] = OrderedDict()
_cache_lock = threading.Lock()
_local = threading.local()


def _read_conn(request: Request) -> sqlite3.Connection:
    settings = request.app.state.settings
    path = str(settings.db_path)
    if path == ":memory:" or db_mod.use_libsql(path):  # Turso: the shared client (no second file to open)
        return request.app.state.db
    conns = getattr(_local, "conns", None)
    if conns is None:
        conns = _local.conns = {}
    conn = conns.get(path)
    if conn is None:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        conns[path] = conn
    return conn


def _session_user(conn: sqlite3.Connection, sid: str) -> int | None:
    row = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (sid,)).fetchone()
    return row[0] if row else None


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _cache_get(key: tuple) -> tuple[list[RankedJob], dict[str, Any]] | None:
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
            return hit[1], hit[2]
    return None


def _cache_put(key: tuple, items: list[RankedJob], timing: dict[str, Any]) -> None:
    with _cache_lock:
        _cache[key] = (time.monotonic(), items, timing)
        while len(_cache) > 64:
            _cache.popitem(last=False)


def invalidate_profile(profile_id: int) -> int:
    """Drop every cached ranking of this profile (profile or preference edits). Returns the entries dropped."""
    with _cache_lock:
        keys = [k for k in _cache if k and k[0] == profile_id]
        for k in keys:
            _cache.pop(k, None)
    return len(keys)


def _key(row: Any, user_id: int | None, pool_sen: list[str] | None, links: list[dict[str, Any]]) -> tuple:
    return (row["id"], row["updated_at"], row["profile_json"], row["preferences_json"], user_id,
            tuple(pool_sen or ()), tuple((ln["job_id"], ln["via"], ln["platform"]) for ln in links))  # fmt: skip


def _owned_row(request: Request, profile_id: int) -> tuple[str, Any]:
    db = request.app.state.db
    sid = store.session_for_token(db, request.cookies.get(COOKIE))
    if sid is None:
        raise HTTPException(401, "No active session. Upload a resume first.")
    row = store.get_profile_row(db, profile_id, sid)
    if row is None:
        raise HTTPException(404, "Profile not found.")
    return sid, row


def _parse_seniority(seniority: str | None) -> list[str] | None:
    if not seniority:
        return None
    sen = [s.strip().lower() for s in seniority.split(",") if s.strip()]
    bad = [s for s in sen if s not in SENIORITIES]
    if bad:
        raise HTTPException(422, f"unknown seniority {bad[0][:20]!r}; use {', '.join(SENIORITIES)}")
    return sen or None


def ranked_pool(
    conn: sqlite3.Connection,
    row: Any,
    profile: Profile,
    prefs: Preferences,
    *,
    session_id: str,
    user_id: int | None,
    seniority: list[str] | None,
) -> tuple[list[RankedJob], dict[str, Any], bool]:
    """(the profile's scored candidate pool incl. brought-in jobs, timing, from cache?) through the 2-minute
    cache. `seniority` is the on-screen level selection (it only changes the pool when it widens the preference).
    """
    pool_sen = pool_seniority(prefs, seniority)
    links = list_user_jobs(conn, Owner(session_id=session_id, user_id=user_id))
    key = _key(row, user_id, pool_sen, links)
    hit = _cache_get(key)
    if hit is not None:
        return hit[0], hit[1], True
    timing: dict[str, Any] = {}
    items = rank_feed(
        conn, profile, prefs, links=links, session_id=session_id, user_id=user_id,
        options=FeedOptions(seniority=pool_sen), timing=timing,
    )  # fmt: skip
    _cache_put(key, items, timing)
    # one line per uncached ranking: which stage a slow first feed spent its time in (stage timings only)
    log.info(
        "feed ranked", extra={"timing": {k: v for k, v in timing.items() if isinstance(v, (int, float))}}
    )
    return items, timing, False


def new_matches_since(request: Request, profile_id: int, since: str) -> int:
    """How many jobs in the profile's feed (no on-screen filters) are newer than `since` (a ts() string): the
    welcome-back line's "{N} new matches since {last visit}" (Plan D D13). Uses the ranking cache the feed just
    filled, so it costs no second ranking."""
    from joblens.match.score import parse_ts

    db = request.app.state.db
    sid, row = _owned_row(request, profile_id)
    cut = parse_ts(since)
    if cut is None:
        return 0
    profile = Profile.model_validate(json.loads(row["profile_json"]))
    prefs = Preferences.model_validate(json.loads(row["preferences_json"] or "{}"))
    items, _, _ = ranked_pool(
        _read_conn(request),
        row,
        profile,
        prefs,
        session_id=sid,
        user_id=_session_user(db, sid),
        seniority=None,
    )
    kept = filter_feed(items, prefs, FeedOptions())
    return sum(1 for r in kept if (t := parse_ts(r.fresh_at or r.posted_at)) is not None and t > cut)


def _rerank_fn(profile_id: int, row: Any, sid: str, opts: FeedOptions, min_fit: float):
    """The background job's Stage 1+2: the feed as filtered on screen (through the ranking cache)."""

    def rank_fn(
        conn: sqlite3.Connection, profile: Profile, prefs: Preferences, uid: int | None
    ) -> list[RankedJob]:
        items, _, _ = ranked_pool(
            conn, row, profile, prefs, session_id=sid, user_id=uid, seniority=opts.seniority
        )
        return filter_feed(items, prefs, opts, min_score=min_fit)

    return rank_fn


def your_jobs(
    conn: sqlite3.Connection, items: list[RankedJob], *, session_id: str, user_id: int | None, limit: int
) -> tuple[list[dict[str, Any]], int]:
    """(the first `limit` brought-in jobs of the unfiltered pool in "Your jobs" order: newest link first, total).
    The scores are the pool's (the same Stage 2 score the ranked list shows); closed jobs and jobs the owner can't
    see are not in the pool, so they are not listed."""
    mine = {r.job_id: r for r in items if r.yours}
    if not mine:
        return [], 0
    order = [int(ln["job_id"]) for ln in list_user_jobs(conn, Owner(session_id=session_id, user_id=user_id))]
    seen: set[int] = set()
    ranked: list[RankedJob] = []
    for jid in order + sorted(mine, reverse=True):  # links first; anything not found there (a race) last
        if jid in mine and jid not in seen:
            seen.add(jid)
            ranked.append(mine[jid])
    out = [
        {
            "job_id": r.job_id,
            "title": r.title,
            "company_name": r.company_name,
            "location": r.location,
            "workplace": r.workplace,
            "url": r.url,
            "score": r.score,
            "yours": r.yours,
        }
        for r in ranked[: max(0, limit)]
    ]
    return out, len(ranked)


def _resume_text(db: sqlite3.Connection, profile_id: int) -> str | None:
    r = db.execute("SELECT resume_text, use_llm FROM profiles WHERE id = ?", (profile_id,)).fetchone()
    return r[0] if r and r[1] else None


WARM_WAIT_S = 25.0


@router.get("/warm")
def warm_instance() -> dict[str, Any]:
    """Load this process's first-feed costs now (catalog/warm.py). The upload page calls it on load, so the
    function is ready by the time a resume is read. Idempotent and cheap once warm; says nothing about anyone."""
    from joblens.catalog import warm

    t0 = time.perf_counter()
    ok = warm.wait(WARM_WAIT_S)
    return {"warm": ok, "ms": round((time.perf_counter() - t0) * 1000, 1), "stages": dict(warm.STAGES)}


@router.get("/feed/{profile_id}")
def get_feed(
    profile_id: int,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
    min_fit: Annotated[float, Query(ge=0, le=100)] = 0,
    max_age_days: Annotated[int | None, Query(ge=1, le=45)] = None,
    remote: bool = False,
    seniority: str | None = None,
    source: Annotated[str | None, Query(max_length=40, pattern=r"^[a-z0-9_]+$")] = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    db = request.app.state.db
    sid, row = _owned_row(request, profile_id)
    sen = _parse_seniority(seniority)
    profile = Profile.model_validate(json.loads(row["profile_json"]))
    prefs = Preferences.model_validate(json.loads(row["preferences_json"] or "{}"))
    user_id = _session_user(db, sid)
    opts = FeedOptions(max_age_days=max_age_days, remote_only=remote, seniority=sen, source=source)
    rconn = _read_conn(request)
    items, timing, cached = ranked_pool(
        rconn, row, profile, prefs, session_id=sid, user_id=user_id, seniority=sen
    )
    kept = filter_feed(items, prefs, opts, min_score=min_fit)
    mine, mine_total = your_jobs(rconn, items, session_id=sid, user_id=user_id, limit=YOUR_JOBS_MAX)
    page = kept[offset : offset + limit]
    st, fits, _, _ = rerank_jobs.fits_for(
        db, profile_id, _resume_text(db, profile_id), llm_enabled=bool(request.app.state.settings.llm_enabled)
    )
    out_items = []
    for r in page:
        d = r.to_dict()
        d["fit"] = fits.get(r.job_id)
        out_items.append(d)
    return {
        "profile_id": profile_id,
        "total": len(kept),
        "offset": offset,
        "limit": limit,
        "items": out_items,
        "rerank": _rerank_brief(profile_id, st),
        "your_jobs": mine,
        "your_jobs_total": mine_total,
        "cached": cached,
        "timing_ms": {**timing, "request_ms": round((time.perf_counter() - t0) * 1000, 1)},
    }


def _rerank_brief(profile_id: int, st: dict[str, Any] | None) -> dict[str, Any]:
    url = f"/api/feed/{profile_id}/rerank"
    if st is None:
        return {"status": "none", "start": url}
    return {"status": st["status"], "n_done": st["n_done"], "n_total": st["n_total"], "poll": url}


def _ai_step_runs(db: sqlite3.Connection, profile_id: int, llm: LLMClient) -> bool:
    """False when the background job will fall back without asking the AI: the kill switch is on, or the profile
    opted out of the AI step (or has no resume text), exactly the cases rerank_jobs._run turns into fallbacks."""
    if not getattr(llm, "enabled", False):
        return False
    inp = store.get_rerank_inputs(db, profile_id)
    return bool(inp and inp["use_llm"] and inp["resume_text"])


@router.post("/feed/{profile_id}/rerank", status_code=202)
def start_rerank(
    profile_id: int,
    request: Request,
    llm: Annotated[LLMClient, Depends(get_llm_client)],
    min_fit: Annotated[float, Query(ge=0, le=100)] = 0,
    max_age_days: Annotated[int | None, Query(ge=1, le=45)] = None,
    remote: bool = False,
    seniority: str | None = None,
    source: Annotated[str | None, Query(max_length=40, pattern=r"^[a-z0-9_]+$")] = None,
) -> JSONResponse:
    sid, row = _owned_row(request, profile_id)
    opts = FeedOptions(
        max_age_days=max_age_days, remote_only=remote, seniority=_parse_seniority(seniority), source=source
    )
    from joblens.main import client_ip
    from joblens.trial import check_global_budget, check_guest_trial, record_guest_trial

    user_id = _session_user(request.app.state.db, sid)
    is_signed_in = user_id is not None
    ip = client_ip(request)

    db = request.app.state.db
    fallback_reason = None
    charge_trial = False
    trial_kind = "deep_check"
    # RA-14 (DR-016): budget and cooldown first (as web.fit._ai_gate does), so a guest is never charged a trial
    # for a check whose AI step can't run; the bar then truthfully says "this check wasn't counted".
    if not check_global_budget(db, getattr(request.app.state.settings, "llm_daily_calls", 600)):
        fallback_reason = "daily budget reached"
    elif llm.all_cooling():
        fallback_reason = "all models in cooldown"
    elif not is_signed_in:
        # DR-044: the feed's automatic first check spends the free first-check allowance when one is left
        if (
            getattr(request.state, "deep_check_trigger", "button") == "auto"
            and check_guest_trial(db, "first_check", sid, ip)[0]
        ):
            trial_kind = "first_check"
        allowed, _ = check_guest_trial(db, trial_kind, sid, ip)
        if not allowed:
            fallback_reason = "guest limit reached"
        else:
            charge_trial = _ai_step_runs(db, profile_id, llm)

    def ai_prop() -> str:
        if fallback_reason:
            return profile_api.ai_step(fallback_reason)
        if _ai_step_runs(db, profile_id, llm):
            return "on"
        return "llm_disabled" if not llm.enabled else "off_by_user"

    # analytics only (I5): no reads while analytics is off, and a failing read never breaks the request
    ai = analytics.lazy(ai_prop)
    request.state.analytics_is_demo = analytics.lazy(
        lambda: web_demo.is_demo_profile(db, profile_id), default=False
    )

    def requested(outcome: str, top_n: int | None) -> None:
        analytics.track(
            "deep_check_requested",
            request=request,
            props={
                "outcome": outcome,
                "ai": ai,
                "top_n": top_n or rerank_jobs.top_n_setting(),
                # activation R2: the feed's first view starts the check itself (web.router sets the flag)
                "trigger": getattr(request.state, "deep_check_trigger", "button"),
            },
        )

    # steps mode (DR-034) keeps the filters with the row: the tick that ranks rebuilds this ranking from them
    params = {
        "max_age_days": max_age_days,
        "remote": bool(remote),
        "seniority": seniority,
        "source": source,
        "min_fit": min_fit,
    }
    try:
        if fallback_reason:
            started, st = rerank_jobs.start(
                _db_opener(request),
                profile_id,
                rank_fn=_rerank_fn(profile_id, row, sid, opts, min_fit),
                client=llm,
                fallback_reason=fallback_reason,
                params=params,
            )
        else:
            started, st = rerank_jobs.start(
                _db_opener(request),
                profile_id,
                rank_fn=_rerank_fn(profile_id, row, sid, opts, min_fit),
                client=llm,
                params=params,
            )
    except rerank_jobs.Busy:
        requested("busy", None)
        return JSONResponse(
            {"detail": "Too many reranks are running. Try again shortly."},
            status_code=429,
            headers={"Retry-After": "10"},
        )
    except LookupError as exc:
        requested("profile_gone", None)
        raise HTTPException(404, "Profile not found.") from exc
    if started and charge_trial:
        # Only a check that actually started costs a guest trial: a refusal (already running, 429) is free.
        record_guest_trial(db, trial_kind, sid, ip)
    requested("started" if started else "already_running", st.get("top_n"))
    if started and fallback_reason in profile_api.LIMIT_FOR:
        analytics.track(
            "limit_reached",
            request=request,
            props={"limit": profile_api.LIMIT_FOR[fallback_reason], "where": "deep_check"},
        )
    body = {
        "profile_id": profile_id,
        "started": started,
        "status": st.get("status", "queued"),
        "top_n": st.get("top_n"),
        "poll": f"/api/feed/{profile_id}/rerank",
        "poll_after_ms": 2000,
    }
    return JSONResponse(body, status_code=202)


@router.post("/feed/{profile_id}/rerank/tick")
def tick_rerank(
    profile_id: int, request: Request, llm: Annotated[LLMClient, Depends(get_llm_client)]
) -> Response:
    """Steps mode (DR-034): the feed posts this while its fit check is queued or running, and each tick that gets
    the check's lease runs one bounded step. 200 = still running, tick again; 286 = nothing (more) to do."""
    from joblens import jobsteps

    sid, row = _owned_row(request, profile_id)
    if not jobsteps.steps_mode():
        return Response(status_code=286)
    p = rerank_jobs.step_params(request.app.state.db, profile_id)
    if p is None:
        return Response(status_code=286)
    if row["llm_status"] == "pending":
        # the first check starts right after the upload: run the AI resume read first, so the check ranks the
        # merged profile (the thread job waits for it instead). This tick's step is the read; the next one ranks.
        profile_api.advance_llm_merge(_db_opener(request), profile_id, llm, profile_api._as_of())
        rerank_jobs.mark_waited(request.app.state.db, profile_id)
        return Response(status_code=200)
    try:
        opts = FeedOptions(
            max_age_days=p.get("max_age_days"),
            remote_only=bool(p.get("remote")),
            seniority=_parse_seniority(p.get("seniority")),
            source=p.get("source"),
        )
        min_fit = float(p.get("min_fit") or 0)
    except (HTTPException, TypeError, ValueError):
        opts, min_fit = FeedOptions(), 0.0
    active = rerank_jobs.advance(
        _db_opener(request),
        profile_id,
        rank_fn=_rerank_fn(profile_id, row, sid, opts, min_fit),
        client=llm,
    )
    return Response(status_code=200 if active else 286)


@router.get("/feed/{profile_id}/rerank")
def get_rerank(profile_id: int, request: Request) -> dict[str, Any]:
    t0 = time.perf_counter()
    _owned_row(request, profile_id)
    db = request.app.state.db
    st, fits, ids, stage2 = rerank_jobs.fits_for(
        db, profile_id, _resume_text(db, profile_id), llm_enabled=bool(request.app.state.settings.llm_enabled)
    )
    if st is None:
        return {
            "profile_id": profile_id,
            "status": "none",
            "items": [],
            "start": f"/api/feed/{profile_id}/rerank",
        }
    meta: dict[int, Any] = {}
    if ids:
        ensure_jobs(db, ids)  # catalog mode (DR-033)
        marks = ",".join("?" * len(ids))
        meta = {
            int(r[0]): r
            for r in db.execute(f"SELECT id, title, company_name FROM jobs WHERE id IN ({marks})", ids)
        }
    items = [
        {
            "job_id": jid,
            "title": meta[jid][1] if jid in meta else None,
            "company_name": meta[jid][2] if jid in meta else None,
            "stage2_score": stage2.get(str(jid)),
            "fit": fits.get(jid),
        }
        for jid in ids
    ]
    return {
        "profile_id": profile_id,
        **st,
        "poll_after_ms": rerank_jobs.poll_hint_ms(st["status"]),
        "items": items,
        "request_ms": round((time.perf_counter() - t0) * 1000, 1),
    }
