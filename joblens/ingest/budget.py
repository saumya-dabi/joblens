"""Daily request budgets per source, stored in SQLite so every process (timers, API fan-out) shares them."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from joblens.db import transaction


def today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def used(conn: sqlite3.Connection, source_id: str, day: str | None = None) -> int:
    row = conn.execute(
        "SELECT used FROM request_budget WHERE source_id = ? AND day = ?", (source_id, day or today())
    ).fetchone()
    return int(row[0]) if row else 0


def take(
    conn: sqlite3.Connection, source_id: str, cap: int | None, n: int = 1, day: str | None = None
) -> bool:
    """Reserve n requests from today's budget. Returns False (and reserves nothing) if that would exceed cap."""
    if cap is None:
        return True
    day = day or today()
    with transaction(conn):
        current = used(conn, source_id, day)
        if current + n > cap:
            return False
        conn.execute(
            "INSERT INTO request_budget(source_id, day, used) VALUES (?, ?, ?)"
            " ON CONFLICT(source_id, day) DO UPDATE SET used = used + excluded.used",
            (source_id, day, n),
        )
    return True
