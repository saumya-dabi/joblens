"""On-demand fan-out: when a profile is ready, query search-style sources for its titles and locations.

Results are cached for 6 hours per (source, query), every request is charged to the shared daily budget, and a
429/999 pauses the source for 6 hours. Runs in the background (never inside a request; Vercel cuts at 120 s).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime, timedelta

from joblens.config import get_settings
from joblens.ingest import budget
from joblens.ingest.base import get_connector
from joblens.ingest.http import PoliteClient, SourceBlocked
from joblens.ingest.normalize import normalize
from joblens.ingest.run import BLOCK_PAUSE, source_paused
from joblens.ingest.store import ensure_source, now_iso, upsert_jobs

log = logging.getLogger("joblens.fanout")

CACHE_TTL = timedelta(hours=6)
DEFAULT_SOURCES = ("linkedin_guest", "himalayas", "themuse", "adzuna", "jooble")
MAX_QUERIES = 6  # per profile: e.g. 3 titles x 2 locations


def query_key(query: str, location: str) -> str:
    return f"{' '.join(query.lower().split())}|{' '.join(location.lower().split())}"


def _cached(conn: sqlite3.Connection, source_id: str, key: str) -> list[int] | None:
    row = conn.execute(
        "SELECT fetched_at, job_ids FROM fanout_cache WHERE source_id = ? AND query_key = ?", (source_id, key)
    ).fetchone()
    if not row:
        return None
    fetched = datetime.strptime(row["fetched_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    if datetime.now(UTC) - fetched > CACHE_TTL:
        return None
    return json.loads(row["job_ids"])


def _enabled(source_id: str) -> bool:
    if source_id == "linkedin_guest":
        return get_settings().source_linkedin_guest
    return True


def fanout(
    conn: sqlite3.Connection,
    queries: list[tuple[str, str]],
    sources: tuple[str, ...] = DEFAULT_SOURCES,
    client: PoliteClient | None = None,
) -> dict:
    """Run each (query, location) against each search source. Returns {source: {'jobs': n, 'cached': n, ...}}."""
    queries = queries[:MAX_QUERIES]
    own = client is None
    client = client or PoliteClient(host_intervals={"www.linkedin.com": 4.0}, retries=1)
    report: dict[str, dict] = {}
    try:
        for sid in sources:
            rep = report.setdefault(sid, {"jobs": 0, "cached": 0, "requests": 0, "skipped": None})
            if not _enabled(sid):
                rep["skipped"] = "disabled"
                continue
            connector = get_connector(sid)
            if not hasattr(connector, "search"):
                rep["skipped"] = "no search"
                continue
            ensure_source(conn, sid, connector.kind, connector.rate_limit_per_min, connector.daily_cap)
            if source_paused(conn, sid):
                rep["skipped"] = "paused"
                continue
            for q, loc in queries:
                key = query_key(q, loc)
                hit = _cached(conn, sid, key)
                if hit is not None:
                    rep["cached"] += len(hit)
                    continue
                if not budget.take(conn, sid, connector.daily_cap):
                    rep["skipped"] = "daily cap"
                    break
                rep["requests"] += 1
                try:
                    raws = connector.search(client, q, loc)
                except SourceBlocked as exc:
                    until = (datetime.now(UTC) + BLOCK_PAUSE).strftime("%Y-%m-%dT%H:%M:%SZ")
                    conn.execute(
                        "UPDATE sources SET paused_until = ?, last_error = ? WHERE id = ?",
                        (until, str(exc), sid),
                    )
                    rep["skipped"] = "blocked"
                    break
                except Exception as exc:  # keep going with other sources
                    log.warning("fanout search failed", extra={"source": sid, "err": repr(exc)})
                    continue
                jobs = [normalize(r) for r in raws]
                upsert_jobs(conn, jobs)
                ids = [
                    r[0]
                    for j in jobs
                    if (
                        r := conn.execute(
                            "SELECT job_id FROM job_sources WHERE source_id = ? AND external_id = ?",
                            (j.source_id, j.external_id),
                        ).fetchone()
                    )
                ]
                conn.execute(
                    "INSERT INTO fanout_cache(source_id, query_key, fetched_at, job_ids) VALUES (?, ?, ?, ?)"
                    " ON CONFLICT(source_id, query_key) DO UPDATE SET fetched_at = excluded.fetched_at,"
                    " job_ids = excluded.job_ids",
                    (sid, key, now_iso(), json.dumps(ids)),
                )
                rep["jobs"] += len(ids)
            conn.execute(
                "UPDATE sources SET last_success_at = ? WHERE id = ? AND ? > 0",
                (now_iso(), sid, rep["requests"]),
            )
    finally:
        if own:
            client.close()
    return report
