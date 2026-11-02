"""PgRemote key canary and email lookup SQL (AF3, audit SA-3 / SA-19), without a database: psycopg.connect is
replaced by a recorder. The sync role may only SELECT and INSERT the canary, so the write must be an INSERT that
never updates an existing row."""

from __future__ import annotations

from typing import Any

import pytest

from joblens.supa import pg

DSN = "postgresql://joblens_sync.ref:pw@db.invalid:5432/postgres"


class RecConn:
    closed = False

    def __init__(self, rows: list[tuple]) -> None:
        self.rows = rows
        self.executed: list[tuple[str, Any]] = []
        self.commits = 0

    def cursor(self) -> RecConn:
        return self

    def __enter__(self) -> RecConn:
        return self

    def __exit__(self, *exc) -> None:
        return None

    def execute(self, query, params=None) -> None:
        text = query if isinstance(query, str) else query.as_string(None)
        self.executed.append((text, params))

    def fetchall(self) -> list[tuple]:
        return self.rows

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def rec(monkeypatch):
    holder: dict[str, RecConn] = {}

    def make(rows: list[tuple]) -> pg.PgRemote:
        conn = RecConn(rows)
        holder["conn"] = conn
        monkeypatch.setattr(pg.psycopg, "connect", lambda dsn, **k: conn)
        return pg.PgRemote(DSN)

    return make, holder


def _sql(conn: RecConn) -> list[tuple[str, Any]]:
    return [(q, p) for q, p in conn.executed if not q.startswith("SET statement_timeout")]


def test_get_key_canary_reads_row_1(rec):
    make, holder = rec
    assert make([("gAAAA-token",)]).get_key_canary() == "gAAAA-token"
    [(query, params)] = _sql(holder["conn"])
    assert query == 'SELECT enc FROM "joblens"."key_canary" WHERE id = 1;' and not params
    assert make([]).get_key_canary() is None


def test_put_key_canary_inserts_and_never_updates(rec):
    make, holder = rec
    make([]).put_key_canary("tok")
    [(query, params)] = _sql(holder["conn"])
    assert query == 'INSERT INTO "joblens"."key_canary" (id, enc) VALUES (1, %s) ON CONFLICT (id) DO NOTHING;'
    assert params == ("tok",)
    assert "UPDATE" not in query.upper()
    assert holder["conn"].commits >= 2  # the SET at connect, then the insert


def test_user_uids_by_email_is_case_insensitive(rec):
    make, holder = rec
    assert make([("u1",), ("u2",)]).user_uids_by_email(" A@Example.test ") == ["u1", "u2"]
    [(query, params)] = _sql(holder["conn"])
    assert query == 'SELECT uid FROM "joblens"."users" WHERE lower(email) = lower(%s) ORDER BY uid;'
    assert params == ("A@Example.test",)


def test_sample_sealed_reads_a_few_enc_tokens(rec):
    """`supa migrate` checks a sample of existing sealed rows before it writes an absent canary (AF3 fix round 1)."""
    make, holder = rec
    assert make([("t1",), ("t2",)]).sample_sealed("profiles", 5) == ["t1", "t2"]
    [(query, params)] = _sql(holder["conn"])
    assert query == 'SELECT enc FROM "joblens"."profiles" WHERE enc IS NOT NULL ORDER BY random() LIMIT %s;'
    assert params == (5,)
    with pytest.raises(ValueError):
        make([]).sample_sealed("users", 5)  # only the tables with a sealed `enc` column
