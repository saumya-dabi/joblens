"""Feed API (P4): the ranked jobs for a profile the caller's session owns, plus the Stage 3 rerank (DR-013).

GET  /api/feed/{profile_id}          Stage 1+2 ranked items. Each item has `fit`: the Stage 3 FitResult when the
                                     profile's latest rerank covered that job (else null), and the body has `rerank`
                                     ({status, n_done, n_total, poll} or {status: "none", start}).
POST /api/feed/{profile_id}/rerank   202: queues the background JD Fit rerank of the top N (JOBLENS_RERANK_TOP_N,
                                     default 10) with the default filters; returns at once. If one is already queued
                                     or running for the profile, 202 with its status and started=false. 429 when the
                                     process has too many queued.
GET  /api/feed/{profile_id}/rerank   200: {status: none|queued|running|done|partial|fallback|error, n_done, n_total,
                                     top_n, started_at, finished_at, error, poll_after_ms, items: [{job_id, title,
                                     company_name, stage2_score, fit}]}; fit is null until that job is done.
FitResult: {score, band, capped, requirements: [{text, must, category, verdict, evidence_line_id, evidence_text,
reason}], must_gaps, models, source: llm|fallback, cached, note}. Fallbacks carry the Stage 2 score and no
requirements. Only the background job calls the LLM (jdfit's 90 s budget); every request here returns quickly.

Query parameters: limit (1-100, default 20), offset (0-1000), min_fit (0-100), max_age_days (1-45), remote (only
remote jobs), seniority (comma list overriding the saved preference), source (only jobs seen on that source id).

The owner check is the profile API's: the jl_sid cookie must map to a live session, and the profile must belong to
it (401 without a session, 404 for someone else's profile). The full scored list is cached for 2 minutes per
(profile, updated_at, filters), so paging doesn't re-run retrieval. Ranking runs in the threadpool on a per-thread
read-only connection; the vector index is a lazy per-process mmap singleton reloaded when its manifest changes.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections import OrderedDict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from joblens.llm import LLMClient
from joblens.match import rerank_jobs
from joblens.match.feed import RankedJob, rank_all
from joblens.match.retrieve import FeedOptions
from joblens.profile import store
from joblens.profile.api import COOKIE, _db_opener, get_llm_client
from joblens.profile.models import SENIORITIES, Preferences, Profile

router = APIRouter(prefix="/api", tags=["feed"])

CACHE_TTL_S = 120.0
_cache: OrderedDict[tuple, tuple[float, list[RankedJob], dict[str, Any]]] = OrderedDict()
_cache_lock = threading.Lock()
_local = threading.local()


def _read_conn(request: Request) -> sqlite3.Connection:
    settings = request.app.state.settings
    path = str(settings.db_path)
    if path == ":memory:":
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


def _key(
    row: Any, user_id: int | None, max_age_days: int | None, remote: bool, sen: Any, source: Any
) -> tuple:
    return (row["id"], row["updated_at"], row["profile_json"], row["preferences_json"], user_id,
            max_age_days, remote, tuple(sen or ()), source)  # fmt: skip


def _owned_row(request: Request, profile_id: int) -> tuple[str, Any]:
    db = request.app.state.db
    sid = store.session_for_token(db, request.cookies.get(COOKIE))
    if sid is None:
        raise HTTPException(401, "No active session. Upload a resume first.")
    row = store.get_profile_row(db, profile_id, sid)
    if row is None:
        raise HTTPException(404, "Profile not found.")
    return sid, row


def _rerank_fn(profile_id: int, row: Any, user_id: int | None):
    """Stage 1+2 with the default filters for the background job, through the 2-minute ranking cache."""
    key = _key(row, user_id, None, False, None, None)

    def rank_fn(
        conn: sqlite3.Connection, profile: Profile, prefs: Preferences, uid: int | None
    ) -> list[RankedJob]:
        hit = _cache_get(key)
        if hit is not None:
            return hit[0]
        timing: dict[str, Any] = {}
        items = rank_all(conn, profile, prefs, user_id=uid, options=FeedOptions(), timing=timing)
        _cache_put(key, items, timing)
        return items

    return rank_fn


def _resume_text(db: sqlite3.Connection, profile_id: int) -> str | None:
    r = db.execute("SELECT resume_text, use_llm FROM profiles WHERE id = ?", (profile_id,)).fetchone()
    return r[0] if r and r[1] else None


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
    sen = None
    if seniority:
        sen = [s.strip().lower() for s in seniority.split(",") if s.strip()]
        bad = [s for s in sen if s not in SENIORITIES]
        if bad:
            raise HTTPException(422, f"unknown seniority {bad[0][:20]!r}; use {', '.join(SENIORITIES)}")
    profile = Profile.model_validate(json.loads(row["profile_json"]))
    prefs = Preferences.model_validate(json.loads(row["preferences_json"] or "{}"))
    user_id = _session_user(db, sid)
    opts = FeedOptions(max_age_days=max_age_days, remote_only=remote, seniority=sen, source=source)
    key = _key(row, user_id, max_age_days, remote, sen, source)
    hit = _cache_get(key)
    cached = hit is not None
    if hit is not None:
        items, timing = hit
    else:
        timing: dict[str, Any] = {}
        items = rank_all(_read_conn(request), profile, prefs, user_id=user_id, options=opts, timing=timing)
        _cache_put(key, items, timing)
    kept = [r for r in items if r.score >= min_fit]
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
        "cached": cached,
        "timing_ms": {**timing, "request_ms": round((time.perf_counter() - t0) * 1000, 1)},
    }


def _rerank_brief(profile_id: int, st: dict[str, Any] | None) -> dict[str, Any]:
    url = f"/api/feed/{profile_id}/rerank"
    if st is None:
        return {"status": "none", "start": url}
    return {"status": st["status"], "n_done": st["n_done"], "n_total": st["n_total"], "poll": url}


@router.post("/feed/{profile_id}/rerank", status_code=202)
def start_rerank(
    profile_id: int,
    request: Request,
    llm: Annotated[LLMClient, Depends(get_llm_client)],
) -> JSONResponse:
    sid, row = _owned_row(request, profile_id)
    user_id = _session_user(request.app.state.db, sid)
    try:
        started, st = rerank_jobs.start(
            _db_opener(request), profile_id, rank_fn=_rerank_fn(profile_id, row, user_id), client=llm
        )
    except rerank_jobs.Busy:
        return JSONResponse(
            {"detail": "Too many reranks are running. Try again shortly."},
            status_code=429,
            headers={"Retry-After": "10"},
        )
    except LookupError as exc:
        raise HTTPException(404, "Profile not found.") from exc
    body = {
        "profile_id": profile_id,
        "started": started,
        "status": st.get("status", "queued"),
        "top_n": st.get("top_n"),
        "poll": f"/api/feed/{profile_id}/rerank",
        "poll_after_ms": 2000,
    }
    return JSONResponse(body, status_code=202)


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
