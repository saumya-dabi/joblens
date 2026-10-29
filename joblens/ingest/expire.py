"""Expire postings from search/feed sources.

ATS boards return full snapshots, so run.py closes what a board dropped. Search and feed sources (LinkedIn guest,
Himalayas, The Muse, Jobicy, Remote OK, Adzuna, Jooble, USAJOBS and Arbeitnow when its walk is cut short) only show
recent or matching postings, so a posting missing from one response proves nothing. Instead, a search/feed badge not
seen for STALE_DAYS is marked gone, and a job is closed once it has no live badge left. A job that an ATS board still
lists keeps its live ATS badge and stays open.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from joblens.db import transaction
from joblens.ingest.freshness import FEED_KINDS, STALE_DAYS, iso_days_ago
from joblens.ingest.store import now_iso

_CHUNK = 500


def expire_stale(
    conn: sqlite3.Connection,
    days: float = STALE_DAYS,
    kinds: tuple[str, ...] = FEED_KINDS,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict:
    cutoff = iso_days_ago(days, now)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ") if now else now_iso()
    marks = ",".join("?" * len(kinds))
    rows = conn.execute(
        "SELECT js.source_id, js.external_id, js.job_id FROM job_sources js JOIN sources s ON s.id = js.source_id"
        f" WHERE s.kind IN ({marks}) AND js.gone_at IS NULL AND js.last_seen_at < ?",
        (*kinds, cutoff),
    ).fetchall()
    job_ids = sorted({r["job_id"] for r in rows})
    out = {
        "cutoff": cutoff,
        "stale_badges": len(rows),
        "jobs_touched": len(job_ids),
        "closed": 0,
        "dry_run": dry_run,
    }
    if dry_run:
        out["would_close"] = sum(
            conn.execute(
                f"SELECT COUNT(*) FROM jobs j WHERE j.id IN ({','.join('?' * len(chunk))}) AND j.closed_at IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM job_sources x JOIN sources s ON s.id = x.source_id"
                f"   WHERE x.job_id = j.id AND x.gone_at IS NULL AND NOT (s.kind IN ({marks}) AND x.last_seen_at < ?))",
                (*chunk, *kinds, cutoff),
            ).fetchone()[0]
            for chunk in _chunks(job_ids)
        )
        return out
    with transaction(conn):
        for r in rows:
            conn.execute(
                "UPDATE job_sources SET gone_at = ? WHERE source_id = ? AND external_id = ? AND gone_at IS NULL",
                (stamp, r["source_id"], r["external_id"]),
            )
        for chunk in _chunks(job_ids):
            out["closed"] += conn.execute(
                f"UPDATE jobs SET closed_at = ? WHERE id IN ({','.join('?' * len(chunk))}) AND closed_at IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM job_sources x WHERE x.job_id = jobs.id AND x.gone_at IS NULL)",
                (stamp, *chunk),
            ).rowcount
    return out


def _chunks(ids: list[int]):
    for i in range(0, len(ids), _CHUNK):
        yield ids[i : i + _CHUNK]
