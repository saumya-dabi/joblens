"""SQLite access: WAL mode, foreign keys, FTS5, and an ordered SQL-file migration runner."""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from urllib.parse import quote

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


# Python's sqlite3 caches prepared statements per connection, keyed by SQL text. The API shares ONE connection across
# Starlette's request threads (check_same_thread=False): two threads running the same SQL got the same cached
# statement, and one re-bound or reset it while the other was stepping it -> `InterfaceError: bad parameter or other
# API misuse` (5 job pages 500'd during the 2026-11-04 launch burst), IndexError, or a row meant for the other request.
# With the cache off every execute() prepares its own statement. Cost: one prepare per query, a few microseconds.
NO_STATEMENT_CACHE = 0


class LockedCursor(sqlite3.Cursor):
    """Each statement and each row fetch holds the connection's lock (see LockedConnection)."""

    def execute(self, sql, parameters=(), /):  # type: ignore[override]
        with self.connection.lock:
            return super().execute(sql, parameters)

    def executemany(self, sql, seq_of_parameters, /):  # type: ignore[override]
        with self.connection.lock:
            return super().executemany(sql, seq_of_parameters)

    def executescript(self, sql_script, /):  # type: ignore[override]
        with self.connection.lock:
            return super().executescript(sql_script)

    def fetchone(self):  # type: ignore[override]
        with self.connection.lock:
            return super().fetchone()

    def fetchmany(self, size=None):  # type: ignore[override]
        with self.connection.lock:
            return super().fetchmany() if size is None else super().fetchmany(size)

    def fetchall(self):  # type: ignore[override]
        with self.connection.lock:
            return super().fetchall()

    def __next__(self):
        with self.connection.lock:
            return super().__next__()


class LockedConnection(sqlite3.Connection):
    """A connection that request threads can share. The API keeps ONE writable connection (`app.state.db`) for every
    request thread, and a transaction is connection state, not thread state: one thread's BEGIN ... COMMIT took in
    any other thread's statements made meanwhile. Two transactions interleaved ("cannot start a transaction within a
    transaction"), and a plain write by request B (an un-save, a trial counter) joined request A's open transaction
    and was rolled back with it after B had answered 200 (reviews F1/R1, 2026-11-05).

    One re-entrant lock per connection covers every statement, every row fetch and every transaction() as a whole, so
    another thread waits for the open transaction to end (and never reads its uncommitted rows). It lives on the
    connection, so a closed connection is freed with its lock. Every call site is covered with no change: execute(),
    executemany(), executescript() and cursor() all hand out a LockedCursor. Different connections (another process,
    a connection of their own) still coordinate through SQLite's file lock and busy timeout, as before. Only connect()
    uses it: a read-only connection never holds writes another request could join."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.lock = threading.RLock()

    def cursor(self, factory=LockedCursor):  # type: ignore[override]
        return super().cursor(factory)

    # The C Connection.execute*/executescript build a plain cursor internally and bypass cursor() and the cursor
    # overrides, so the shortcuts run through a LockedCursor explicitly (same result: a new cursor, executed).
    def execute(self, sql, parameters=(), /):  # type: ignore[override]
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql, seq_of_parameters, /):  # type: ignore[override]
        return self.cursor().executemany(sql, seq_of_parameters)

    def executescript(self, sql_script, /):  # type: ignore[override]
        return self.cursor().executescript(sql_script)


def _db_target(db_path: Path | str) -> str:
    """The database target as a string; restores the '//' pathlib folds out of a URL ('libsql:/host' from
    Settings.db_path, a Path) so JOBLENS_DB_PATH=libsql://... works unchanged."""
    s = str(db_path)
    for scheme in ("libsql:/", "https:/", "http:/", "wss:/", "ws:/"):
        if s.startswith(scheme) and not s.startswith(scheme + "/"):
            return scheme + "/" + s[len(scheme) :]
    return s


def use_libsql(db_path: Path | str) -> bool:
    """True when this database goes through the libSQL client (DR-033): a Turso URL, or JOBLENS_DB_DRIVER=libsql."""
    from joblens import dbx

    return dbx.is_remote(_db_target(db_path)) or os.environ.get("JOBLENS_DB_DRIVER", "").lower() == "libsql"


def _connect_libsql(db_path: Path | str) -> sqlite3.Connection:
    from joblens import dbx

    target = _db_target(db_path)
    if not dbx.is_remote(target) and target != ":memory:":
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    conn = dbx.connect(target)
    conn.execute("PRAGMA foreign_keys=ON")
    return conn  # type: ignore[return-value]


