"""libSQL (Turso) behind the sqlite3 connection surface the app uses (DR-033).

The app talks to one `sqlite3.Connection`-shaped object everywhere (`joblens.db.connect`). On Vercel there is no
disk that outlives a request, so the user layer lives in a Turso database; this module wraps the `libsql` client so
the existing SQL and migrations run unchanged. What it adds over the raw client:

- rows behave like `sqlite3.Row` (index, column name, `keys()`, `dict(row)`), whatever `row_factory` says;
- named parameters (`:name`, `@name`, `$name`) are rewritten to `?` in order, outside quotes and comments;
- libsql's ValueError/RuntimeError are re-raised as the matching `sqlite3` error class, so `except
  sqlite3.IntegrityError` and friends keep working;
- one re-entrant lock per connection, the same contract as `joblens.db.LockedConnection` (`transaction()` holds it).

Connect with `connect(target)`: a `libsql://` or `https://` URL goes to the remote database (token from
JOBLENS_DB_AUTH_TOKEN), anything else is a local file through the same client (used by tests).
"""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
import threading
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any

import libsql

REMOTE_PREFIXES = ("libsql://", "https://", "http://", "wss://", "ws://")


def is_remote(target: object) -> bool:
    return isinstance(target, str) and target.startswith(REMOTE_PREFIXES)


class Row:
    """sqlite3.Row look-alike: row[0], row["col"], keys(), len, iteration, dict(row)."""

    __slots__ = ("_index", "_values")

    def __init__(self, index: dict[str, int], values: Sequence[Any]) -> None:
        self._index = index
        self._values = tuple(values)

    def __getitem__(self, key: int | str | slice) -> Any:
        if isinstance(key, str):
            try:
                return self._values[self._index[key]]
            except KeyError:
                lowered = {k.lower(): v for k, v in self._index.items()}
                if key.lower() in lowered:
                    return self._values[lowered[key.lower()]]
                raise IndexError(f"No item with that key: {key}") from None
        return self._values[key]

    def keys(self) -> list[str]:
        return list(self._index)

    def __len__(self) -> int:
        return len(self._values)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Row):
            return self._values == other._values and self.keys() == other.keys()
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._values)

    def __repr__(self) -> str:
        return f"<Row {dict(zip(self._index, self._values, strict=False))!r}>"


# ---------------------------------------------------------------------------------------------- parameters

_NAMED = re.compile(
    r"""('(?:[^']|'')*'|"(?:[^"]|"")*"|--[^\n]*|/\*.*?\*/)|([:@$])([A-Za-z_][A-Za-z0-9_]*)""", re.S
)


def _rewrite_named(sql: str, params: Mapping[str, Any]) -> tuple[str, list[Any]]:
    out: list[Any] = []

    def sub(m: re.Match[str]) -> str:
        if m.group(1) is not None:  # string literal or comment: keep as is
            return m.group(1)
        name = m.group(3)
        if name not in params:
            raise sqlite3.ProgrammingError(f"You did not supply a value for binding parameter :{name}.")
        out.append(params[name])
        return "?"

    return _NAMED.sub(sub, sql), out


def _prepare(sql: str, params: Any) -> tuple[str, tuple[Any, ...]]:
    if params is None:
        return sql, ()
    if isinstance(params, Mapping):
        new_sql, values = _rewrite_named(sql, params)
        return new_sql, tuple(values)
    return sql, tuple(params)


# ---------------------------------------------------------------------------------------------- errors

_INTEGRITY = ("constraint failed", "constraint violation", "not null constraint", "foreign key")
_OPERATIONAL = (
    "no such",
    "syntax error",
    "locked",
    "busy",
    "already exists",
    "no transaction",
    "within a transaction",
    "cannot ",
    "unrecognized token",
    "incomplete input",
    "has no column",
    "interrupted",
    "readonly",
    "attempt to write",
)


def _translate(exc: Exception) -> sqlite3.Error:
    msg = str(exc)
    low = msg.lower()
    if isinstance(exc, sqlite3.Error):
        return exc
    if any(s in low for s in _INTEGRITY):
        err: sqlite3.Error = sqlite3.IntegrityError(msg)
    elif "expected a list or tuple" in low or "incorrect number of bindings" in low:
        err = sqlite3.ProgrammingError(msg)
    elif any(s in low for s in _OPERATIONAL):
        err = sqlite3.OperationalError(msg)
    else:
        err = sqlite3.DatabaseError(msg)
    return err


_PASSTHROUGH = (sqlite3.Error, KeyboardInterrupt, SystemExit, MemoryError)


def _call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except _PASSTHROUGH:
        raise
    except Exception as e:  # libsql surfaces SQLite errors as ValueError / RuntimeError / its own Error
        raise _translate(e) from e


# ---------------------------------------------------------------------------------------------- cursor


