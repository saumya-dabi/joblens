"""Background worker that continuously pushes sync_outbox to Supabase (Plan A Task A8).

- Refuses to start (logs error and returns EXIT_REFUSED = 2) when crypto box or sync DSN is missing, when
  JOBLENS_SECRET_KEY does not open the Supabase key canary (AF3, audit SA-3: a wrong or rotated key must never push),
  and when there is no canary yet: only `joblens supa migrate` writes it, after checking the key against the data
  already in Supabase (AF3 fix round 1). The worker never writes it. The canary is checked before the first heartbeat
  or push; while Supabase is unreachable that check backs off like a push error and is retried, it is not a
  refusal. A refusal is not fixed by a restart: the systemd unit has `RestartPreventExitStatus=2`.
- Loops push_once every 3 seconds while pending > 0, else sleeps 15 seconds.
- Exponential backoff on error from 5 seconds up to 5 minutes (300 seconds): a push that raised (Supabase
  unreachable), and also a pass in which any op failed while Supabase was reachable, so the 5 attempts that
  dead-letter a row are spread over minutes (review AF2 Important 2).
- Heartbeat every 6 hours to keep Supabase project active, in its own try with its own schedule (retry after 5 min on
  failure); a failing heartbeat never stops the push (audit SA-10).
- State in SQLite table sync_state (class names only, never messages):
  - last_ok_at: the last real remote round trip that succeeded (rows committed, or a heartbeat); idle loops with an
    empty outbox make no remote call and leave it alone (audit SA-14). /healthz `supa.enabled` keys on it.
  - last_error_at / last_error / consecutive_errors: push failures (consecutive_errors drives the backoff).
  - last_heartbeat_at / last_heartbeat_error_at / last_heartbeat_error: the heartbeat on its own.
  - worker_seen_at: written every loop (liveness; `joblens supa backfill --reset` refuses while it is fresh).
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
from joblens.supa.canary import NO_CANARY, KeyMismatch, check_key
from joblens.supa.push import push_once
from joblens.supa.remote import Remote

log = logging.getLogger("joblens.supa.worker")

HEARTBEAT_INTERVAL_S = 6 * 3600.0  # 6 hours = 21,600 seconds
HEARTBEAT_RETRY_S = 300.0  # a failed heartbeat is retried after 5 minutes, not on every loop
MIN_BACKOFF_S = 5.0
MAX_BACKOFF_S = 300.0  # 5 minutes
EXIT_REFUSED = (
    2  # a config refusal (key, DSN, canary): systemd RestartPreventExitStatus=2, a restart cannot fix it
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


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
        return EXIT_REFUSED

    dsn: str | None = None
    if remote_factory is None:
        env_creds = supa_config.settings_env(settings)
        dsn = supa_config.sync_dsn(env_creds)
        if dsn is None:
            log.error("sync worker refused: missing Supabase sync DSN")
            return EXIT_REFUSED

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
    next_heartbeat = float("-inf")  # due at once on start
    key_checked = False

    log.info("sync worker started")
    try:
        while not stop.is_set():
            now = time_fn()
            # Liveness, written every loop whatever the remote does: `supa backfill --reset` refuses while it is fresh.
            state: dict[str, str] = {"worker_seen_at": _now_iso()}

            # 0. The key canary (AF3, audit SA-3), once, before anything reaches the remote. Read-only: only
            # `joblens supa migrate` writes it (AF3 fix round 1), so a wrong-key host can never define the key.
            if not key_checked:
                try:
                    canary_state = check_key(remote, box)
                except KeyMismatch:
                    log.error(
                        "sync worker refused: JOBLENS_SECRET_KEY does not match the Supabase key canary"
                    )
                    state.update({"last_error_at": _now_iso(), "last_error": "KeyMismatch"})
                    update_sync_state(conn, state)
                    return EXIT_REFUSED
                except Exception as exc:  # Supabase unreachable (or not migrated): back off and check again
                    consecutive_errors += 1
                    log.warning(
                        "sync key check failed (attempt %d): %s", consecutive_errors, type(exc).__name__
                    )
                    state.update(
                        {
                            "last_error_at": _now_iso(),
                            "last_error": type(exc).__name__,
                            "consecutive_errors": str(consecutive_errors),
                        }
                    )
                    update_sync_state(conn, state)
                    if stop.wait(calc_backoff(consecutive_errors)):
                        break
                    continue
                if canary_state == "absent":
                    log.error("sync worker refused: %s", NO_CANARY)
                    state.update({"last_error_at": _now_iso(), "last_error": "NoKeyCanary"})
                    update_sync_state(conn, state)
                    return EXIT_REFUSED
                key_checked = True
                log.info("sync key canary %s", canary_state)

            # 1. Heartbeat: its own try and its own schedule (audit SA-10). A failure never skips the push below.
            if now >= next_heartbeat:
                try:
                    remote.heartbeat()
                except Exception as exc:
                    next_heartbeat = now + HEARTBEAT_RETRY_S
                    log.warning("sync heartbeat failed: %s", type(exc).__name__)
                    state.update(
                        {"last_heartbeat_error_at": _now_iso(), "last_heartbeat_error": type(exc).__name__}
                    )
                else:
                    next_heartbeat = now + HEARTBEAT_INTERVAL_S
                    state.update({"last_heartbeat_at": _now_iso(), "last_ok_at": _now_iso()})

            # 2. Push batch
            try:
                res = push_once(conn, remote, box, batch=batch)
            except Exception as exc:
                consecutive_errors += 1
                err_class = type(exc).__name__
                log.warning(
                    "sync push failed (attempt %d): %s",
                    consecutive_errors,
                    err_class,
                )
                state.update(
                    {
                        "last_error_at": _now_iso(),
                        "last_error": err_class,
                        "consecutive_errors": str(consecutive_errors),
                    }
                )
                update_sync_state(conn, state)
                if stop.wait(calc_backoff(consecutive_errors)):
                    break
                continue

            # 3. The remote answered. last_ok_at only moves on a real remote round trip that succeeded (audit SA-14):
            # rows committed here, or the heartbeat above. An idle loop (empty outbox: no remote call) proves nothing.
            if res.get("committed", 0) > 0:
                state["last_ok_at"] = _now_iso()
            if res.get("failed", 0) > 0:
                # Ops failed with Supabase reachable (counted toward sync_dead by push_once). Back off on the push-error
                # schedule so a systemic error (schema drift, lost grant) spends DEAD_AFTER attempts over minutes, not
                # 5 loops of 3 s (review AF2 Important 2): at most one counted attempt per backoff step.
                consecutive_errors += 1
                state.update(
                    {
                        "last_error_at": _now_iso(),
                        "last_error": "SyncOpFailed",
                        "consecutive_errors": str(consecutive_errors),
                    }
                )
                update_sync_state(conn, state)
                if stop.wait(calc_backoff(consecutive_errors)):
                    break
                continue
            consecutive_errors = 0
            state["consecutive_errors"] = "0"
            update_sync_state(conn, state)

            # 4. Sleep interval: 3s if pending > 0, else 15s
            sleep_s = 3.0 if res.get("pending", 0) > 0 else 15.0
            if stop.wait(sleep_s):
                break
    finally:
        conn.close()
        close_fn = getattr(remote, "close", None)
        if callable(close_fn):
            close_fn()
        log.info("sync worker stopped")

    return 0
