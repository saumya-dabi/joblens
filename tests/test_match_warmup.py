"""Scorecard S5: the API's startup warm-up (joblens.match.warmup) runs in the background, never blocks startup or
/healthz, only reads the database, and leaves the caches the first feed uses loaded (FICTIONAL data only)."""

from __future__ import annotations

import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient

from joblens.main import create_app
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import retrieve as R
from joblens.match import warmup as W
from joblens.profile.models import Preferences, Profile
from joblens.web import demo as D
from tests.test_match_retrieve import BACKEND, env  # noqa: F401  (env is a fixture)

REAL_CGROUP_MEMORY = W.cgroup_memory


@pytest.fixture(autouse=True)
def _no_cgroup_limit(monkeypatch):
    """The memory guard reads this process's cgroup; tests that don't test it run as if there were no limit."""
    monkeypatch.setattr(W, "cgroup_memory", lambda: None)


def test_start_returns_at_once_and_runs_the_steps_in_a_background_thread(tmp_path):
    db = tmp_path / "w.db"
    sqlite3.connect(db).close()
    release, ran = threading.Event(), []

    def slow(conn):
        ran.append(threading.current_thread().name)
        assert release.wait(10)

    t = time.perf_counter()
    state = W.start(db, steps=[("slow", slow), ("quick", lambda conn: ran.append("quick"))])
    assert time.perf_counter() - t < 0.5
    assert not state.done.is_set() and state.as_dict()["done"] is False
    release.set()
    assert state.wait(10)
    assert ran == ["joblens-warmup", "quick"] and set(state.stages_ms) == {"slow", "quick"}
    assert state.error is None and state.total_ms is not None and state.thread.daemon


def test_lifespan_starts_the_warmup_without_blocking_startup_or_healthz(settings, monkeypatch):
    release, got = threading.Event(), {}

    def fake_steps(sample, precheck=None):
        def block(conn):
            got["sample"] = sample()  # the demo sample the API ranks (rules parser, no model)
            assert release.wait(10)

        return [("block", block)]

    monkeypatch.setattr(W, "enabled", lambda db_path: True)
    monkeypatch.setattr(D, "_warm_started", set())  # the sample marks the month warmed (process-wide)
    monkeypatch.setattr(W, "_steps", fake_steps)
    t = time.perf_counter()
    with TestClient(create_app(settings)) as c:
        r = c.get("/healthz")
        assert r.status_code == 200 and r.json()["status"] == "ok"
        assert time.perf_counter() - t < 5.0
        state = c.app.state.warmup
        assert isinstance(state, W.Warmup) and not state.done.is_set()  # still warming: nothing waited for it
        release.set()
        assert state.wait(10) and state.error is None and "block" in state.stages_ms
    profile, prefs = got["sample"]
    assert isinstance(profile, Profile) and isinstance(prefs, Preferences) and profile.titles


def test_warmup_is_off_under_pytest_for_memory_dbs_and_with_the_env_switch(monkeypatch, tmp_path, settings):
    assert W.enabled(tmp_path / "x.db") is False  # PYTEST_CURRENT_TEST is set
    with TestClient(create_app(settings)) as c:
        assert c.app.state.warmup is None
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert W.enabled(tmp_path / "x.db") is True
    assert W.enabled(":memory:") is False and W.enabled(None) is False
    for off in ("0", "false", "off", "no"):
        monkeypatch.setenv(W.ENV, off)
        assert W.enabled(tmp_path / "x.db") is False


def test_warmup_connection_is_read_only(tmp_path):
    db = tmp_path / "w.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE t(x)")
    c.commit()
    c.close()

    def write(conn):
        conn.execute("INSERT INTO t VALUES (1)")

    state = W.run(W.Warmup(str(db)), [("write", write)])
    assert state.error and "readonly" in state.error.replace(" ", "").lower()
    assert sqlite3.connect(db).execute("SELECT count(*) FROM t").fetchone()[0] == 0


def test_memory_guard_stops_before_the_next_step(tmp_path, monkeypatch):
    db = tmp_path / "w.db"
    sqlite3.connect(db).close()
    ran: list[str] = []
    monkeypatch.setattr(W, "cgroup_memory", lambda: (int(0.9 * 2560e6), int(2560e6)))
    state = W.run(W.Warmup(str(db)), [("meta", lambda conn: ran.append("meta"))])
    assert ran == [] and state.stopped and "meta" in state.stopped and state.done.is_set()
    monkeypatch.setattr(W, "cgroup_memory", lambda: (int(0.5 * 2560e6), int(2560e6)))
    state = W.run(W.Warmup(str(db)), [("meta", lambda conn: ran.append("meta"))])
    assert ran == ["meta"] and state.stopped is None
    monkeypatch.setattr(W, "cgroup_memory", lambda: (10**12, None))  # memory.high = max: no limit
    assert W._memory_ok()


def test_cgroup_memory_is_none_when_unknown(tmp_path):
    assert REAL_CGROUP_MEMORY(tmp_path / "missing") is None
    f = tmp_path / "cgroup"
    f.write_text("0::/no/such/group.slice\n")
    assert REAL_CGROUP_MEMORY(f) is None