class Cursor:
    def __init__(self, conn: Connection) -> None:
        self.connection = conn
        self._cur = conn._raw.cursor()
        self._index: dict[str, int] = {}
        self._rowcount = -1
        self.arraysize = 1
        self.row_factory = conn.row_factory

    # results
    def _wrap(self, row: Any) -> Any:
        if row is None:
            return None
        if self.connection.row_factory is None:
            return tuple(row)
        return Row(self._index, row)

    def _set_index(self) -> None:
        desc = self._cur.description
        self._index = {d[0]: i for i, d in enumerate(desc)} if desc else {}

    @property
    def description(self) -> Any:
        return self._cur.description

    @property
    def lastrowid(self) -> int | None:
        return self._cur.lastrowid

    @property
    def rowcount(self) -> int:
        """sqlite3 semantics: rows changed by the last INSERT/UPDATE/DELETE/REPLACE (triggers excluded, summed over
        executemany), -1 otherwise. libsql's own rowcount drifts (cumulative, stale after SELECT), so it is not used."""
        return self._rowcount

    def _changes(self) -> int:
        row = self.connection._raw.execute("SELECT changes()").fetchone()
        return int(row[0]) if row else 0

    def execute(self, sql: str, params: Any = ()) -> Cursor:
        sql2, values = _prepare(sql, params)
        with self.connection.lock:
            self.connection._trace(sql)
            _call(self._cur.execute, sql2, values)
            self._rowcount = self._changes() if _is_dml(sql2) else -1
        self._set_index()
        return self

    def executemany(self, sql: str, seq: Iterable[Any]) -> Cursor:
        dml = _is_dml(sql)
        total = 0
        with self.connection.lock:
            for p in seq:
                sql2, values = _prepare(sql, p)
                self.connection._trace(sql)
                _call(self._cur.execute, sql2, values)
                if dml:
                    total += self._changes()
            self._rowcount = total if dml else -1
        self._set_index()
        return self

    def executescript(self, script: str) -> Cursor:
        with self.connection.lock:
            self.connection._trace(script)
            _call(self._cur.executescript, script)
        self._index = {}
        self._rowcount = -1
        return self

    def fetchone(self) -> Any:
        with self.connection.lock:
            return self._wrap(_call(self._cur.fetchone))

    def fetchmany(self, size: int | None = None) -> list[Any]:
        with self.connection.lock:
            rows = _call(self._cur.fetchmany, size or self.arraysize) or []
        return [self._wrap(r) for r in rows]

    def fetchall(self) -> list[Any]:
        with self.connection.lock:
            rows = _call(self._cur.fetchall) or []  # libsql returns None after a statement without rows
        return [self._wrap(r) for r in rows]

    def __iter__(self) -> Iterator[Any]:
        return iter(self.fetchall())

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._cur.close()

    def __enter__(self) -> Cursor:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


# ---------------------------------------------------------------------------------------------- connection


class Connection:
    """The subset of sqlite3.Connection the app uses, over one libsql connection."""

    def __init__(self, raw: Any, target: str) -> None:
        self._raw = raw
        self.target = target
        self.lock = threading.RLock()
        self.row_factory: Any = sqlite3.Row
        self.isolation_level = None
        self.remote = is_remote(target)
        self._closed = False
        self._trace_cb: Any = None

    def set_trace_callback(self, callback: Any) -> None:
        """sqlite3's statement trace: the callback gets each statement's SQL text (unexpanded) before it runs."""
        self._trace_cb = callback

    def _trace(self, sql: str) -> None:
        if self._trace_cb is not None:
            self._trace_cb(sql)

    def cursor(self) -> Cursor:
        return Cursor(self)

    def execute(self, sql: str, params: Any = ()) -> Cursor:
        if self.remote and _is_local_only_pragma(sql):
            return Cursor(self)
        return self.cursor().execute(sql, params)

    def executemany(self, sql: str, seq: Iterable[Any]) -> Cursor:
        return self.cursor().executemany(sql, seq)

    def executescript(self, script: str) -> Cursor:
        return self.cursor().executescript(script)

    def commit(self) -> None:
        with self.lock:
            if self.in_transaction:
                _call(self._raw.commit)

    def rollback(self) -> None:
        with self.lock:
            if self.in_transaction:
                _call(self._raw.rollback)

    @property
    def total_changes(self) -> int:
        with self.lock:
            row = _call(self._raw.execute, "SELECT total_changes()").fetchone()
        return int(row[0]) if row else 0

    @property
    def in_transaction(self) -> bool:
        return bool(self._raw.in_transaction)

    def interrupt(self) -> None:  # no statement interruption over the wire; callers treat it as best effort
        return None

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            with contextlib.suppress(Exception):
                self._raw.close()

    def __enter__(self) -> Connection:
        return self

    def __exit__(self, exc_type: object, *rest: object) -> bool:
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False


_DML = re.compile(r"^\s*(?:--[^\n]*\n\s*|/\*.*?\*/\s*)*(INSERT|UPDATE|DELETE|REPLACE|WITH)\b", re.I | re.S)


def _is_dml(sql: str) -> bool:
    m = _DML.match(sql)
    if not m:
        return False
    if m.group(1).upper() != "WITH":
        return True
    return bool(re.search(r"\b(INSERT|UPDATE|DELETE|REPLACE)\b", sql, re.I)) and not re.search(
        r"\)\s*SELECT\b", sql, re.I
    )


_LOCAL_PRAGMAS = re.compile(
    r"^\s*PRAGMA\s+(journal_mode|synchronous|busy_timeout|wal_checkpoint|mmap_size|cache_size)\b", re.I
)


def _is_local_only_pragma(sql: str) -> bool:
    return bool(_LOCAL_PRAGMAS.match(sql))


def connect(target: str, auth_token: str | None = None) -> Connection:
    """A Connection to a Turso database (URL) or a local file, through the libsql client."""
    if is_remote(target):
        token = auth_token or os.environ.get("JOBLENS_DB_AUTH_TOKEN") or ""
        raw = _call(libsql.connect, target, isolation_level=None, auth_token=token)
    else:
        raw = _call(libsql.connect, str(target), isolation_level=None)
    return Connection(raw, str(target))