def connect(db_path: Path | str) -> sqlite3.Connection:
    if use_libsql(db_path):
        return _connect_libsql(db_path)
    path = Path(db_path)
    if str(db_path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(db_path),
        timeout=30,
        isolation_level=None,
        check_same_thread=False,
        cached_statements=NO_STATEMENT_CACHE,
        factory=LockedConnection,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


READ_BUSY_TIMEOUT_MS = 5000


def connect_readonly(db_path: Path | str, busy_timeout_ms: int = READ_BUSY_TIMEOUT_MS) -> sqlite3.Connection:
    """A read-only connection of its own for request-path reads (QA-05).

    The app's shared connection (`app.state.db`) is one sqlite3 handle for every request thread: SQLite holds its
    mutex for each statement, including the busy-handler wait of a write blocked behind ingest's write lock (up to
    30 s), so any reader on it queues behind that write. A separate WAL reader never waits for writers, and the
    short busy timeout bounds the rare reader waits (WAL recovery) instead of stacking 30 s waits."""
    if use_libsql(db_path):
        return _connect_libsql(db_path)
    conn = sqlite3.connect(
        f"file:{quote(str(Path(db_path).resolve()))}?mode=ro",
        uri=True,
        timeout=busy_timeout_ms / 1000,
        isolation_level=None,
        check_same_thread=False,
        cached_statements=NO_STATEMENT_CACHE,  # shared across request threads, as connect()
    )
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """BEGIN IMMEDIATE ... COMMIT (ROLLBACK on any exception). On a LockedConnection (every connect()) the block holds
    the connection's lock throughout, so no other thread's statement lands inside it; the lock is re-entrant, so the
    block's own statements and helpers on this thread run freely. Keep network calls and waits on other threads out of
    the block: everything else on this connection waits for it."""
    lock = getattr(conn, "lock", None)
    with lock if lock is not None else nullcontext():
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")


def available_migrations() -> list[tuple[int, str, Path]]:
    out = []
    for f in sorted(MIGRATIONS_DIR.glob("*.sql")):
        num, _, name = f.stem.partition("_")
        out.append((int(num), name, f))
    return out


def current_version(conn: sqlite3.Connection) -> int:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY, name TEXT NOT NULL,"
        " applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')))"
    )
    row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
    return int(row[0])


def pending_migrations(db_path: Path | str) -> tuple[int, list[int]]:
    """(current version, versions not yet applied) without writing anything: no database file is created, no
    schema_migrations table, no WAL checkpoint (read-only connection). `joblens migrate --dry-run` (the deploy's
    backup decision) uses it."""
    available = [num for num, _, _ in available_migrations()]
    if use_libsql(db_path):
        # A remote database (DR-033) is not a file: Path(url).exists() is False, which used to report version 0
        # with every migration pending. Only SELECTs run on this connection.
        conn = _connect_libsql(db_path)
    else:
        path = Path(db_path)
        if not path.exists():
            return 0, available
        conn = connect_readonly(path)
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        done = (
            {int(r[0]) for r in conn.execute("SELECT version FROM schema_migrations")} if has_table else set()
        )
    finally:
        conn.close()
    return max(done, default=0), [num for num in available if num not in done]


def migrate(conn: sqlite3.Connection) -> list[int]:
    """Apply every migration newer than the current version, each in its own transaction. Safe when several
    processes start at once: the version is re-read after taking the write lock."""
    applied = []
    current_version(conn)  # ensures schema_migrations exists
    for num, name, path in available_migrations():
        conn.execute("BEGIN IMMEDIATE")
        try:
            done = conn.execute("SELECT 1 FROM schema_migrations WHERE version = ?", (num,)).fetchone()
            if not done:
                for statement in _split_sql(path.read_text(encoding="utf-8")):
                    conn.execute(statement)
                conn.execute("INSERT INTO schema_migrations(version, name) VALUES (?, ?)", (num, name))
                applied.append(num)
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    return applied


def _split_sql(sql: str) -> list[str]:
    """Split on ';' at statement ends, keeping CREATE TRIGGER ... BEGIN ... END; blocks whole."""
    statements, buf = [], []
    for line in sql.splitlines():
        stripped = line.strip()
        if not buf and (not stripped or stripped.startswith("--")):
            continue
        buf.append(line)
        candidate = "\n".join(buf).strip()
        if candidate.endswith(";") and sqlite3.complete_statement(candidate):
            statements.append(candidate)
            buf = []
    tail = "\n".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements
