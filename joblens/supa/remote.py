"""The `Remote` interface (what push, verify and restore need from Supabase) and a dict-backed `FakeRemote`.

Remote tables (schema `joblens`, created by A6) and their keys:

    users(uid)                       parent of every other user table
    identities(provider, subject)    user_uid -> users ON DELETE CASCADE
    profiles(uid)                    user_uid -> users ON DELETE CASCADE
    saved_jobs(uid)                  user_uid -> users ON DELETE CASCADE
    user_jobs(uid)                   user_uid -> users ON DELETE CASCADE
    fit_reports(id)                  user_uid -> users ON DELETE CASCADE
    heartbeat(id = 1)                free-plan keep-alive
    key_canary(id = 1)               sealed key canary (AF3, audit SA-3): written once, never overwritten

Rows are plain dicts of column -> value; sensitive data is already sealed into an `enc` column by the caller.
A user bundle is `{"user": row, "identities": [...], "profiles": [...], "saved_jobs": [...], "user_jobs": [...],
"fit_reports": [...]}`; `None` when the user (or identity) is unknown.

`FakeRemote` honours the same rules as Postgres: upsert by key (merging columns), the NOT NULL columns of
`schema/0001_init.sql` (an explicit None, or a new row omitting a column that has no DEFAULT, raises the RemoteError a
NotNullViolation maps to), a child row needs its parent user, deleting a user (via `delete_user` or `delete("users", ...)`) cascades to every child table, and
`transaction()` rolls everything back when the block raises. `put_key_canary` inserts only when absent (the sync role
has no UPDATE on key_canary). Set `fail_with` to an exception to make every call
raise it (an unreachable Supabase).
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

TABLE_KEYS: dict[str, tuple[str, ...]] = {
    "users": ("uid",),
    "identities": ("provider", "subject"),
    "identity_unlinks": ("provider", "subject"),
    "profiles": ("uid",),
    "saved_jobs": ("uid",),
    "user_jobs": ("uid",),
    "fit_reports": ("id",),
    "heartbeat": ("id",),
    "key_canary": ("id",),
}
CHILD_TABLES: tuple[str, ...] = (
    "identities",
    "identity_unlinks",
    "profiles",
    "saved_jobs",
    "user_jobs",
    "fit_reports",
)


def _not_null_columns(schema_sql: str) -> dict[str, dict[str, bool]]:
    """{table: {column: has_default}} for every `NOT NULL` column of the CREATE TABLEs in `schema_sql`."""
    out: dict[str, dict[str, bool]] = {}
    for table, body in re.findall(
        r"CREATE TABLE IF NOT EXISTS \{schema\}\.(\w+) \((.*?)\n\);", schema_sql, re.S
    ):
        cols: dict[str, bool] = {}
        for line in body.splitlines():
            m = re.match(r"\s*(\w+)\s+\w+", line)
            if not m or m.group(1).upper() in ("PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "CONSTRAINT"):
                continue
            if "NOT NULL" in line.upper():
                cols[m.group(1)] = "DEFAULT" in line.upper()
        out[table] = cols
    return out


# The remote NOT NULL columns (audit SA-5), read from the schema Postgres actually runs, so FakeRemote fails where a
# real NotNullViolation would. `has_default` columns may be omitted on insert; an explicit None always fails.
NOT_NULL_COLUMNS: dict[str, dict[str, bool]] = _not_null_columns(
    (Path(__file__).resolve().parent / "schema" / "0001_init.sql").read_text("utf-8")
)


class RemoteError(Exception):
    """A Remote operation failed (connection, constraint, timeout). Callers keep their outbox and retry."""


@runtime_checkable
class Remote(Protocol):
    def upsert(self, table: str, row: dict) -> None: ...

    def upsert_many(self, table: str, rows: list[dict]) -> None: ...

    def delete(self, table: str, key: dict) -> None: ...

    def delete_user(self, user_uid: str) -> None: ...

    def user_bundle_by_identity(self, provider: str, subject: str) -> dict | None: ...

    def all_user_uids(self) -> list[str]: ...

    def user_bundle(self, user_uid: str) -> dict | None: ...

    def heartbeat(self) -> None: ...

    def user_uids_by_email(self, email: str) -> list[str]: ...

    def get_key_canary(self) -> str | None: ...

    def put_key_canary(self, token: str) -> None: ...

    def sample_sealed(self, table: str, n: int) -> list[str]: ...

    def transaction(self) -> AbstractContextManager[Any]: ...


def _key(table: str, data: dict) -> tuple:
    cols = TABLE_KEYS.get(table)
    if cols is None:
        raise ValueError(f"unknown remote table: {table}")
    missing = [c for c in cols if data.get(c) is None]
    if missing:
        raise ValueError(f"{table}: missing key column(s) {', '.join(missing)}")
    return tuple(data[c] for c in cols)


class FakeRemote:
    """In-memory Remote for unit tests (no network, no psycopg)."""

    def __init__(self) -> None:
        self.tables: dict[str, dict[tuple, dict]] = {t: {} for t in TABLE_KEYS}
        self.fail_with: BaseException | None = None

    def _check(self) -> None:
        if self.fail_with is not None:
            raise self.fail_with

    def rows(self, table: str) -> list[dict]:
        """Every row of `table`, ordered by key (copies)."""
        return [copy.deepcopy(self.tables[table][k]) for k in sorted(self.tables[table])]

    def upsert(self, table: str, row: dict) -> None:
        self._check()
        key = _key(table, row)
        existing = self.tables[table].get(key)
        for col, has_default in NOT_NULL_COLUMNS.get(table, {}).items():
            # what PgRemote raises for psycopg.errors.NotNullViolation: "<table> upsert: <class name>"
            if (col in row and row[col] is None) or (existing is None and col not in row and not has_default):
                raise RemoteError(f"{table} upsert: NotNullViolation")
        merged = {**(existing or {}), **copy.deepcopy(row)}
        if table in CHILD_TABLES:
            parent = merged.get("user_uid")
            if parent is not None and (parent,) not in self.tables["users"]:
                raise RemoteError(f"{table}: user_uid has no row in users")
        self.tables[table][key] = merged

    def upsert_many(self, table: str, rows: list[dict]) -> None:
        """All of `rows` or none (one statement in Postgres)."""
        self._check()
        saved = copy.deepcopy(self.tables[table])
        try:
            for row in rows:
                self.upsert(table, row)
        except BaseException:
            self.tables[table] = saved
            raise

    def delete(self, table: str, key: dict) -> None:
        self._check()
        k = _key(table, key)
        if table == "users":
            self._cascade(k[0])
        self.tables[table].pop(k, None)

    def _cascade(self, user_uid: str) -> None:
        for table in CHILD_TABLES:
            rows = self.tables[table]
            for k in [k for k, r in rows.items() if r.get("user_uid") == user_uid]:
                del rows[k]

    def delete_user(self, user_uid: str) -> None:
        self.delete("users", {"uid": user_uid})

    def user_bundle(self, user_uid: str) -> dict | None:
        self._check()
        user = self.tables["users"].get((user_uid,))
        if user is None:
            return None
        bundle: dict[str, Any] = {"user": copy.deepcopy(user)}
        for table in CHILD_TABLES:
            bundle[table] = [
                copy.deepcopy(r)
                for k, r in sorted(self.tables[table].items())
                if r.get("user_uid") == user_uid
            ]
        return bundle

    def user_bundle_by_identity(self, provider: str, subject: str) -> dict | None:
        self._check()
        ident = self.tables["identities"].get((provider, subject))
        return self.user_bundle(ident["user_uid"]) if ident and ident.get("user_uid") else None

    def all_user_uids(self) -> list[str]:
        self._check()
        return sorted(k[0] for k in self.tables["users"])

    def heartbeat(self) -> None:
        self.upsert("heartbeat", {"id": 1, "at": datetime.now(UTC).isoformat()})

    def user_uids_by_email(self, email: str) -> list[str]:
        """Uids of the remote users whose plaintext email matches `email` (case-insensitive)."""
        self._check()
        want = email.strip().lower()
        return sorted(k[0] for k, r in self.tables["users"].items() if (r.get("email") or "").lower() == want)

    def get_key_canary(self) -> str | None:
        self._check()
        row = self.tables["key_canary"].get((1,))
        return row["enc"] if row else None

    def put_key_canary(self, token: str) -> None:
        """Insert the canary when absent; an existing canary is never overwritten (INSERT ... ON CONFLICT DO NOTHING)."""
        self._check()
        self.tables["key_canary"].setdefault((1,), {"id": 1, "enc": token})

    def sample_sealed(self, table: str, n: int) -> list[str]:
        """Up to `n` non-null `enc` tokens of `table` (`supa migrate` checks them before writing an absent canary)."""
        self._check()
        return [r["enc"] for _, r in sorted(self.tables[table].items()) if r.get("enc")][:n]

    @contextmanager
    def transaction(self) -> Iterator[FakeRemote]:
        self._check()
        saved = copy.deepcopy(self.tables)
        try:
            yield self
        except BaseException:
            self.tables = saved
            raise
