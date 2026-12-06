"""catalog/warm.py: a serverless instance loads its first-feed costs early and side by side (DR-036 addendum)."""

from __future__ import annotations

import threading

import pytest

from joblens.catalog import backend, warm


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    warm.reset()
    monkeypatch.setattr(backend, "_BACKEND", None)
    yield
    warm.reset()


def test_nothing_to_warm_without_the_served_catalog(client, monkeypatch):
    monkeypatch.delenv("JOBLENS_CATALOG", raising=False)
    assert warm.start() is None
    assert warm.wait(0.01) is True
    r = client.get("/api/warm")
    assert r.status_code == 200 and r.json()["warm"] is True


def test_loads_run_once_and_at_the_same_time(monkeypatch):
    monkeypatch.setenv("JOBLENS_CATALOG", "pg")
    both = threading.Barrier(2, timeout=5)  # passes only when the two loads overlap
    calls: list[str] = []

    def step(name):
        def run():
            both.wait()
            calls.append(name)

        return run

    monkeypatch.setattr(warm, "_catalog", step("catalog"))
    monkeypatch.setattr(warm, "_embedder", step("embedder"))
    done = warm.start()
    assert warm.start() is done
    assert warm.wait(5) is True
    assert sorted(calls) == ["catalog", "embedder"]


def test_a_failed_load_does_not_block_the_feed(monkeypatch):
    monkeypatch.setenv("JOBLENS_CATALOG", "pg")

    def boom():
        raise RuntimeError("store down")

    seen: list[str] = []
    monkeypatch.setattr(warm, "_catalog", boom)
    monkeypatch.setattr(warm, "_embedder", lambda: seen.append("embedder"))
    assert warm.wait(5) is True
    assert seen == ["embedder"]


def test_the_index_download_starts_before_the_postgres_connect(monkeypatch):
    order: list[str] = []
    started = threading.Event()

    class Bits:
        def get(self, turso):
            order.append("bits")
            started.set()
            return None

    def connect():
        assert started.wait(5)  # the download thread is already running when Postgres connects
        order.append("pg")
        return object()

    monkeypatch.setattr(backend, "BitsCache", Bits)
    monkeypatch.setattr(backend, "Turso", lambda: object())
    monkeypatch.setattr("joblens.catalog.pg.connect", connect)
    be = backend.get_backend()
    assert order == ["bits", "pg"]
    assert backend.get_backend() is be
    assert be.bits_ready() is False
