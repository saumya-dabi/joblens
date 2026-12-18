"""Public sample feed (`/jobs/sample`, S6 option B in docs/design/S6_FEED_SEO.md).

A cookie-free, indexable page that shows what JobLens does: the live index ranked against the built-in FICTIONAL
sample resume (`joblens/web/demo_resume.txt`, "Alex Rivera (fictional sample)"), rendered with the real feed's job
card partial. Nothing per visitor is read or written for the ranking: no session, no profile row, no user jobs
(rank_feed with no session/user only sees public jobs), so the page holds no personal data.

Cost bound: the top of the ranking is cached in memory per (database, sample file, month) for `TTL_S`. A request
that finds a stale entry gets it at once and starts at most one background refresh; only the very first request
after a restart ranks synchronously, and concurrent first requests share one ranking (single flight). So a crawler
can't make this page cost more than one ranking per `TTL_S` per process.

Durable copy (DR-050, 2026-12-18). On Vercel every new function instance starts with an empty cache, ranked in the
visitor's request (23.4 s measured on 2026-12-18), and a background refresh freezes with the function. With
`JOBLENS_SAMPLE_CACHE_DB` on, the ranking (with its cached fits: public jobs and the fictional sample only) is also
kept in the user database's `page_cache` table (migration 0027). A cold instance reads it in one query, a scheduled
`POST /api/sample/refresh` (.github/workflows/warm.yml) re-ranks it every 10 minutes, and a visitor ranks only
when no copy younger than `MAX_STALE_S` exists.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from joblens.match import api as match_api
from joblens.match import rerank_jobs
from joblens.match.feed import filter_feed, pool_seniority, rank_feed
from joblens.match.retrieve import FeedOptions
from joblens.profile import api as profile_api
from joblens.web import demo as web_demo
from joblens.web import view
from joblens.web.router import render, templates

log = logging.getLogger("joblens.web.sample")

PATH = "/jobs/sample"
TTL_S = 600.0  # recompute at most every 10 minutes per process
LIMIT = 20
MAX_STALE_S = (
    24 * 3600.0
)  # a durable copy older than this is ranked again in the request (the refresher stopped)
DURABLE_PREFIX = "sample:"

router = APIRouter(include_in_schema=False)
# base.html shows the footer link only when this module is loaded (a template edit goes live before a restart).
templates.env.globals["sample_feed_path"] = PATH


@dataclass(frozen=True)
class SampleFeed:
    items: list[dict[str, Any]]  # the top LIMIT jobs as RankedJob.to_dict(), best first by the shown score
    total: int  # jobs in the sample's unfiltered feed
    ranked_at: datetime  # UTC
    monotonic: float
    # the rerank window: the top-N job ids in Stage 2 order, the only jobs that may carry a fit check (RA-4)
    window: tuple[int, ...] = ()


_cache: dict[tuple, SampleFeed] = {}
_lock = threading.Lock()  # guards _cache and _refreshing
_compute_lock = threading.Lock()  # single flight: one ranking at a time
_refreshing: set[tuple] = set()
_stats = {"computed": 0}


def clear_cache() -> None:
    with _lock:
        _cache.clear()
        _refreshing.clear()
    _stats["computed"] = 0


def _key(db_path: str) -> tuple:
    return (db_path, web_demo.demo_sha256(), profile_api._as_of())


def _compute(conn: Any) -> SampleFeed:
    s = web_demo.sample(profile_api._as_of())
    items = rank_feed(
        conn, s.profile, s.prefs, links=[], options=FeedOptions(seniority=pool_seniority(s.prefs, None))
    )
    kept = filter_feed(items, s.prefs, FeedOptions())  # the real feed with no on-screen filters
    _stats["computed"] += 1
    top_items = kept[:LIMIT]
    window = tuple(r.job_id for r in top_items[: rerank_jobs.top_n_setting()])
    # RA-4: cached real fits only for the rerank window, the set a fit check of the sample's top N reads.
    items = _with_fits([r.to_dict() for r in top_items], web_demo.get_sample_fits(conn, list(window)))
    return SampleFeed(
        items=items,
        total=len(kept),
        ranked_at=datetime.now(UTC),
        monotonic=time.monotonic(),
        window=window,
    )


def _with_fits(items: list[dict[str, Any]], fits: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """Copies of `items` carrying their fit (if any), best fit first by the shown score (RA-3)."""
    out = []
    for it in items:
        d = dict(it)
        d["fit"] = fits.get(int(d["job_id"]))
        out.append(d)
    return view.order_by_shown_score(out)


def _fresh(entry: SampleFeed | None, now: float) -> bool:
    return entry is not None and now - entry.monotonic < TTL_S


# ------------------------------------------------------------------------------------------------ durable copy


def _durable_on(request: Request) -> bool:
    return bool(getattr(request.app.state.settings, "sample_cache_db", False))


def _durable_key(key: tuple) -> str:
    """The page_cache key: the sample file's hash and the month (the database is the one the row lives in)."""
    return DURABLE_PREFIX + f"{key[1]}:{key[2]}"


