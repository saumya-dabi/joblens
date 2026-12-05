"""Step-per-poll background work for serverless hosting (DR-034).

On a long-lived server a fit report or a deep check runs in a thread pool after the response (JOBLENS_BACKGROUND
unset or 'threads'). A serverless function is frozen once its response is sent and the next request may land on
another instance, so there the work is cut into bounded steps and each step runs inside a request: the page posts a
"tick" while the row is active, and every tick that gets the row's lease runs one step (JOBLENS_BACKGROUND=steps).
Three kinds of work run this way: the AI resume read (profile.api.advance_llm_merge), the fit report
(match.jdfit.report.advance) and the feed's deep check (match.rerank_jobs.advance).

The lease is one conditional UPDATE (atomic on SQLite and on Turso): it succeeds only when the row is still active
and no unexpired lease is held. A step that dies with its function simply lets the lease run out; `attempts` counts
the leases taken, so a row that keeps dying ends as an error instead of running forever.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

TS = "%Y-%m-%dT%H:%M:%SZ"
MODE_ENV = "JOBLENS_BACKGROUND"
# One step's LLM budget: room for one slow model call (llm.CALL_TIMEOUT_S) or two ordinary ones. It must stay well
# under the function's time limit (maxDuration 120 in deploy/vercel/app/vercel.json).
STEP_BUDGET_S = 65.0
# Longer than the function limit: a step killed by the platform frees its row a few seconds later.
LEASE_S = 135.0
# After a quick step (a cache hit) the same tick runs the next one.
CONTINUE_UNDER_S = 5.0
# table -> (key column, "still active" condition, lease column, attempts column)
_TABLES = {
    "fit_reports": ("id", "status IN ('queued', 'running')", "lease_until", "attempts"),
    "rerank_jobs": ("profile_id", "status IN ('queued', 'running')", "lease_until", "attempts"),
    "profiles": ("id", "llm_status = 'pending'", "llm_lease_until", "llm_attempts"),  # the AI resume read
    "interview_preps": ("id", "status IN ('queued', 'running')", "lease_until", "attempts"),  # DR-035
}


def steps_mode() -> bool:
    return os.environ.get(MODE_ENV, "threads").strip().lower() == "steps"


def stamp(offset_s: float = 0.0) -> str:
    return (datetime.now(UTC) + timedelta(seconds=offset_s)).strftime(TS)


def lease_live(lease_until: str | None) -> bool:
    return bool(lease_until) and str(lease_until) > stamp()


def take_lease(conn: sqlite3.Connection, table: str, key: Any, lease_s: float = LEASE_S) -> bool:
    """True when this caller now holds the row's lease (and attempts went up by one)."""
    col, active, lease, attempts = _TABLES[table]
    cur = conn.execute(
        f"UPDATE {table} SET {lease} = ?, {attempts} = {attempts} + 1 WHERE {col} = ?"
        f" AND {active} AND ({lease} IS NULL OR {lease} <= ?)",
        (stamp(lease_s), key, stamp()),
    )
    return cur.rowcount == 1


def release(conn: sqlite3.Connection, table: str, key: Any) -> None:
    col, _, lease, _ = _TABLES[table]
    conn.execute(f"UPDATE {table} SET {lease} = NULL WHERE {col} = ?", (key,))
