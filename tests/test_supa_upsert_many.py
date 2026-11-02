"""Grouped upserts (audit SA-21): one executemany per table per batch instead of one round trip per row."""

from __future__ import annotations

import sqlite3

import psycopg
import pytest
from cryptography.fernet import Fernet

from joblens.db import connect, migrate
from joblens.supa import pg
from joblens.supa.push import push_once
from joblens.supa.remote import FakeRemote, RemoteError

DSN = "postgresql://joblens_sync.ref:pw@db.invalid:5432/postgres"


class RecCursor:
    def __init__(self, conn: RecConn) -> None:
        self.conn = conn

    def __enter__(self) -> RecCursor:
        return self

    def __exit__(self, *exc) -> None:
        return None

    def execute(self, query, params=None) -> None:
        self.conn.calls.append(("execute", query, params))

    def executemany(self, query, params_seq) -> None:
        if self.conn.fail:
            raise psycopg.errors.NotNullViolation("null value in column enc, row secret-text")
        self.conn.calls.append(("executemany", query, list(params_seq)))


class RecConn:
    closed = False

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.fail = False

    def cursor(self) -> RecCursor:
        return RecCursor(self)

    def commit(self) -> None:
        self.calls.append(("commit", None, None))

    def rollback(self) -> None:
        self.calls.append(("rollback", None, None))


def _remote() -> tuple[pg.PgRemote, RecConn]:
    r = pg.PgRemote(DSN)
    conn = RecConn()
    r._conn = conn  # type: ignore[assignment]
    return r, conn


def test_pg_upsert_many_is_one_executemany_per_column_set():
    r, conn = _remote()
    rows = [{"uid": f"u{i}", "email": None, "display_name": f"U{i}"} for i in range(3)]
    rows.append({"uid": "u9", "display_name": "partial"})  # another column set: its own statement
    r.upsert_many("users", rows)
    many = [c for c in conn.calls if c[0] == "executemany"]
    assert len(many) == 2
    assert many[0][2] == [["u0", None, "U0"], ["u1", None, "U1"], ["u2", None, "U2"]]
    assert many[1][2] == [["u9", "partial"]]
    text = many[0][1].as_string(None)
    assert 'INSERT INTO "joblens"."users"' in text and 'ON CONFLICT ("uid") DO UPDATE SET' in text
    assert ("commit", None, None) in conn.calls  # outside a transaction it commits, like upsert


def test_pg_upsert_many_errors_are_sanitized():
    r, conn = _remote()
    conn.fail = True
    with pytest.raises(RemoteError) as ei:
        r.upsert_many("profiles", [{"uid": "p", "user_uid": "u", "enc": None}])
    assert str(ei.value) == "profiles upsert: NotNullViolation"
    assert "secret-text" not in str(ei.value) and ei.value.__suppress_context__


def test_pg_upsert_many_empty_is_a_no_op():
    r, conn = _remote()
    r.upsert_many("users", [])
    assert conn.calls == []


class CountingRemote(FakeRemote):
    def __init__(self) -> None:
        super().__init__()
        self.many: list[tuple[str, int]] = []
        self.single: list[str] = []

    def upsert(self, table: str, row: dict) -> None:
        self.single.append(table)
        super().upsert(table, row)

    def upsert_many(self, table: str, rows: list[dict]) -> None:
        self.many.append((table, len(rows)))
        super().upsert_many(table, rows)


def test_push_groups_upserts_per_table():
    conn: sqlite3.Connection = connect(":memory:")
    migrate(conn)
    for i in range(3):
        uid = conn.execute("INSERT INTO users (email) VALUES (?);", (f"g{i}@example.test",)).lastrowid
        conn.execute(
            "INSERT INTO profiles (user_id, resume_sha256, profile_json, parser) VALUES (?, 'sha', '{}', 'rules');",
            (uid,),
        )
    remote = CountingRemote()
    res = push_once(conn, remote, Fernet(Fernet.generate_key()))
    assert (res["pushed"], res["pending"], res["failed"]) == (6, 0, 0)
    assert remote.many == [("users", 3), ("profiles", 3)]  # 2 grouped statements, not 6 (or 9 with parents)
    assert len(remote.tables["profiles"]) == 3