def _to_json(entry: SampleFeed) -> str:
    return json.dumps(
        {
            "items": entry.items,
            "total": entry.total,
            "ranked_at": entry.ranked_at.isoformat(),
            "window": list(entry.window),
        },
        separators=(",", ":"),
        default=str,
    )


def _from_json(raw: str) -> SampleFeed | None:
    """The stored copy, with `monotonic` set back by its age so `_fresh` and TTL_S apply to it unchanged."""
    try:
        d = json.loads(raw)
        ranked_at = datetime.fromisoformat(d["ranked_at"])
        if ranked_at.tzinfo is None:
            ranked_at = ranked_at.replace(tzinfo=UTC)
        age = max(0.0, (datetime.now(UTC) - ranked_at).total_seconds())
        return SampleFeed(
            items=list(d["items"]),
            total=int(d["total"]),
            ranked_at=ranked_at,
            monotonic=time.monotonic() - age,
            window=tuple(int(j) for j in d.get("window") or ()),
        )
    except (TypeError, ValueError, KeyError):
        return None


def _age_s(entry: SampleFeed) -> float:
    return time.monotonic() - entry.monotonic


def read_durable(conn: Any, key: tuple) -> SampleFeed | None:
    """The stored ranking for `key`, or None (no row, no table yet, or a read error). Never raises."""
    try:
        row = conn.execute("SELECT v FROM page_cache WHERE k = ?", (_durable_key(key),)).fetchone()
    except Exception:  # noqa: BLE001 - the table may not exist before migration 0027: rank as before
        log.debug("sample durable read failed", exc_info=True)
        return None
    return _from_json(row[0]) if row else None


def write_durable(conn: Any, key: tuple, entry: SampleFeed) -> bool:
    """Store the ranking for every instance. Best effort: False on any error (read-only database, no table)."""
    try:
        conn.execute(
            "INSERT OR REPLACE INTO page_cache (k, v, made_at) VALUES (?, ?, ?)",
            (_durable_key(key), _to_json(entry), entry.ranked_at.isoformat()),
        )
        commit = getattr(conn, "commit", None)
        if callable(commit):
            commit()
        return True
    except Exception:  # noqa: BLE001
        log.warning("sample durable write failed", exc_info=True)
        return False


def _from_durable(request: Request, key: tuple) -> SampleFeed | None:
    """The durable copy into this process's cache (when it is not older than MAX_STALE_S)."""
    if not _durable_on(request):
        return None
    entry = read_durable(request.app.state.db, key)
    if entry is None or _age_s(entry) > MAX_STALE_S:
        return None
    with _lock:
        mine = _cache.get(key)
        if mine is None or mine.monotonic < entry.monotonic:
            _cache[key] = entry
    return entry


def _refresh_in_background(key: tuple, db_path: str) -> None:

    def run() -> None:
        try:
            from joblens.db import connect_readonly

            conn = connect_readonly(db_path, busy_timeout_ms=30_000)  # a file or the Turso user DB
            try:
                with _compute_lock:
                    entry = _compute(conn)
            finally:
                conn.close()
            with _lock:
                _cache[key] = entry
        except Exception:  # the stale copy keeps being served; the next request retries
            log.warning("sample feed refresh failed", exc_info=True)
        finally:
            with _lock:
                _refreshing.discard(key)

    threading.Thread(target=run, name="sample-feed-refresh", daemon=True).start()


def sample_feed(request: Request) -> SampleFeed:
    """The cached sample ranking: fresh -> as is; stale -> as is plus one background refresh; missing -> rank now."""
    db_path = str(request.app.state.settings.db_path)
    key = _key(db_path)
    now = time.monotonic()
    with _lock:
        entry = _cache.get(key)
        if _fresh(entry, now):
            return entry  # type: ignore[return-value]
        if entry is not None:
            if key not in _refreshing and db_path != ":memory:":
                _refreshing.add(key)
                _refresh_in_background(key, db_path)
            return entry
    stored = _from_durable(request, key)  # DR-050: another instance's ranking, one query instead of a ranking
    if stored is not None:
        return stored
    with _compute_lock:
        with _lock:
            entry = _cache.get(key)
        if entry is not None:  # another request ranked while this one waited
            return entry
        entry = _compute(match_api._read_conn(request))
        with _lock:
            if len(_cache) > 8:
                _cache.clear()
            _cache[key] = entry
    if _durable_on(request):
        write_durable(request.app.state.db, key, entry)
    log.info("sample feed ranked", extra={"total": entry.total})
    return entry


