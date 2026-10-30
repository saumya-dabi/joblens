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
from dataclasses import dataclass
from pathlib import Path

from joblens.db import connect_readonly

COUNT_TTL_S = 60.0
# A probe that finds another probe mid-refresh answers from the cache while the cache is younger than this; past it
# the probe waits (up to LOCK_WAIT_S) so a database that stopped answering shows up as a failing /healthz.
STALE_OK_S = 300.0
LOCK_WAIT_S = 10.0


class HealthUnavailable(RuntimeError):
    """The database did not answer the probe in time."""


@dataclass
class HealthSnapshot:
    schema: int
    open_jobs: int
    counted_at: float  # time.monotonic() of the open-job count


class HealthProbe:
    def __init__(
        self,
        db_path: Path | str,
        shared: sqlite3.Connection | None = None,
        *,
        count_ttl_s: float = COUNT_TTL_S,
        stale_ok_s: float = STALE_OK_S,
        lock_wait_s: float = LOCK_WAIT_S,
    ) -> None:
        self.db_path = str(db_path)
        self._shared = shared  # only used for ":memory:" databases, which another connection can't open
        self.count_ttl_s = count_ttl_s
        self.stale_ok_s = stale_ok_s
        self.lock_wait_s = lock_wait_s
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
            snap = self._snap
            if snap is None or time.monotonic() - snap.counted_at >= self.count_ttl_s:
                n = conn.execute("SELECT COUNT(*) FROM jobs WHERE closed_at IS NULL").fetchone()[0]
                snap = HealthSnapshot(schema=schema, open_jobs=int(n), counted_at=time.monotonic())
            else:
                snap = HealthSnapshot(schema=schema, open_jobs=snap.open_jobs, counted_at=snap.counted_at)
            self._snap = snap
            return snap
        except sqlite3.Error:
            self.close()  # reopen next time (the file may have been replaced)
            raise
        finally:
            self._lock.release()

    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None and conn is not self._shared:
            conn.close()
