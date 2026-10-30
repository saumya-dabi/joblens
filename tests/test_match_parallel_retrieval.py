"""Scorecard S5: the BM25 relaxed fill and the dense channel run concurrently without changing what retrieval returns
(tiny tmp DB of FICTIONAL jobs and the fake bag-of-words embedder from test_match_retrieve)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from joblens.match import retrieve as R
from joblens.profile.models import Preferences, Profile
from tests.test_match_retrieve import BACKEND, NOW, env  # noqa: F401  (env is a fixture)

STARVED = Profile(
    titles=["Platform Backend Engineer"], skills=["Python"]
)  # fictional; strict query finds nothing
US = Preferences(countries=["US"], remote_ok=True)


def reference_fill(conn, profile, prefs, meta, mask, k):
    """The fill as the relaxed BM25 shipped first: strict top k, then the relaxed top k minus the strict hits."""
    bm = R.bm25_search(conn, R.fts_query(profile, prefs), meta, mask, k=k)
    if len(bm) < k:
        seen = set(bm)
        extra = R.bm25_search(conn, R.fts_relaxed_query(profile, prefs), meta, mask, k=k)
        bm += [j for j in extra if j not in seen][: k - len(bm)]
    return bm


def _spy_queries(monkeypatch) -> list[str]:
    seen: list[str] = []
    real = R._bm25_search

    def spy(conn, query, *a, **kw):
        seen.append(query)
        return real(conn, query, *a, **kw)

    monkeypatch.setattr(R, "_bm25_search", spy)
    return seen


@pytest.mark.parametrize("parallel", [False, True])
@pytest.mark.parametrize("k", [3, 300])
def test_relaxed_fill_is_the_same_in_parallel_and_in_sequence(env, monkeypatch, parallel, k):  # noqa: F811
    conn, *_ = env
    meta = R.get_meta(conn)
    for profile in (STARVED, BACKEND):
        mask = meta.mask(US)
        want = reference_fill(conn, profile, US, meta, mask, k)
        monkeypatch.setattr(R, "BM25_RELAX_PARALLEL", parallel)
        assert R.bm25_ids(conn, profile, US, meta, mask, k=k) == want
    assert R.bm25_ids(conn, STARVED, US, meta, meta.mask(US), k=300)  # the starved profile does get a fill


def test_relaxed_query_is_skipped_when_the_strict_query_fills_the_list(env, monkeypatch):  # noqa: F811
    conn, *_ = env
    meta = R.get_meta(conn)
    mask = meta.mask(US)
    strict = R.bm25_search(conn, R.fts_query(BACKEND, US), meta, mask, k=2)
    assert len(strict) == 2
    relaxed_q = R.fts_relaxed_query(BACKEND, US)
    # sequential: the relaxed query never runs
    monkeypatch.setattr(R, "BM25_RELAX_PARALLEL", False)
    queries = _spy_queries(monkeypatch)
    assert R.bm25_ids(conn, BACKEND, US, meta, mask, k=2) == strict
    assert relaxed_q not in queries and len(queries) == 1
    # parallel: the speculative relaxed query is cancelled and its hits are not used
    monkeypatch.setattr(R, "BM25_RELAX_PARALLEL", True)
    cancelled: list[bool] = []
    real_cancel = R._RelaxedSearch.cancel
    monkeypatch.setattr(R._RelaxedSearch, "cancel", lambda self: (cancelled.append(True), real_cancel(self)))
    assert R.bm25_ids(conn, BACKEND, US, meta, mask, k=2) == strict
    assert cancelled == [True]


def test_relaxed_query_runs_when_the_strict_query_is_short(env, monkeypatch):  # noqa: F811
    conn, *_ = env
    meta = R.get_meta(conn)
    mask = meta.mask(US)
    monkeypatch.setattr(R, "BM25_RELAX_PARALLEL", False)
    queries = _spy_queries(monkeypatch)
    timing: dict = {}
    got = R.bm25_ids(conn, STARVED, US, meta, mask, k=300, timing=timing)
    assert queries == [R.fts_query(STARVED, US), R.fts_relaxed_query(STARVED, US)]
    assert got and "bm25_relaxed_wait_ms" in timing
    # BM25_RELAX off: strict only
    monkeypatch.setattr(R, "BM25_RELAX", False)
    queries.clear()
    assert R.bm25_ids(conn, STARVED, US, meta, mask, k=300) == []
    assert queries == [R.fts_query(STARVED, US)]


def test_a_failed_speculative_query_falls_back_to_running_it_in_sequence(env, monkeypatch):  # noqa: F811
    conn, *_ = env
    meta = R.get_meta(conn)
    mask = meta.mask(US)
    want = reference_fill(conn, STARVED, US, meta, mask, 300)
    monkeypatch.setattr(R, "BM25_RELAX_PARALLEL", True)
    monkeypatch.setattr(
        R._RelaxedSearch, "wait", lambda self, timeout=None: None
    )  # e.g. interrupted / IO error
    assert R.bm25_ids(conn, STARVED, US, meta, mask, k=300) == want


def test_no_speculative_connection_inside_a_transaction(env, monkeypatch):  # noqa: F811
    """Another connection would not see this connection's uncommitted writes, so it must not be used then."""
    conn, *_ = env
    meta = R.get_meta(conn)
    started: list[bool] = []
    monkeypatch.setattr(R, "_RelaxedSearch", lambda *a, **k: started.append(True))
    conn.execute("BEGIN")
    try:
        R.bm25_ids(conn, STARVED, US, meta, meta.mask(US), k=300)
    finally:
        conn.execute("ROLLBACK")
    assert started == []


