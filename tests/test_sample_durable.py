"""DR-050: the public sample feed's ranking kept in the shared `page_cache` table, so a cold function instance reads
it in one query instead of ranking in the visitor's request; `POST /api/sample/refresh` re-ranks it at most once per
TTL_S. Fictional sample resume and the synthetic test index only."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app
from joblens.match import api as A
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import retrieve as R
from joblens.match.vectors import load_index
from joblens.web import demo as D
from joblens.web import sample as S
from joblens.web import stats as web_stats
from tests.test_match_retrieve import FakeEmbedder, make_db


def _app(db, on: bool) -> TestClient:
    settings = Settings(
        PUBLIC_BASE_URL="https://joblens.club/",
        JOBLENS_DB_PATH=db,
        JOBLENS_LLM_ENABLED=False,
        JOBLENS_SAMPLE_CACHE_DB=on,
    )
    return TestClient(create_app(settings), base_url="https://testserver")


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "durable.db"
    make_db(path).close()
    fake = FakeEmbedder()
    E.run_embed(path, root=tmp_path / "vectors", embedder=fake, log=lambda **k: None)
    index = load_index(tmp_path / "vectors")
    monkeypatch.setattr(F, "get_index", lambda: index)
    E.set_query_embedder(fake)
    R.clear_meta_cache()
    F.VEC_CACHE.clear()
    A.clear_cache()
    web_stats.clear()
    D.limiter.reset()
    S.clear_cache()
    yield path
    E.set_query_embedder(None)
    R.clear_meta_cache()
    A.clear_cache()
    S.clear_cache()


@pytest.fixture
def ranks(monkeypatch):
    calls: list[int] = []
    real = S.rank_feed

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(S, "rank_feed", counting)
    return calls


def _rows(client) -> list:
    return client.app.state.db.execute("SELECT k, v, made_at FROM page_cache").fetchall()


def test_migration_creates_page_cache(db):
    with _app(db, False) as c:
        cols = [r[1] for r in c.app.state.db.execute("PRAGMA table_info(page_cache)").fetchall()]
    assert cols == ["k", "v", "made_at"]


def test_off_by_default_nothing_is_stored(db, ranks):
    with _app(db, False) as c:
        assert c.get(S.PATH).status_code == 200
        assert _rows(c) == []
        assert c.post("/api/sample/refresh").json() == {"refreshed": False, "reason": "off"}
    assert len(ranks) == 1


def test_a_cold_instance_reads_the_stored_ranking_instead_of_ranking(db, ranks):
    with _app(db, True) as c:
        first = c.get(S.PATH).text
        (row,) = _rows(c)
        assert row[0].startswith("sample:") and '"items"' in row[1]
    assert len(ranks) == 1

    S.clear_cache()  # a new function instance: empty memory, same database
    with _app(db, True) as c:
        again = c.get(S.PATH).text
    assert len(ranks) == 1  # served from page_cache, no ranking
    assert again.count('class="job') == first.count('class="job') > 0


def test_the_landing_reads_the_stored_ranking_on_a_cold_instance(db, ranks):
    with _app(db, True) as c:
        c.get(S.PATH)
    S.clear_cache()
    with _app(db, True) as c:
        from starlette.requests import Request

        req = Request(
            {"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b"", "app": c.app}
        )
        feed = S.cached_sample_feed(req, refresh=False)
    assert feed is not None and feed.items and len(ranks) == 1


def test_refresh_ranks_at_most_once_per_ttl_and_answers_counts_only(db, ranks):
    with _app(db, True) as c:
        r = c.post("/api/sample/refresh")
        assert r.status_code == 200
        body = r.json()
        assert body["refreshed"] is True and set(body) == {"refreshed", "seconds", "total"}
        assert c.post("/api/sample/refresh").json()["reason"] == "fresh"
        assert len(ranks) == 1

        # stored copy older than TTL_S: the next refresh ranks again
        k, v, _ = _rows(c)[0]
        old = (datetime.now(UTC) - timedelta(seconds=S.TTL_S + 5)).isoformat()
        entry = S._from_json(v)
        aged = S.SampleFeed(entry.items, entry.total, datetime.fromisoformat(old), 0.0, entry.window)
        c.app.state.db.execute("UPDATE page_cache SET v = ? WHERE k = ?", (S._to_json(aged), k))
        assert c.post("/api/sample/refresh").json()["refreshed"] is True
        assert len(ranks) == 2


def test_a_copy_older_than_max_stale_is_ranked_again(db, ranks):
    with _app(db, True) as c:
        c.get(S.PATH)
        k, v, _ = _rows(c)[0]
        entry = S._from_json(v)
        ancient = datetime.now(UTC) - timedelta(seconds=S.MAX_STALE_S + 60)
        c.app.state.db.execute(
            "UPDATE page_cache SET v = ? WHERE k = ?",
            (S._to_json(S.SampleFeed(entry.items, entry.total, ancient, 0.0, entry.window)), k),
        )
    S.clear_cache()
    with _app(db, True) as c:
        assert c.get(S.PATH).status_code == 200
    assert len(ranks) == 2


def test_stored_copy_round_trips_and_ages_by_wall_clock():
    made = datetime.now(UTC) - timedelta(seconds=120)
    entry = S.SampleFeed([{"job_id": 7, "fit": None}], 9, made, 0.0, (7,))
    back = S._from_json(S._to_json(entry))
    assert back.items == entry.items and back.total == 9 and back.window == (7,)
    assert 115 < time.monotonic() - back.monotonic < 180
    assert S._from_json("not json") is None and S._from_json('{"items": []}') is None


def test_read_and_write_never_raise_without_the_table():
    import sqlite3

    conn = sqlite3.connect(":memory:")
    key = ("x", "sha", "2026-12")
    assert S.read_durable(conn, key) is None
    assert S.write_durable(conn, key, S.SampleFeed([], 0, datetime.now(UTC), 0.0)) is False
