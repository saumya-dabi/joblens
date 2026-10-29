"""Ingest runner reliability: single writer + lock retries, bounded in-flight memory, exact per-target request
counts, per-domain 429 handling in a run, dead-board pruning, error triage, time budget, log context.
All data is fictional and all traffic mocked."""

from __future__ import annotations

import gc
import json
import logging
import sqlite3
import threading
import time
import weakref

import httpx

from joblens.db import connect, migrate
from joblens.ingest import run as runmod
from joblens.ingest import seeds, store
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.normalize import normalize
from joblens.logging import JsonFormatter, log_context, setup_cli_logging


def _db(tmp_path):
    conn = connect(tmp_path / "j.db")
    migrate(conn)
    return conn


def _job(src: str, target: str, i: int, desc: str = "Fictional role.") -> RawJob:
    return RawJob(
        src, f"{target}:{i}", f"Fictional Role {target} {i}", f"Fictional Co {target}", "Lyon, France", desc
    )


class FakeAts:
    kind = "ats"
    rate_limit_per_min = None
    daily_cap = None

    def __init__(self, source_id="fakeats", targets=(), jobs_per=2, fetch=None, seed_dir=None):
        self.source_id = source_id
        self._targets = list(targets)
        self.jobs_per = jobs_per
        self._fetch = fetch
        self.seed_dir = seed_dir

    def targets(self):
        if self.seed_dir is not None:
            return seeds.load_seeds(self.source_id, self.seed_dir)
        return self._targets

    def fetch(self, client, target):
        if self._fetch:
            return self._fetch(client, target)
        return FetchResult(jobs=[_job(self.source_id, target, i) for i in range(self.jobs_per)])


def _use(monkeypatch, *connectors):
    by_id = {c.source_id: c for c in connectors}
    monkeypatch.setattr(runmod, "get_connector", lambda sid: by_id[sid])


# --- writes ----------------------------------------------------------------------------------------------------


