"""SQLite access: WAL mode, foreign keys, FTS5, and an ordered SQL-file migration runner."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def connect(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    if str(db_path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30, isolation_level=None, check_same_thread=False)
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
    conn = sqlite3.connect(
        f"file:{quote(str(Path(db_path).resolve()))}?mode=ro",
        uri=True,
        timeout=busy_timeout_ms / 1000,
        isolation_level=None,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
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
