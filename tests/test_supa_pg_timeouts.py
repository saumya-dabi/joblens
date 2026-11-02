"""PgRemote connection timeouts (audit SA-7), without a database: psycopg.connect is replaced by a recorder."""

from __future__ import annotations

import pytest

from joblens.supa import pg
from joblens.supa.remote import RemoteError

DSN = "postgresql://joblens_sync.ref:pw@db.invalid:5432/postgres"


class FakeCursor:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *exc) -> None:
        return None

    def execute(self, query: str, *args) -> None:
        self.log.append(query)


class FakeConn:
    closed = False

    def __init__(self) -> None:
        self.executed: list[str] = []

    def cursor(self) -> FakeCursor:
        return FakeCursor(self.executed)

    def commit(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def connects(monkeypatch) -> list[tuple[dict, FakeConn]]:
    made: list[tuple[dict, FakeConn]] = []

    def fake_connect(dsn: str, **kwargs) -> FakeConn:
        assert dsn == DSN
        conn = FakeConn()
        made.append((kwargs, conn))
        return conn

    monkeypatch.setattr(pg.psycopg, "connect", fake_connect)
    return made


def test_default_timeouts_for_worker_and_cli(connects):
    """The worker/CLI keep a 10 s connect timeout (psycopg's default is 130 s) and a 15 s statement timeout."""
    pg.PgRemote(DSN)._get_conn()
    [(kwargs, conn)] = connects
    assert kwargs["connect_timeout"] == 10
    assert conn.executed == ["SET statement_timeout = 15000;"]


def test_sign_in_timeouts_are_constructor_parameters(connects):
    pg.PgRemote(DSN, connect_timeout=3, statement_timeout_s=5)._get_conn()
    [(kwargs, conn)] = connects
    assert kwargs["connect_timeout"] == 3
    assert kwargs["prepare_threshold"] is None  # PgBouncer transaction pooling still needs it
    assert conn.executed == ["SET statement_timeout = 5000;"]


def test_connect_failure_stays_sanitized(monkeypatch):
    def refuse(dsn: str, **kwargs):
        raise OSError(f"could not reach {dsn}")

    monkeypatch.setattr(pg.psycopg, "connect", refuse)
    with pytest.raises(RemoteError) as exc:
        pg.PgRemote(DSN, connect_timeout=3)._get_conn()
    assert "pw" not in str(exc.value) and "db.invalid" not in str(exc.value)