def test_real_steps_load_the_caches_the_first_feed_reuses(env, tmp_path, monkeypatch):  # noqa: F811
    conn, fake, index, vroot = env
    db = str(tmp_path / "match.db")
    monkeypatch.setenv("JOBLENS_VECTORS_DIR", str(vroot))
    E.set_query_embedder(fake)
    try:
        R.clear_meta_cache()
        F.VEC_CACHE.clear()
        prefs = Preferences(countries=["US"], remote_ok=True)
        state = W.run(W.Warmup(db), W._steps(lambda: (BACKEND, prefs)))
        assert state.error is None and state.stopped is None
        assert list(state.stages_ms) == ["index", "meta", "embedder", "ranking"]
        assert len(R._META) == 1
        snap = next(iter(R._META.values()))
        # the feed's read connection (match.api._read_conn) finds the same snapshot: no second load
        api_conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, check_same_thread=False)
        assert R.get_meta(api_conn) is snap
        api_conn.close()
        calls = fake.calls
        F.rank_all(conn, BACKEND, prefs)  # the warmed sample's query vectors are cached
        assert fake.calls == calls
    finally:
        E.set_query_embedder(None)
        R.clear_meta_cache()
        F.VEC_CACHE.clear()


@pytest.mark.parametrize("fail_at", ["meta", "ranking"])
def test_a_failing_step_is_logged_not_raised(tmp_path, fail_at):
    db = tmp_path / "w.db"
    sqlite3.connect(db).close()

    def boom(conn):
        raise RuntimeError("no vectors")

    steps = [
        (n, boom if n == fail_at else (lambda conn: None)) for n in ("index", "meta", "embedder", "ranking")
    ]
    state = W.run(W.Warmup(str(db)), steps)
    assert state.done.is_set() and "no vectors" in state.error and fail_at not in state.stages_ms


def test_ranking_step_is_skipped_once_a_real_feed_has_started(tmp_path, monkeypatch):
    """The warm-up's own cold ranking would only compete with a real first feed for the CPU."""
    db = tmp_path / "w.db"
    sqlite3.connect(db).close()
    monkeypatch.setenv("JOBLENS_VECTORS_DIR", str(tmp_path / "no-vectors"))  # get_index -> empty index
    called: list[bool] = []
    steps = dict(W._steps(lambda: called.append(True)))
    bump = ("feed", lambda conn: R._RETRIEVALS.__setitem__(0, R._RETRIEVALS[0] + 1))  # a request's retrieve()
    state = W.run(W.Warmup(str(db)), [("index", steps["index"]), bump, ("ranking", steps["ranking"])])
    assert state.error is None and called == [] and "ranking" not in state.stages_ms
    assert state.skipped == ["ranking: a feed ran first"] and state.as_dict()["skipped"] == state.skipped


def test_precheck_runs_after_the_ranking_in_the_same_thread_and_only_when_memory_allows(
    tmp_path, monkeypatch
):
    """Review fix (B2): the demo's real pre-check is the warm-up's last step. It runs after the warm-up's own ranking
    has finished, in the warm-up thread (never two rankings at once), and the memory guard can stop it."""
    db = tmp_path / "w.db"
    sqlite3.connect(db).close()
    events: list = []
    active = [0]

    def rank(conn, *a, **k):
        active[0] += 1
        events.append(("rank", threading.current_thread().name, active[0]))
        time.sleep(0.05)
        active[0] -= 1
        return []

    monkeypatch.setattr(F, "rank_feed", rank)
    monkeypatch.setattr(R, "retrieval_count", lambda: 0)  # no real feed ran during this warm-up
    prefs = Preferences(countries=["US"], remote_ok=True)

    def precheck(conn):
        events.append(("precheck", threading.current_thread().name, active[0]))

    steps = W._steps(lambda: (BACKEND, prefs), precheck)
    assert [n for n, _ in steps][-2:] == ["ranking", "precheck"]
    tail = steps[-2:]
    state = W.start(db, steps=tail)
    assert state.wait(10) and state.error is None
    assert events == [("rank", "joblens-warmup", 1), ("precheck", "joblens-warmup", 0)]
    assert list(state.stages_ms) == ["ranking", "precheck"]

    # memory above the guard after the ranking: the pre-check never runs
    events.clear()
    reads = iter([(int(0.5 * 2560e6), int(2560e6)), (int(0.9 * 2560e6), int(2560e6))])
    monkeypatch.setattr(W, "cgroup_memory", lambda: next(reads))
    state = W.run(W.Warmup(str(db)), tail)
    assert [e[0] for e in events] == ["rank"] and state.stopped and "precheck" in state.stopped

    # no pre-check hook (e.g. tests, scripts): the step is skipped, never an error
    monkeypatch.setattr(W, "cgroup_memory", lambda: None)
    state = W.run(W.Warmup(str(db)), W._steps(lambda: (BACKEND, prefs))[-1:])
    assert state.error is None and state.skipped == ["precheck: no pre-check"]