def test_two_threads_upsert_concurrently(tmp_path):
    path = tmp_path / "j.db"
    migrate(connect(path))
    errors = []

    def writer(src):
        conn = store.configure_writer(connect(path))
        conn.execute("INSERT OR IGNORE INTO sources(id, kind) VALUES (?, 'ats')", (src,))
        try:
            for b in range(20):
                jobs = [normalize(_job(src, f"b{b}", i)) for i in range(10)]
                store.retry_locked(conn, store.upsert_jobs, conn, jobs)
        except Exception as e:  # pragma: no cover - the assertion below reports it
            errors.append(e)
        finally:
            conn.close()

    threads = [threading.Thread(target=writer, args=(f"src{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    conn = connect(path)
    assert conn.execute("SELECT count(*) FROM job_sources").fetchone()[0] == 400


def test_parallel_sources_in_one_process_never_fail_on_lock(tmp_path, monkeypatch):
    path = tmp_path / "j.db"
    migrate(connect(path))
    a = FakeAts("fa", [f"a{i}" for i in range(30)], jobs_per=5)
    b = FakeAts("fb", [f"b{i}" for i in range(30)], jobs_per=5)
    _use(monkeypatch, a, b)
    outs = {}

    def one(sid):
        conn = connect(path)
        outs[sid] = runmod.run_source(conn, sid, client=PoliteClient(min_interval=0), workers=4)
        conn.close()

    threads = [threading.Thread(target=one, args=(s,)) for s in ("fa", "fb")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outs["fa"]["ok_targets"] == 30 and outs["fb"]["ok_targets"] == 30
    assert connect(path).execute("SELECT count(*) FROM jobs").fetchone()[0] == 300


def test_lock_held_by_another_process_is_retried_not_fatal(tmp_path, monkeypatch):
    path = tmp_path / "j.db"
    migrate(connect(path))
    monkeypatch.setattr(store, "BUSY_TIMEOUT_MS", 100)
    monkeypatch.setattr(store, "LOCK_BACKOFF_S", (0.3, 0.3, 0.3))
    holder = connect(path)
    holder.execute("BEGIN IMMEDIATE")
    released = threading.Event()

    def release():
        time.sleep(0.5)
        holder.execute("COMMIT")
        released.set()

    threading.Thread(target=release).start()
    a = FakeAts("fa", ["a1", "a2"])
    _use(monkeypatch, a)
    out = runmod.run_source(connect(path), "fa", client=PoliteClient(min_interval=0))
    released.wait(2)
    assert out["ok_targets"] == 2 and out["error_targets"] == 0 and out["new"] == 4


def test_a_target_whose_write_keeps_failing_does_not_stop_the_source(tmp_path, monkeypatch):
    conn = _db(tmp_path)
    real = store.upsert_jobs

    def flaky(conn_, jobs, seen_at=None):
        if jobs and jobs[0].external_id.startswith("bad:"):
            raise sqlite3.OperationalError("database is locked")
        return real(conn_, jobs, seen_at=seen_at)

    monkeypatch.setattr(runmod, "upsert_jobs", flaky)
    monkeypatch.setattr(store, "LOCK_BACKOFF_S", (0.0,))
    a = FakeAts("fa", ["ok1", "bad", "ok2"])
    _use(monkeypatch, a)
    out = runmod.run_source(conn, "fa", client=PoliteClient(min_interval=0))
    assert out["ok_targets"] == 2 and out["error_targets"] == 1
    row = conn.execute("SELECT status, error FROM source_runs WHERE target = 'bad'").fetchone()
    assert row["status"] == "error" and "locked" in row["error"]
    assert not conn.execute("SELECT 1 FROM source_runs WHERE status = 'running'").fetchone()


def test_a_bug_in_one_targets_write_fails_only_that_target(tmp_path, monkeypatch):
    conn = _db(tmp_path)
    real = store.upsert_jobs

    def buggy(conn_, jobs, seen_at=None):
        if jobs and jobs[0].external_id.startswith("t3:"):
            raise ValueError("fictional bad row")
        return real(conn_, jobs, seen_at=seen_at)

    monkeypatch.setattr(runmod, "upsert_jobs", buggy)
    _use(monkeypatch, FakeAts("fa", [f"t{i}" for i in range(8)]))
    out = runmod.run_source(conn, "fa", client=PoliteClient(min_interval=0), workers=2)
    assert out["ok_targets"] == 7 and out["error_targets"] == 1
    assert out["errors"] == {"write_failed:ValueError": 1}


def test_upserts_are_written_in_short_batches(tmp_path, monkeypatch):
    conn = _db(tmp_path)
    monkeypatch.setattr(runmod, "WRITE_BATCH", 7)
    sizes = []
    real = store.upsert_jobs

    def spy(conn_, jobs, seen_at=None):
        sizes.append(len(jobs))
        return real(conn_, jobs, seen_at=seen_at)

    monkeypatch.setattr(runmod, "upsert_jobs", spy)
    _use(monkeypatch, FakeAts("fa", ["big"], jobs_per=20))
    out = runmod.run_source(conn, "fa", client=PoliteClient(min_interval=0))
    assert sizes == [7, 7, 6] and out["new"] == 20


# --- memory, counts, budget ------------------------------------------------------------------------------------


def test_in_flight_results_are_bounded(tmp_path, monkeypatch):
    conn = _db(tmp_path)
    alive: list[weakref.ref] = []
    peak = {"n": 0}

    def fetch(client, target):
        gc.collect()
        peak["n"] = max(peak["n"], sum(1 for r in alive if r() is not None))
        res = FetchResult(jobs=[_job("fa", target, 0, desc="x" * 5000)])
        alive.append(weakref.ref(res))
        return res

    _use(monkeypatch, FakeAts("fa", [f"t{i}" for i in range(60)], fetch=fetch))
    out = runmod.run_source(conn, "fa", client=PoliteClient(min_interval=0), workers=3)
    assert out["ok_targets"] == 60
    assert peak["n"] <= 3 + 2 + 1  # the window (+ the one being built), not all 60 boards


def test_http_requests_counted_per_target_with_parallel_workers(tmp_path, monkeypatch):
    conn = _db(tmp_path)
    client = PoliteClient(
        min_interval=0,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
        sleep=lambda s: None,
    )

    def fetch(client_, target):
        for i in range(3):
            client_.get(f"https://{target}.example/{i}")
            time.sleep(0.01)
        return FetchResult(jobs=[])

    _use(monkeypatch, FakeAts("fa", [f"t{i}" for i in range(8)], fetch=fetch))
    out = runmod.run_source(conn, "fa", client=client, workers=4)
    counts = [r[0] for r in conn.execute("SELECT http_requests FROM source_runs WHERE source_id = 'fa'")]
    assert counts == [3] * 8 and out["http_requests"] == 24


def test_time_budget_stops_submitting(tmp_path, monkeypatch):
    conn = _db(tmp_path)
    _use(monkeypatch, FakeAts("fa", [f"t{i}" for i in range(10)]))
    out = runmod.run_source(conn, "fa", client=PoliteClient(min_interval=0), deadline=time.monotonic() - 1)
    assert out["stopped"] == "time budget" and out["ok_targets"] == 0 and out["skipped_targets"] == 10


def test_targets_rotate_least_recently_fetched_first(tmp_path, monkeypatch):
    conn = _db(tmp_path)
    _use(monkeypatch, FakeAts("fa", ["a", "b", "c", "d"]))
    runmod.run_source(conn, "fa", client=PoliteClient(min_interval=0), limit=2)
    order = runmod._order_by_staleness(conn, "fa", ["a", "b", "c", "d"])
    assert order[:2] == ["c", "d"]


# --- 429 per domain inside a run --------------------------------------------------------------------------------


def test_recruitee_domain_block_skips_rest_and_persists_pause(tmp_path):
    conn = _db(tmp_path)
    hits = []

    def handler(request):
        hits.append(request.url.host)
        return httpx.Response(429)

    client = PoliteClient(
        min_interval=0, transport=httpx.MockTransport(handler), sleep=lambda s: None, retry_429=2
    )
    targets = [f"board{i}" for i in range(20)]
    out = runmod.run_source(conn, "recruitee", targets=targets, client=client, workers=1)
    assert out["blocked"] is True and out["error_targets"] == 1
    assert out["skipped_targets"] == 19 and len(hits) == 3  # one board's tries, then nothing
    row = conn.execute("SELECT paused_until, last_error FROM sources WHERE id = 'recruitee'").fetchone()
    assert row["paused_until"] and "recruitee.com" in row["last_error"]
    assert runmod.run_source(conn, "recruitee", targets=targets, client=client)["skipped"] == "paused"


def test_recruitee_429_backs_off_and_resumes(tmp_path):
    conn = _db(tmp_path)
    state = {"n": 0}

    def handler(request):
        state["n"] += 1
        if state["n"] in (3, 4):
            return httpx.Response(429)
        return httpx.Response(200, json={"offers": []})

    client = PoliteClient(
        min_interval=0, transport=httpx.MockTransport(handler), sleep=lambda s: None, retry_429=4
    )
    out = runmod.run_source(conn, "recruitee", targets=[f"b{i}" for i in range(6)], client=client)
    assert out["ok_targets"] == 6 and out["blocked"] is False and out["http_429"] == 2


# --- dead boards and triage ------------------------------------------------------------------------------------


def test_two_consecutive_404s_mark_a_seed_dead(tmp_path, monkeypatch):
    seed_dir = tmp_path / "seeds"
    seed_dir.mkdir()
    (seed_dir / "fakeats.txt").write_text("live\ngone\nflaky\n", encoding="utf-8")
    calls = {"flaky": 0}

    def fetch(client, target):
        if target == "gone":
            return FetchResult(jobs=[], complete=False, error="board not found (404)")
        if target == "flaky":
            calls["flaky"] += 1
            if calls["flaky"] == 2:
                return FetchResult(jobs=[])
            return FetchResult(jobs=[], complete=False, error="board not found (404)")
        return FetchResult(jobs=[_job("fakeats", target, 0)])

    _use(monkeypatch, FakeAts("fakeats", fetch=fetch, seed_dir=seed_dir))
    conn = _db(tmp_path)
    kw = {"client": PoliteClient(min_interval=0), "seed_dir": seed_dir}
    first = runmod.run_source(conn, "fakeats", **kw)
    assert first["dead_marked"] == 0 and first["errors"] == {"http_404": 2}
    second = runmod.run_source(conn, "fakeats", **kw)
    assert second["dead_marked"] == 1  # 'flaky' recovered in between
    assert seeds.load_dead("fakeats", seed_dir) == {"gone"}
    assert seeds.load_seeds("fakeats", seed_dir) == ["live", "flaky"]
    assert "gone" in seeds.load_seeds("fakeats", seed_dir, include_dead=True)
    third = runmod.run_source(conn, "fakeats", **kw)
    assert third["targets"] == 2 and third["dead_marked"] == 0  # flaky: 404, ok, 404 is not two in a row


def test_error_categories_and_triage(tmp_path):
    assert runmod.error_category("board not found (404)") == "http_404"
    assert runmod.error_category("site not found (410)") == "http_410"
    assert (
        runmod.error_category("HTTPStatusError(\"Client error '403 Forbidden' for url 'https://x.example'\")")
        == "http_403"
    )
    assert runmod.error_category("ReadTimeout('timed out')") == "ReadTimeout"
    assert runmod.error_category("SourceBlocked('a.recruitee.com answered 429')") == "http_429"
    conn = _db(tmp_path)
    conn.execute("INSERT INTO sources(id, kind) VALUES ('s', 'ats')")
    for t, err in [
        ("a", "board not found (404)"),
        ("a", "board not found (404)"),
        ("b", "board not found (404)"),
    ]:
        conn.execute(
            "INSERT INTO source_runs(source_id, target, started_at, finished_at, status, error)"
            " VALUES ('s', ?, '2026-10-29T00:00:00Z', '2026-10-29T00:00:01Z', 'error', ?)",
            (t, err),
        )
    tri = runmod.triage_errors(conn)
    assert tri["s"]["errors"] == {"http_404": 3}
    assert tri["s"]["gone_twice"] == 1 and tri["s"]["gone_once"] == 1


# --- logging ---------------------------------------------------------------------------------------------------


def test_log_context_reaches_json_lines():
    rec = logging.LogRecord("joblens.http", logging.WARNING, __file__, 1, "retry", None, None)
    rec.host = "a.recruitee.com"
    with log_context(source="recruitee", target="acme"):
        payload = json.loads(JsonFormatter().format(rec))
    assert (
        payload["source"] == "recruitee"
        and payload["target"] == "acme"
        and payload["host"] == "a.recruitee.com"
    )
    assert "source" not in json.loads(JsonFormatter().format(rec))


def test_setup_cli_logging_is_idempotent():
    root = logging.getLogger()
    before = len(root.handlers)
    level = root.level
    try:
        setup_cli_logging("WARNING")
        setup_cli_logging("WARNING")
        assert len(root.handlers) <= before + 1
    finally:
        for h in [h for h in root.handlers if type(h).__name__ == "_StderrHandler"]:
            root.removeHandler(h)
        root.setLevel(level)


# --- CLI -------------------------------------------------------------------------------------------------------


def test_ingest_group_only_and_max_minutes(tmp_path, monkeypatch, capsys):
    from joblens import cli
    from joblens.config import get_settings

    monkeypatch.setenv("JOBLENS_DB_PATH", str(tmp_path / "cli.db"))
    get_settings.cache_clear()
    seen = []

    def fake_run_source(conn, sid, limit=None, workers=1, deadline=None, **kw):
        seen.append((sid, limit, workers, deadline is not None))
        return {"source": sid}

    monkeypatch.setattr(runmod, "run_source", fake_run_source)
    level = logging.getLogger().level
    try:
        assert (
            cli.main(["ingest-group", "ats", "--only", "recruitee", "--max-minutes", "5", "--limit", "3"])
            == 0
        )
        assert seen == [("recruitee", 3, 4, True)]
        assert json.loads(capsys.readouterr().out.strip()) == {"source": "recruitee"}
        assert cli.main(["ingest-group", "ats", "--only", "themuse"]) == 2  # not in the ats group
    finally:
        get_settings.cache_clear()
        root = logging.getLogger()
        for h in [h for h in root.handlers if type(h).__name__ == "_StderrHandler"]:
            root.removeHandler(h)
        root.setLevel(level)
