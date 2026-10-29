"""Run connectors: fetch each target, normalize, upsert, close dropped postings, and record health."""

from __future__ import annotations

import logging
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from joblens.ingest.base import get_connector
from joblens.ingest.freshness import FEED_KINDS, VISIBLE_DAYS, iso_days_ago
from joblens.ingest.http import PoliteClient, SourceBlocked
from joblens.ingest.normalize import normalize
from joblens.ingest.store import UpsertStats, ensure_source, mark_gone, now_iso, upsert_jobs

log = logging.getLogger("joblens.ingest")

BLOCK_PAUSE = timedelta(hours=6)
MAX_HOST_BLOCKS = 3  # per-host-block sources: this many 429s in one run pauses the whole source


def source_paused(conn: sqlite3.Connection, source_id: str) -> bool:
    row = conn.execute("SELECT paused_until, enabled FROM sources WHERE id = ?", (source_id,)).fetchone()
    if not row:
        return False
    if not row["enabled"]:
        return True
    return bool(row["paused_until"] and row["paused_until"] > now_iso())


def _fetch(connector, client: PoliteClient, target: str):
    before = sum(client.requests.values())
    started = now_iso()
    try:
        return target, started, connector.fetch(client, target), None, sum(client.requests.values()) - before
    except SourceBlocked as exc:
        # Sources whose boards live on separate hosts (Recruitee subdomains, Workday tenants) block per host:
        # record the target as failed and keep going; run_source pauses the source after several blocks.
        if getattr(connector, "per_host_block", False):
            return target, started, None, exc, sum(client.requests.values()) - before
        raise
    except Exception as exc:
        return target, started, None, exc, sum(client.requests.values()) - before


def _write(conn: sqlite3.Connection, connector, target, started, result, exc, n_requests) -> UpsertStats:
    run_id = conn.execute(
        "INSERT INTO source_runs(source_id, target, started_at, http_requests) VALUES (?, ?, ?, ?)",
        (connector.source_id, target, started, n_requests),
    ).lastrowid
    if exc is not None:
        log.warning("fetch failed", extra={"source": connector.source_id, "target": target, "err": repr(exc)})
        conn.execute(
            "UPDATE source_runs SET finished_at = ?, status = 'error', error = ? WHERE id = ?",
            (now_iso(), repr(exc)[:500], run_id),
        )
        return UpsertStats()
    jobs = []
    for raw in result.jobs:
        try:
            jobs.append(normalize(raw))
        except Exception as e:  # one bad posting must not sink the board
            log.warning("normalize failed", extra={"source": connector.source_id, "err": repr(e)})
    if getattr(connector, "kind", "ats") in FEED_KINDS:
        # Feeds can't tell us a posting closed, and some (The Muse) serve postings years old: index only what the
        # default view would show (P2: older than 45 days is hidden). Unseen feed postings expire (expire.py).
        cutoff = iso_days_ago(VISIBLE_DAYS)
        fresh = [j for j in jobs if not j.posted_at or j.posted_at >= cutoff]
        if len(fresh) < len(jobs):
            log.info(
                "skipped stale feed postings",
                extra={"source": connector.source_id, "n": len(jobs) - len(fresh)},
            )
        jobs = fresh
    stats = upsert_jobs(conn, jobs, seen_at=started)
    if result.complete and not result.error:
        stats.closed = mark_gone(
            conn, connector.source_id, {j.external_id for j in jobs}, target or None, started
        )
    status = "ok" if not result.error else "error"
    conn.execute(
        "UPDATE source_runs SET finished_at = ?, status = ?, error = ?, jobs_seen = ?, jobs_new = ?, jobs_closed = ?"
        " WHERE id = ?",
        (now_iso(), status, result.error, stats.seen, stats.new, stats.closed, run_id),
    )
    return stats


def run_source(
    conn: sqlite3.Connection,
    source_id: str,
    targets: list[str] | None = None,
    limit: int | None = None,
    client: PoliteClient | None = None,
    workers: int = 1,
) -> dict:
    """Fetch targets (optionally in parallel threads), but write to SQLite only from this thread."""
    connector = get_connector(source_id)
    ensure_source(conn, source_id, connector.kind, connector.rate_limit_per_min, connector.daily_cap)
    if source_paused(conn, source_id):
        log.info("source paused", extra={"source": source_id})
        return {"source": source_id, "skipped": "paused"}
    own_client = client is None
    client = client or PoliteClient(**getattr(connector, "client_options", {}))
    tlist = list(targets) if targets is not None else list(connector.targets())
    if limit is not None:
        tlist = tlist[:limit]
    total = UpsertStats()
    ok_targets = err_targets = 0
    t0 = time.monotonic()
    blocked = None
    host_blocks = 0
    try:
        with ThreadPoolExecutor(max(1, workers)) as ex:
            futures = [ex.submit(_fetch, connector, client, t) for t in tlist]
            for fut in as_completed(futures):
                try:
                    target, started, result, exc, n = fut.result()
                except SourceBlocked as e:
                    blocked = e
                    for f in futures:
                        f.cancel()
                    break
                if isinstance(exc, SourceBlocked):
                    host_blocks += 1
                    if host_blocks >= MAX_HOST_BLOCKS:
                        blocked = exc
                        for f in futures:
                            f.cancel()
                        _write(conn, connector, target, started, result, exc, n)
                        break
                s = _write(conn, connector, target, started, result, exc, n)
                if exc is None and result is not None and not result.error:
                    ok_targets += 1
                else:
                    err_targets += 1
                for k, v in asdict(s).items():
                    setattr(total, k, getattr(total, k) + v)
    finally:
        if own_client:
            client.close()
    if blocked is not None:
        until = (datetime.now(UTC) + BLOCK_PAUSE).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute(
            "UPDATE sources SET paused_until = ?, last_error = ? WHERE id = ?",
            (until, str(blocked), source_id),
        )
        log.warning("source blocked; paused 6h", extra={"source": source_id, "err": str(blocked)})
    elif ok_targets:
        conn.execute(
            "UPDATE sources SET last_success_at = ?, last_error = NULL WHERE id = ?", (now_iso(), source_id)
        )
    elif err_targets:
        conn.execute(
            "UPDATE sources SET last_error = ? WHERE id = ?", (f"{err_targets} targets failed", source_id)
        )
    out = {
        "source": source_id,
        "targets": len(tlist),
        "ok_targets": ok_targets,
        "error_targets": err_targets,
        "blocked": bool(blocked),
        "secs": round(time.monotonic() - t0, 1),
    } | asdict(total)
    log.info("source done", extra=out)
    return out