class _FakeConn:
    """Returns rowids 1..n in BM25 order, `limit` at a time, and records each query's LIMIT."""

    def __init__(self, n: int):
        self.n, self.limits = n, []

    def execute(self, _sql, params):
        _query, limit = params
        self.limits.append(limit)
        rows = [(i,) for i in range(1, min(limit, self.n) + 1)]
        return SimpleNamespace(fetchall=lambda: rows)


class _FakeMeta:
    def contains(self, ids, _mask):
        return np.asarray(ids) % 50 == 0  # 2% of the hits pass the hard filters


def test_need_new_skips_only_a_widening_pass_that_cannot_change_the_fill():
    mask = np.ones(10, dtype=bool)
    exclude = set(range(50, 501, 50))  # the first 10 allowed hits are already strict hits
    wide = _FakeConn(200_000)
    full = R.bm25_search(wide, '"x"', _FakeMeta(), mask, k=300)  # 60 allowed in the first 3000 -> widen
    assert wide.limits == [3000, 100_000] and len(full) == 300
    short = _FakeConn(200_000)
    got = R.bm25_search(short, '"x"', _FakeMeta(), mask, k=300, exclude=exclude, need_new=20)
    assert short.limits == [3000]  # 50 new allowed hits >= 20 needed: no second scan
    assert [j for j in got if j not in exclude][:20] == [j for j in full if j not in exclude][:20]
    # not enough new hits in the first pass: it still widens
    more = _FakeConn(200_000)
    R.bm25_search(more, '"x"', _FakeMeta(), mask, k=300, exclude=exclude, need_new=200)
    assert more.limits == [3000, 100_000]


def _sig(cands):
    return [
        (
            c.job_id,
            c.bm25_rank,
            c.dense_rank,
            c.local_rank,
            c.body_rank,
            c.rrf,
            c.title_sim,
            c.body_sim,
            c.dense,
        )
        for c in cands
    ]


def test_parallel_dense_channel_returns_the_same_candidates(env, monkeypatch):  # noqa: F811
    conn, fake, index, _ = env
    for profile in (BACKEND, STARVED):
        tq = fake.embed([t.lower() for t in profile.titles])
        bq = fake.embed(["python postgresql kafka backend"])[0]
        out = []
        for par in (False, True):
            monkeypatch.setattr(R, "DENSE_PARALLEL", par)
            monkeypatch.setattr(R, "BM25_RELAX_PARALLEL", par)
            timing: dict = {}
            out.append(
                _sig(
                    R.retrieve(conn, profile, US, index=index, title_q=tq, body_q=bq, now=NOW, timing=timing)
                )
            )
            assert {"bm25_ms", "dense_ms"} <= set(timing)
        assert out[0] == out[1] and out[0]
        assert any(c[1] is not None for c in out[0]) and any(
            c[2] is not None for c in out[0]
        )  # both channels


def test_parallel_dense_errors_propagate(env, monkeypatch):  # noqa: F811
    conn, fake, index, _ = env
    tq = fake.embed(["senior backend engineer"])
    monkeypatch.setattr(R, "DENSE_PARALLEL", True)

    def boom(*a, **k):
        raise RuntimeError("dense failed")

    monkeypatch.setattr(R, "dense_search", boom)
    with pytest.raises(RuntimeError, match="dense failed"):
        R.retrieve(conn, BACKEND, US, index=index, title_q=tq, body_q=None, now=NOW)


def test_a_bm25_error_releases_the_waiting_dense_thread(env, monkeypatch):  # noqa: F811
    conn, fake, index, _ = env
    tq = fake.embed(["senior backend engineer"])
    monkeypatch.setattr(R, "DENSE_PARALLEL", True)
    released = threading.Event()
    real = R.dense_search

    def dense_then_mark(*a, **k):
        try:
            return real(*a, **k)
        finally:
            released.set()

    def bm25_boom(*a, **k):
        raise RuntimeError("bm25 failed")

    monkeypatch.setattr(R, "dense_search", dense_then_mark)
    monkeypatch.setattr(R, "bm25_ids", bm25_boom)
    t = time.perf_counter()
    with pytest.raises(RuntimeError, match="bm25 failed"):
        R.retrieve(conn, BACKEND, US, index=index, title_q=tq, body_q=None, now=NOW)
    assert released.wait(5), "the dense thread kept waiting for BM25 ids after BM25 raised"
    assert time.perf_counter() - t < 5
