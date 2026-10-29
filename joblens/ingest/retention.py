"""Retention: keep the index from growing with postings that are long gone.

What takes the space (live DB, 2026-10-29, 2.68 GB): the `jobs` table 1.76 GB, of which descriptions are 1.42 GB, and
the FTS index 0.73 GB; `job_sources` is 67 MB (raw_json 11.5 MB). Almost every job is still open on day one, so the
policy is about growth: ATS snapshots close postings every run, and closed rows would otherwise stay forever.

Policy (each step is idempotent and commits in batches of BATCH rows):
1. Public jobs closed more than CLOSED_DAYS (30) ago are deleted, unless a user saved them (saved_jobs rows keep
   pointing at a live row) or a user owns them (private jobs). The jobs_ad trigger removes their FTS rows; their
   badges and match_cache rows go by ON DELETE CASCADE.
2. Badges gone more than GONE_DAYS (7) ago keep only the raw_json keys the code reads: requisition ids (the store's
   same-board veto still reads them on closed candidates) and the `_badge` snapshot (dedupe audits).
3. Health and cache tables: source_runs older than RUNS_DAYS (30), fanout_cache entries older than FANOUT_DAYS (7;
   the cache TTL is 6 h) and request_budget days older than RUNS_DAYS.

Deleting rows frees pages inside the file; only VACUUM gives them back to the OS. `retain` reports the reclaimable
bytes (freelist_count * page_size) and never runs VACUUM itself.

    joblens retain [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from datetime import datetime

from joblens.db import transaction
from joblens.ingest.freshness import iso_days_ago
from joblens.ingest.store import REQ_KEYS

CLOSED_DAYS = 30
GONE_DAYS = 7
RUNS_DAYS = 30
FANOUT_DAYS = 7
BATCH = 500
BUSY_TIMEOUT_MS = 60_000
KEEP_RAW_KEYS = (*REQ_KEYS, "_badge")


def _deletable_jobs_sql() -> str:
    return (
        "FROM jobs j WHERE j.closed_at IS NOT NULL AND j.closed_at < ? AND j.owner_user_id IS NULL"
        " AND NOT EXISTS (SELECT 1 FROM saved_jobs s WHERE s.job_id = j.id)"
    )


def trim_raw(raw_json: str | None) -> str | None:
    """raw_json reduced to KEEP_RAW_KEYS (None when nothing is left)."""
    if not raw_json:
        return None
    try:
        raw = json.loads(raw_json)
    except ValueError:
        return None
    if not isinstance(raw, dict):
        return None
    kept = {k: raw[k] for k in KEEP_RAW_KEYS if k in raw}
    return json.dumps(kept) if kept else None


def space_report(conn: sqlite3.Connection) -> dict:
    page = conn.execute("PRAGMA page_size").fetchone()[0]
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    free = conn.execute("PRAGMA freelist_count").fetchone()[0]
    return {"db_bytes": page * pages, "freelist_bytes": page * free}


def retain(
    conn: sqlite3.Connection,
    dry_run: bool = False,
    now: datetime | None = None,
    closed_days: float = CLOSED_DAYS,
    gone_days: float = GONE_DAYS,
    runs_days: float = RUNS_DAYS,
    fanout_days: float = FANOUT_DAYS,
    batch: int = BATCH,
) -> dict:
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    t0 = time.monotonic()
    closed_cut = iso_days_ago(closed_days, now)
    gone_cut = iso_days_ago(gone_days, now)
    runs_cut = iso_days_ago(runs_days, now)
    fanout_cut = iso_days_ago(fanout_days, now)
    out: dict = {"dry_run": dry_run, "closed_before": closed_cut, "before": space_report(conn)}

    job_ids = [
        r[0] for r in conn.execute(f"SELECT j.id {_deletable_jobs_sql()} ORDER BY j.id", (closed_cut,))
    ]
    out["kept_saved"] = conn.execute(
        "SELECT COUNT(*) FROM jobs j WHERE j.closed_at IS NOT NULL AND j.closed_at < ? AND j.owner_user_id IS NULL"
        " AND EXISTS (SELECT 1 FROM saved_jobs s WHERE s.job_id = j.id)",
        (closed_cut,),
    ).fetchone()[0]
    out["jobs_deleted"] = 0
    out["job_text_bytes"] = 0
    for i in range(0, len(job_ids), batch):
        chunk = job_ids[i : i + batch]
        marks = ",".join("?" * len(chunk))
        out["job_text_bytes"] += conn.execute(
            f"SELECT COALESCE(SUM(length(description_text)), 0) FROM jobs WHERE id IN ({marks})", chunk
        ).fetchone()[0]
        if dry_run:
            out["jobs_deleted"] += len(chunk)
            continue
        with transaction(conn):  # re-check inside the write lock: reopened or saved meanwhile stays
            out["jobs_deleted"] += conn.execute(
                f"DELETE FROM jobs WHERE id IN ({marks}) AND id IN (SELECT j.id {_deletable_jobs_sql()})",
                (*chunk, closed_cut),
            ).rowcount

    rows = conn.execute(
        "SELECT source_id, external_id, raw_json FROM job_sources WHERE gone_at IS NOT NULL AND gone_at < ?"
        " AND raw_json IS NOT NULL",
        (gone_cut,),
    ).fetchall()
    trims = [(trim_raw(r[2]), r[0], r[1], len(r[2])) for r in rows]
    trims = [t for t in trims if (len(t[0]) if t[0] else 0) < t[3]]
    out["badges_trimmed"] = len(trims)
    out["raw_bytes_saved"] = sum(t[3] - (len(t[0]) if t[0] else 0) for t in trims)
    if not dry_run:
        for i in range(0, len(trims), batch):
            with transaction(conn):
                conn.executemany(
                    "UPDATE job_sources SET raw_json = ? WHERE source_id = ? AND external_id = ?"
                    " AND gone_at IS NOT NULL",
                    [t[:3] for t in trims[i : i + batch]],
                )

    small = {
        "source_runs": ("source_runs WHERE started_at < ? AND status != 'running'", runs_cut),
        "fanout_cache": ("fanout_cache WHERE fetched_at < ?", fanout_cut),
        "request_budget": ("request_budget WHERE day < ?", runs_cut[:10]),
    }
    for name, (where, cut) in small.items():
        if dry_run:
            out[f"{name}_deleted"] = conn.execute(f"SELECT COUNT(*) FROM {where}", (cut,)).fetchone()[0]
            continue
        n = 0
        while True:  # rowid batches keep each write transaction short
            with transaction(conn):
                k = conn.execute(
                    f"DELETE FROM {name.split()[0]} WHERE rowid IN (SELECT rowid FROM {where} LIMIT ?)",
                    (cut, batch),
                ).rowcount
            n += k
            if k < batch:
                break
        out[f"{name}_deleted"] = n
    out["after"] = space_report(conn)
    out["vacuum_would_reclaim_bytes"] = out["after"]["freelist_bytes"]
    out["secs"] = round(time.monotonic() - t0, 2)
    return out


def checkpoint(conn: sqlite3.Connection) -> dict:
    """PRAGMA wal_checkpoint(TRUNCATE): (busy, wal pages, checkpointed pages). busy=1 means a reader or writer
    held it back; nothing is lost, the WAL is simply not truncated this time."""
    busy, log, done = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    return {"busy": busy, "wal_pages": log, "checkpointed": done}


def cmd_retain(args: argparse.Namespace) -> int:
    from joblens.config import get_settings
    from joblens.db import connect, migrate

    conn = connect(get_settings().db_path)
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    migrate(conn)
    out = retain(conn, dry_run=args.dry_run)
    if args.checkpoint and not args.dry_run:
        out["checkpoint"] = checkpoint(conn)
    print(json.dumps(out))
    return 0


def retain_after_feeds(conn: sqlite3.Connection) -> dict:
    """The feeds group's last step (after expire): a few indexed deletes, well under a second on the live DB."""
    try:
        return retain(conn)
    except (
        sqlite3.OperationalError
    ) as exc:  # e.g. locked past busy_timeout: retention can wait for the next run
        return {"error": repr(exc)}


def add_parser(sub, after_group: argparse.ArgumentParser | None = None) -> None:
    """Register `joblens retain`; with `after_group` (the ingest-group parser), the feeds group run ends with
    retention, after its expire step."""
    p = sub.add_parser("retain", help="delete long-closed jobs, trim gone badges, prune health/cache tables")
    p.add_argument("--dry-run", action="store_true", help="print what would go, write nothing")
    p.add_argument("--checkpoint", action="store_true", help="then PRAGMA wal_checkpoint(TRUNCATE)")
    p.set_defaults(func=cmd_retain)
    if after_group is None:
        return
    run_group = after_group.get_default("func")

    def run_group_then_retain(args: argparse.Namespace) -> int:
        rc = run_group(args)
        if args.group == "feeds":
            from joblens.config import get_settings
            from joblens.db import connect

            conn = connect(get_settings().db_path)
            try:
                print(json.dumps({"retain": retain_after_feeds(conn)}), flush=True)
            finally:
                conn.close()
        return rc

    after_group.set_defaults(func=run_group_then_retain)
