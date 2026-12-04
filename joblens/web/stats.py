"""Live index stats for the landing page, cached for 10 minutes per process.

Every query here is index-backed (no full scans per request): open jobs in the 45-day window use
idx_jobs_open_posted, countries use idx_jobs_country, live sources use idx_job_sources_seen. Measured on the live
database (319k jobs): about 30 ms each. A failure returns None so the landing page never breaks on stats.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from typing import Any

from joblens.catalog.backend import catalog_enabled, get_backend  # noqa: E402

log = logging.getLogger("joblens.web")

TTL_S = 600.0
_lock = threading.Lock()
_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}


def _compute_catalog() -> dict[str, Any] | None:
    """The figures catalog-sync recorded (DR-033): computed here they were full scans, about 100 s on the free tier."""
    pg = get_backend().pg
    row = pg.execute("SELECT value FROM catalog_meta WHERE key = 'stats'").fetchone()
    if not row:
        return None
    st = json.loads(row[0])
    return {k: st.get(k) for k in ("open_jobs", "week_jobs", "countries", "sources", "updated_at")}


def stats_from_pg(pg: Any) -> dict[str, Any]:
    """The same figures by scanning the served catalog (slow: only for `catalog-sync --bits-only`)."""
    visible, week, countries = pg.execute(
        "SELECT count(*), count(*) FILTER (WHERE fresh_at >= now() - interval '7 days'),"
        " count(DISTINCT country_code) FROM cjobs"
    ).fetchone()
    sources = [
        r[0]
        for r in pg.execute(
            "SELECT DISTINCT s->>'id' FROM cjobs, jsonb_array_elements(sources) s ORDER BY 1"
        ).fetchall()
    ]
    meta = pg.execute("SELECT updated_at FROM catalog_meta WHERE key = 'last_sync'").fetchone()
    updated = meta[0].isoformat().replace("+00:00", "Z") if meta and meta[0] else None
    return {
        "open_jobs": int(visible),
        "week_jobs": int(week),
        "countries": int(countries),
        "sources": sources,
        "updated_at": updated,
        "catalog_jobs": int(visible),
    }


def _compute(conn: sqlite3.Connection) -> dict[str, Any] | None:
    if catalog_enabled():
        return _compute_catalog()
    return compute_sqlite(conn)


def compute_sqlite(conn: sqlite3.Connection) -> dict[str, Any]:
    visible = conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE closed_at IS NULL"
        " AND COALESCE(posted_at, first_seen_at) >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-45 days')"
    ).fetchone()[0]
    week = conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE closed_at IS NULL"
        " AND COALESCE(posted_at, first_seen_at) >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-7 days')"
    ).fetchone()[0]
    countries = conn.execute(
        "SELECT COUNT(*) FROM (SELECT DISTINCT country_code FROM jobs WHERE country_code IS NOT NULL)"
    ).fetchone()[0]
    sources = [
        r[0]
        for r in conn.execute(
            "SELECT s.id FROM sources s WHERE s.enabled = 1 AND EXISTS ("
            " SELECT 1 FROM job_sources js WHERE js.source_id = s.id AND js.gone_at IS NULL) ORDER BY s.id"
        )
    ]
    updated = conn.execute("SELECT MAX(last_success_at) FROM sources").fetchone()[0]
    return {
        "open_jobs": int(visible),
        "week_jobs": int(week),
        "countries": int(countries),
        "sources": sources,
        "updated_at": updated,
    }


def index_stats(conn: sqlite3.Connection, key: str = "default") -> dict[str, Any] | None:
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < TTL_S:
            return hit[1]
    try:
        value: dict[str, Any] | None = _compute(conn)
    except Exception:  # sqlite3 or, in catalog mode, psycopg
        log.exception("index stats failed")
        value = None
    with _lock:
        _cache[key] = (now, value)
    return value


def clear() -> None:
    with _lock:
        _cache.clear()
