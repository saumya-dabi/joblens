"""Background worker that continuously pushes sync_outbox to Supabase (Plan A Task A8).

- Refuses to start (logs error and returns 2) when crypto box or sync DSN is missing.
- Loops push_once every 3 seconds while pending > 0, else sleeps 15 seconds.
- Exponential backoff on error from 5 seconds up to 5 minutes (300 seconds).
- Heartbeat every 6 hours to keep Supabase project active.
- State in SQLite table sync_state: last_ok_at, last_error_at, last_error (class name only), consecutive_errors.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

from joblens.config import Settings
from joblens.db import connect, migrate
from joblens.supa import config as supa_config
from joblens.supa import crypto
from joblens.supa.push import push_once
from joblens.supa.remote import Remote

log = logging.getLogger("joblens.supa.worker")

HEARTBEAT_INTERVAL_S = 6 * 3600.0  # 6 hours = 21,600 seconds
MIN_BACKOFF_S = 5.0
MAX_BACKOFF_S = 300.0  # 5 minutes


def calc_backoff(consecutive_errors: int) -> float:
    """Calculate exponential backoff: 5s, 10s, 20s, ..., capped at 300s (5 min)."""
    if consecutive_errors <= 0:
        return MIN_BACKOFF_S
    return min(MAX_BACKOFF_S, MIN_BACKOFF_S * (2 ** (consecutive_errors - 1)))


def get_sync_state(conn: sqlite3.Connection, key: str) -> str | None:
    """Read a key from the sync_state table."""
    try:
        cur = conn.cursor()
        cur.execute("SELECT v FROM sync_state WHERE k = ?;", (key,))
        row = cur.fetchone()
        return str(row[0]) if row and row[0] is not None else None
    except sqlite3.OperationalError:
        return None


def update_sync_state(conn: sqlite3.Connection, updates: dict[str, str]) -> None:
    """Insert or update multiple keys in sync_state."""
    try:
        cur = conn.cursor()
        for k, v in updates.items():
            cur.execute(
                """
                INSERT INTO sync_state (k, v) VALUES (?, ?)
                ON CONFLICT(k) DO UPDATE SET v = excluded.v;
                """,
                (k, v),
            )
        conn.commit()
    except sqlite3.OperationalError:
        pass


def run(
    settings: Settings,
    stop: threading.Event,
    remote_factory: Callable[[], Remote] | None = None,
    *,
    batch: int = 200,
    time_fn: Callable[[], float] = time.monotonic,
) -> int:
    """Run the Supabase sync worker loop until stop is set.

    Returns 0 on clean exit, or 2 if refused to start.
    """
    box = crypto.box(settings)
    if box is None:
        log.error("sync worker refused: missing or invalid JOBLENS_SECRET_KEY")
        return 2

    dsn: str | None = None
    if remote_factory is None:
        env_creds = supa_config.settings_env(settings)
        dsn = supa_config.sync_dsn(env_creds)
        if dsn is None:
            log.error("sync worker refused: missing Supabase sync DSN")
            return 2

    conn = connect(settings.db_path)
    migrate(conn)

    remote: Remote
    if remote_factory is not None:
        remote = remote_factory()
    else:
        assert dsn is not None
        from joblens.supa.pg import PgRemote

        remote = PgRemote(dsn)

    consecutive_val = get_sync_state(conn, "consecutive_errors")
    consecutive_errors = int(consecutive_val) if consecutive_val and consecutive_val.isdigit() else 0
    last_heartbeat = float("-inf")

    log.info("sync worker started")
    try:
        while not stop.is_set():
            now = time_fn()
            try:
                # 1. Heartbeat check (every 6 hours)
                if now - last_heartbeat >= HEARTBEAT_INTERVAL_S:
                    remote.heartbeat()
                    last_heartbeat = now

                # 2. Push batch
                res = push_once(conn, remote, box, batch=batch)

                # 3. Success state update
                consecutive_errors = 0
                update_sync_state(
                    conn,
                    {
                        "last_ok_at": datetime.now(UTC).isoformat(),
                        "consecutive_errors": "0",
                    },
                )

                # 4. Sleep interval: 3s if pending > 0, else 15s
                sleep_s = 3.0 if res.get("pending", 0) > 0 else 15.0
                if stop.wait(sleep_s):
                    break

            except Exception as exc:
                consecutive_errors += 1
                err_class = type(exc).__name__
                log.warning(
                    "sync push failed (attempt %d): %s",
                    consecutive_errors,
                    err_class,
                )
                update_sync_state(
                    conn,
                    {
                        "last_error_at": datetime.now(UTC).isoformat(),
                        "last_error": err_class,
                        "consecutive_errors": str(consecutive_errors),
                    },
                )
                backoff_s = calc_backoff(consecutive_errors)
                if stop.wait(backoff_s):
                    break
    finally:
        conn.close()
        close_fn = getattr(remote, "close", None)
        if callable(close_fn):
            close_fn()
        log.info("sync worker stopped")

    return 0
