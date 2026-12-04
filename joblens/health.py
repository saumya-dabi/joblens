"""/healthz data that never queues behind other requests (QA-05).

The probe used to run `SELECT COUNT(*) FROM jobs WHERE closed_at IS NULL` (~900k rows) on the app's shared sqlite
connection on every hit. Behind that one connection it waited for whatever another request thread was doing on it
(a write in its 30 s busy wait behind ingest, a slow read), and under memory pressure the full count itself was slow.
Now each probe runs one tiny query (the schema version) on a read-only connection of its own and the open-job count
is cached for `count_ttl_s`. Only one probe refreshes at a time; the others answer from the cache.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from joblens.catalog.backend import catalog_enabled, get_backend
from joblens.config import Settings
from joblens.db import connect_readonly

COUNT_TTL_S = 60.0
# A probe that finds another probe mid-refresh answers from the cache while the cache is younger than this; past it
# the probe waits (up to LOCK_WAIT_S) so a database that stopped answering shows up as a failing /healthz.
STALE_OK_S = 300.0
LOCK_WAIT_S = 10.0


# /healthz `supa.enabled` needs a worker success (sync_state.last_ok_at) younger than this.
ENABLED_WINDOW_S = 30 * 60


def _is_recent(iso_ts: str | None, window_s: float) -> bool:
    """True when `iso_ts` (the worker's isoformat, or ...Z) lies within the last `window_s` seconds."""
    if not iso_ts:
        return False
    try:
        ts = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
    except ValueError:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return (datetime.now(UTC) - ts).total_seconds() <= window_s


class HealthUnavailable(RuntimeError):
    """The database did not answer the probe in time."""


@dataclass
class HealthSnapshot:
    schema: int
    open_jobs: int
    counted_at: float  # time.monotonic() of the open-job count
    supa: dict[str, Any] = field(default_factory=dict)


class HealthProbe:
    def __init__(
        self,
        db_path: Path | str,
        shared: sqlite3.Connection | None = None,
        *,
        count_ttl_s: float = COUNT_TTL_S,
        stale_ok_s: float = STALE_OK_S,
        lock_wait_s: float = LOCK_WAIT_S,
        settings: Settings | None = None,
    ) -> None:
        self.db_path = str(db_path)
        self._shared = shared  # only used for ":memory:" databases, which another connection can't open
        self.count_ttl_s = count_ttl_s
        self.stale_ok_s = stale_ok_s
        self.lock_wait_s = lock_wait_s
        self.settings = settings
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._snap: HealthSnapshot | None = None

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            if self.db_path == ":memory:" and self._shared is not None:
                self._conn = self._shared
            else:
                self._conn = connect_readonly(self.db_path)
        return self._conn

    def _check_supa(self, conn: sqlite3.Connection) -> dict[str, Any]:
        from joblens.config import get_settings
        from joblens.supa import config as supa_config
        from joblens.supa import crypto

        settings = self.settings or get_settings()
        box = crypto.box(settings)
        env_creds = supa_config.settings_env(settings)
        dsn = supa_config.sync_dsn(env_creds)
        configured = box is not None and dsn is not None

        pending = 0
        oldest_age_s: int | None = None
        last_ok_at: str | None = None

        try:
            cur = conn.cursor()
            cur.execute("SELECT count(*) FROM sync_outbox;")
            row = cur.fetchone()
            if row:
                pending = int(row[0])

            if pending > 0:
                cur.execute("SELECT queued_at FROM sync_outbox ORDER BY id ASC LIMIT 1;")
                q_row = cur.fetchone()
                if q_row and q_row[0]:
                    try:
                        q_str = str(q_row[0]).replace("Z", "+00:00")
                        q_dt = datetime.fromisoformat(q_str)
                        oldest_age_s = max(0, int((datetime.now(UTC) - q_dt).total_seconds()))
                    except Exception:
                        pass

            cur.execute("SELECT v FROM sync_state WHERE k = 'last_ok_at';")
            s_row = cur.fetchone()
            if s_row and s_row[0]:
                last_ok_at = str(s_row[0])
        except sqlite3.OperationalError:
            pass

        dead = (
            0  # ops that failed DEAD_AFTER times while Supabase was reachable (audit SA-6), see `sync_dead`
        )
        try:
            d_row = conn.execute("SELECT count(*) FROM sync_dead;").fetchone()
            dead = int(d_row[0]) if d_row else 0
        except sqlite3.OperationalError:
            pass

        conflicts = 0  # identity pushes the remote bound to another user (audit SA-9), see `sync_conflicts`
        try:
            c_row = conn.execute("SELECT count(*) FROM sync_conflicts;").fetchone()
            conflicts = int(c_row[0]) if c_row else 0
        except sqlite3.OperationalError:
            pass

        # `enabled` means "sync is actually running" (audit SA-12), not "the env vars are present": the worker is
        # configured and reported success within ENABLED_WINDOW_S. `configured`/`restore` carry the other two facts.
        return {
            "enabled": configured and _is_recent(last_ok_at, ENABLED_WINDOW_S),
            "configured": configured,
            "restore": bool(settings.supa_restore),
            "pending": pending,
            "oldest_age_s": oldest_age_s,
            "last_ok_at": last_ok_at,
            "dead": dead,
            "conflicts": conflicts,
        }

    def check(self) -> HealthSnapshot:
        snap = self._snap
        if not self._lock.acquire(blocking=False):
            # Another probe is querying right now: answer from its last result instead of queueing behind it.
            if snap is not None and time.monotonic() - snap.counted_at < self.stale_ok_s:
                return snap
            if not self._lock.acquire(timeout=self.lock_wait_s):
                raise HealthUnavailable("database probe timed out")
        try:
            conn = self._connection()
            row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
            schema = int(row[0])
            supa = self._check_supa(conn)
            snap = self._snap
            if snap is None or time.monotonic() - snap.counted_at >= self.count_ttl_s:
                n = (
                    get_backend().n_jobs()  # catalog mode: the served catalog's size (DR-033)
                    if catalog_enabled()
                    else conn.execute("SELECT COUNT(*) FROM jobs WHERE closed_at IS NULL").fetchone()[0]
                )
                snap = HealthSnapshot(schema=schema, open_jobs=int(n), counted_at=time.monotonic(), supa=supa)
            else:
                snap = HealthSnapshot(
                    schema=schema, open_jobs=snap.open_jobs, counted_at=snap.counted_at, supa=supa
                )
            self._snap = snap
            return snap
        except sqlite3.Error:
            self.close()  # reopen next time (the file may have been replaced)
            raise
        finally:
            self._lock.release()

    def supa_enabled(self) -> bool:
        """/healthz's `supa.enabled` alone (sync configured AND a worker success within ENABLED_WINDOW_S), for the
        privacy/account copy. sqlite only, never a network call; a busy probe answers from its last snapshot."""
        if not self._lock.acquire(timeout=self.lock_wait_s):
            snap = self._snap
            return bool(snap and snap.supa.get("enabled"))
        try:
            return bool(self._check_supa(self._connection())["enabled"])
        except sqlite3.Error:
            self.close()
            return False
        finally:
            self._lock.release()

    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None and conn is not self._shared:
            conn.close()
