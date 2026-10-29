"""Feed API (P4): GET /api/feed/{profile_id} -> the ranked jobs for a profile the caller's session owns.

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

from fastapi import APIRouter, HTTPException, Query, Request

from joblens.match.feed import RankedJob, rank_all
from joblens.match.retrieve import FeedOptions
from joblens.profile import store
from joblens.profile.api import COOKIE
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
    sid = store.session_for_token(db, request.cookies.get(COOKIE))
    if sid is None:
        raise HTTPException(401, "No active session. Upload a resume first.")
    row = store.get_profile_row(db, profile_id, sid)
    if row is None:
        raise HTTPException(404, "Profile not found.")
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
    key = (profile_id, row["updated_at"], row["profile_json"], row["preferences_json"], user_id,
           max_age_days, remote, tuple(sen or ()), source)  # fmt: skip
    items: list[RankedJob] = []
    timing: dict[str, Any] = {}
    with _cache_lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_TTL_S:
            items, timing = hit[1], hit[2]
        else:
            hit = None
    cached = hit is not None
    if hit is None:
        items = rank_all(_read_conn(request), profile, prefs, user_id=user_id, options=opts, timing=timing)
        with _cache_lock:
            _cache[key] = (time.monotonic(), items, timing)
            while len(_cache) > 64:
                _cache.popitem(last=False)
    kept = [r for r in items if r.score >= min_fit]
    page = kept[offset : offset + limit]
    return {
        "profile_id": profile_id,
        "total": len(kept),
        "offset": offset,
        "limit": limit,
        "items": [r.to_dict() for r in page],
        "cached": cached,
        "timing_ms": {**timing, "request_ms": round((time.perf_counter() - t0) * 1000, 1)},
    }