def cached_sample_feed(request: Request, refresh: bool = True) -> SampleFeed | None:
    """The cached sample ranking WITHOUT ever ranking in the caller's thread (the landing's live hero, DR-026 R1).

    Same cache key as `sample_feed`. Fresh -> the entry; stale -> the entry plus the one background refresh
    `sample_feed` starts; missing -> None plus that same single background refresh (so the first landing view after a
    deploy primes the card for the next). `:memory:` never refreshes in the background (no second connection can see
    it). `refresh=False` only reads (the landing passes it under pytest, where a background ranking would race the
    test's own data and could load the real embedder)."""
    db_path = str(request.app.state.settings.db_path)
    key = _key(db_path)
    with _lock:
        entry = _cache.get(key)
        if _fresh(entry, time.monotonic()):
            return entry
    if entry is None:  # DR-050: a cold instance shows the stored ranking instead of no live card
        entry = _from_durable(request, key)
        if _fresh(entry, time.monotonic()):
            return entry
    with _lock:
        if refresh and key not in _refreshing and db_path != ":memory:":
            _refreshing.add(key)
            _refresh_in_background(key, db_path)
    return entry


def refresh_durable(request: Request, force: bool = False) -> dict[str, Any]:
    """DR-050: rank the sample now and store it, unless the stored copy is younger than TTL_S (so callers can't make
    it rank more than once per TTL_S). Runs in the caller's request: on Vercel nothing may outlive it."""
    if not _durable_on(request):
        return {"refreshed": False, "reason": "off"}
    key = _key(str(request.app.state.settings.db_path))
    stored = read_durable(request.app.state.db, key)
    if stored is not None and not force and _age_s(stored) < TTL_S:
        return {"refreshed": False, "reason": "fresh", "age_s": round(_age_s(stored))}
    t0 = time.monotonic()
    with _compute_lock:
        entry = _compute(match_api._read_conn(request))
    with _lock:
        _cache[key] = entry
    ok = write_durable(request.app.state.db, key, entry)
    return {"refreshed": ok, "seconds": round(time.monotonic() - t0, 1), "total": entry.total}


def _item_list_ld(request: Request, items: list[dict[str, Any]]) -> dict[str, Any]:
    """schema.org ItemList of the ranked jobs (position = rank on the page, url = the public job page)."""
    settings = request.app.state.settings
    data = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": "Jobs ranked for a fictional sample resume",
        "itemListOrder": "https://schema.org/ItemListOrderDescending",
        "numberOfItems": len(items),
        "itemListElement": [
            {
                "@type": "ListItem",
                "position": i,
                "url": settings.absolute_url(f"/jobs/{it['job_id']}"),
                "name": f"{it['title']} at {it['company_name']}",
            }
            for i, it in enumerate(items, start=1)
        ],
    }
    return data  # the template's |tojson escapes <, >, & and ' so the JSON can't close the <script>


@router.api_route(PATH, methods=["GET", "HEAD"], response_class=HTMLResponse)
def sample_feed_page(request: Request):
    feed = sample_feed(request)
    items = feed.items
    fits = {int(it["job_id"]): it["fit"] for it in items if it.get("fit")}
    if not fits and feed.window:  # fits written since the ranking was cached: still only the window's
        fits = web_demo.get_sample_fits(match_api._read_conn(request), list(feed.window))
        if fits:
            items = _with_fits(items, fits)

    deep = web_demo.sample_deep_state(items, fits)
    return render(
        request,
        "sample.html",
        page="sample",
        items=items,
        total=feed.total,
        ranked_at=feed.ranked_at,
        profile_id=None,
        public_sample=True,
        demo_profile=False,  # this page carries its own fictional-sample banner
        sample_name=web_demo.SAMPLE_NAME,
        sample_role=web_demo.SAMPLE_ROLE,
        item_list_ld=_item_list_ld(request, items),
        deep=deep,
        ids=",".join(str(it["job_id"]) for it in items),
    )


@router.post("/api/sample/refresh")
def sample_refresh(request: Request) -> JSONResponse:
    """DR-050: the scheduled refresher (.github/workflows/warm.yml). Ranks at most once per TTL_S whoever calls it,
    rate-limited per IP (joblens.auth.security), and answers only counts and timings."""
    try:
        return JSONResponse(refresh_durable(request))
    except Exception:  # noqa: BLE001
        log.warning("sample refresh failed", exc_info=True)
        return JSONResponse({"refreshed": False, "reason": "error"}, status_code=503)
