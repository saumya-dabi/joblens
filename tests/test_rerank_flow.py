"""Stage 3 rerank flow behind the feed API (DR-013), with a fake LLM over httpx.MockTransport (no network).

Covers: upload stores the extracted text (and not on LLM opt-out), POST/GET rerank queued -> running -> done with
evidence-cited requirements, the feed merging `fit`, one job per profile, kill-switch and opt-out fallbacks with no
fabricated requirements, owner checks, and purging text + rerank cache + llm_cache rows on delete-my-data, on the
24 h purge and when the profile is deleted while its job runs. Fictional data only.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from joblens import llm as llm_mod
from joblens.config import Settings
from joblens.db import connect
from joblens.llm import LLMClient
from joblens.main import create_app
from joblens.match import api as A
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import rerank_jobs
from joblens.match import retrieve as R
from joblens.match.jdfit.lines import resume_sha256
from joblens.match.vectors import load_index
from joblens.profile import store
from joblens.profile.api import get_llm_client
from joblens.profile.retention import purge_expired
from tests.test_jdfit_rerank import MATCHES, REQS
from tests.test_jdfit_rerank import RESUME as JD_RESUME
from tests.test_match_api import PREFS, PROFILE
from tests.test_match_retrieve import FakeEmbedder, make_db

RESUME = "FICTIONAL synthetic test resume, not a real person\n" + JD_RESUME  # a header line: ids stay L1..
TOP_N = 3


class FakeGemini:
    """Answers jdfit extraction and match prompts in Gemini's response shape. `gate` (optional) blocks every call
    until set, so a test can observe the queued/running states."""

    def __init__(self, gate: threading.Event | None = None):
        self.gate = gate
        self.calls = 0
        self.lock = threading.Lock()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            self.calls += 1
        if self.gate is not None:
            self.gate.wait(20)
        prompt = json.loads(request.content)["contents"][0]["parts"][0]["text"]
        data = REQS if "Extract the hiring requirements" in prompt else MATCHES
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(data)}]}}]}
        )


@pytest.fixture
def env(tmp_path, monkeypatch):
    """(make_client(fake, **settings) -> (TestClient, token, profile id), db path). One session + profile per
    client; the profile carries the fictional resume text."""
    db = tmp_path / "rerank.db"
    make_db(db).close()
    fake = FakeEmbedder()
    E.run_embed(db, root=tmp_path / "vectors", embedder=fake, log=lambda **k: None)
    index = load_index(tmp_path / "vectors")
    monkeypatch.setattr(F, "get_index", lambda: index)
    monkeypatch.setenv("JOBLENS_RERANK_TOP_N", str(TOP_N))
    E.set_query_embedder(fake)
    R.clear_meta_cache()
    F.VEC_CACHE.clear()
    A.clear_cache()
    llm_mod.reset_cooldowns()
    opened: list[TestClient] = []

    def make_client(llm: FakeGemini, *, use_llm: bool = True, **settings_kw):
        settings = Settings(
            PUBLIC_BASE_URL="https://getjoblens.vercel.app", JOBLENS_DB_PATH=db, **settings_kw
        )
        app = create_app(settings)
        app.dependency_overrides[get_llm_client] = lambda: LLMClient(
            "gemini:fake-model",
            enabled=settings.llm_enabled,
            keys={"gemini": "k"},
            transport=httpx.MockTransport(llm),
        )
        client = TestClient(app, base_url="https://testserver")
        client.__enter__()
        opened.append(client)
        conn = client.app.state.db
        token, sid = store.new_guest_session(conn)
        pid = store.insert_profile(
            conn, sid, "f" * 64, PROFILE, PREFS, "disabled", resume_text=RESUME, use_llm=use_llm
        )
        client.cookies.set("jl_sid", token)
        return client, token, pid

    yield make_client, db
    assert rerank_jobs.wait_idle(30)
    for c in opened:
        c.__exit__(None, None, None)
    E.set_query_embedder(None)
    R.clear_meta_cache()
    A.clear_cache()


def rows(db, sql, args=()):
    c = connect(db)
    try:
        return [dict(r) for r in c.execute(sql, args)]
    finally:
        c.close()


def timed(fn, *a, **kw):
    t = time.perf_counter()
    r = fn(*a, **kw)
    assert time.perf_counter() - t < 2.0, "requests must return quickly; only the background job waits"
    return r


def poll_done(client, pid, timeout=20.0) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        body = timed(client.get, f"/api/feed/{pid}/rerank").json()
        if body["status"] not in ("queued", "running"):
            return body
        time.sleep(0.05)
    raise AssertionError("rerank did not finish")


def test_upload_stores_extracted_text_only_with_llm_allowed(env):
    make_client, db = env
    client, _, _ = make_client(FakeGemini())
    files = {"file": ("resume.txt", RESUME.encode(), "text/plain")}
    pid = client.post("/api/profile", files=files).json()["profile_id"]
    row = rows(db, "SELECT resume_text, resume_text_sha256, use_llm FROM profiles WHERE id = ?", (pid,))[0]
    assert "Shipped a RAG support assistant" in row["resume_text"]
    assert row["resume_text_sha256"] == resume_sha256(row["resume_text"]) and row["use_llm"] == 1
    pid2 = client.post("/api/profile", files=files, data={"use_llm": "0"}).json()["profile_id"]
    row = rows(db, "SELECT resume_text, resume_text_sha256, use_llm FROM profiles WHERE id = ?", (pid2,))[0]
    assert row == {"resume_text": None, "resume_text_sha256": None, "use_llm": 0}  # opt-out: text not kept


def test_rerank_flow_queued_running_done_and_feed_merge(env):
    make_client, db = env
    gate = threading.Event()
    fake = FakeGemini(gate)
    client, _, pid = make_client(fake)

    feed = timed(client.get, f"/api/feed/{pid}", params={"limit": 5}).json()
    assert feed["rerank"] == {"status": "none", "start": f"/api/feed/{pid}/rerank"}
    assert all(it["fit"] is None for it in feed["items"])
    assert timed(client.get, f"/api/feed/{pid}/rerank").json()["status"] == "none"

    r = timed(client.post, f"/api/feed/{pid}/rerank")
    assert r.status_code == 202, r.text
    assert r.json()["started"] is True and r.json()["status"] == "queued" and r.json()["top_n"] == TOP_N
    # while the LLM is blocked the job is queued/running with nothing done, and a second POST doesn't start another
    st = timed(client.get, f"/api/feed/{pid}/rerank").json()
    assert st["status"] in ("queued", "running") and st["n_done"] == 0 and st["poll_after_ms"] == 2000
    again = timed(client.post, f"/api/feed/{pid}/rerank")
    assert again.status_code == 202 and again.json()["started"] is False
    gate.set()

    body = poll_done(client, pid)
    assert body["status"] == "done" and body["n_done"] == body["n_total"] == TOP_N
    assert body["finished_at"] and body["started_at"] and body["poll_after_ms"] is None
    stage2 = [it["stage2_score"] for it in body["items"]]
    assert stage2 == sorted(stage2, reverse=True)
    for it in body["items"]:
        fit = it["fit"]
        assert fit["source"] == "llm" and it["title"]
        assert (fit["score"], fit["band"], fit["capped"]) == (60, "Medium", False)
        verdicts = [(q["verdict"], q["evidence_line_id"]) for q in fit["requirements"]]
        assert verdicts == [("strong", "L1"), ("gap", None), ("strong", "L3")]  # hallucinated L77 revoked
        assert fit["requirements"][0]["evidence_text"].startswith("Shipped a RAG support assistant")
        assert fit["requirements"][1]["evidence_text"] is None
    n_calls = fake.calls
    assert 2 <= n_calls <= 2 * TOP_N  # jobs with identical JDs may share llm_cache rows

    # cache rows hold no resume text; the job recorded the llm_cache keys it wrote (match prompts)
    mc = rows(db, "SELECT result_json FROM match_cache WHERE stage = 'rerank'")
    assert len(mc) == TOP_N and all("Shipped a RAG" not in m["result_json"] for m in mc)
    keys = json.loads(rows(db, "SELECT llm_keys_json FROM rerank_jobs")[0]["llm_keys_json"])
    assert keys and len(rows(db, "SELECT * FROM llm_cache WHERE kind = 'profile'")) >= 1

    # a reload of the feed shows the reranked fits on the top items
    feed = timed(client.get, f"/api/feed/{pid}", params={"limit": 5}).json()
    assert feed["rerank"]["status"] == "done" and feed["rerank"]["n_done"] == TOP_N
    reranked = [it for it in feed["items"] if it["fit"]]
    assert {it["job_id"] for it in reranked} == {it["job_id"] for it in body["items"]}
    assert all(it["fit"]["source"] == "llm" for it in reranked)

    # re-running is served from match_cache: no new LLM calls
    assert timed(client.post, f"/api/feed/{pid}/rerank").json()["started"] is True
    body2 = poll_done(client, pid)
    assert body2["status"] == "done" and fake.calls == n_calls
    assert all(it["fit"]["cached"] for it in body2["items"])


def test_fallback_when_llm_disabled_no_fabricated_requirements(env):
    make_client, db = env
    fake = FakeGemini()
    client, _, pid = make_client(fake, JOBLENS_LLM_ENABLED=False)
    assert timed(client.post, f"/api/feed/{pid}/rerank").status_code == 202
    body = poll_done(client, pid)
    assert body["status"] == "fallback" and body["n_done"] == body["n_total"] == TOP_N
    for it in body["items"]:
        fit = it["fit"]
        assert fit["source"] == "fallback" and fit["requirements"] == [] and fit["note"] == "llm disabled"
        assert fit["score"] == round(it["stage2_score"]) and fit["capped"] is False
    assert fake.calls == 0
    assert rows(db, "SELECT * FROM match_cache") == []  # fallbacks are never cached


def test_fallback_when_user_opted_out(env):
    make_client, _ = env
    fake = FakeGemini()
    client, _, pid = make_client(fake, use_llm=False)
    timed(client.post, f"/api/feed/{pid}/rerank")
    body = poll_done(client, pid)
    assert body["status"] == "fallback" and fake.calls == 0
    assert {it["fit"]["note"] for it in body["items"]} == {"llm opted out"}


def test_owner_checks(env):
    make_client, _ = env
    client, _, pid = make_client(FakeGemini())
    other, _, other_pid = make_client(FakeGemini())
    assert other.post(f"/api/feed/{pid}/rerank").status_code == 404
    assert other.get(f"/api/feed/{pid}/rerank").status_code == 404
    assert client.get(f"/api/feed/{other_pid}/rerank").status_code == 404
    anon = TestClient(client.app, base_url="https://testserver")
    assert anon.post(f"/api/feed/{pid}/rerank").status_code == 401
    assert anon.get(f"/api/feed/{pid}/rerank").status_code == 401
    assert client.get(f"/api/feed/{pid}/rerank").json()["status"] == "none"  # nothing was started


def _run_to_done(client, pid):
    timed(client.post, f"/api/feed/{pid}/rerank")
    assert poll_done(client, pid)["status"] == "done"


def _assert_gone(db):
    assert rows(db, "SELECT * FROM profiles") == []
    assert rows(db, "SELECT * FROM rerank_jobs") == []
    assert rows(db, "SELECT * FROM match_cache WHERE stage = 'rerank'") == []
    assert rows(db, "SELECT * FROM llm_cache WHERE kind = 'profile'") == []


def test_delete_me_removes_text_and_rerank_cache(env):
    make_client, db = env
    client, _, pid = make_client(FakeGemini())
    _run_to_done(client, pid)
    n_profile_llm = len(rows(db, "SELECT * FROM llm_cache WHERE kind = 'profile'"))
    r = client.delete("/api/me")
    assert r.status_code == 200
    d = r.json()["deleted"]
    assert d["profiles"] == 1 and d["rerank_cache"] == TOP_N and d["llm_cache"] == n_profile_llm
    _assert_gone(db)
    assert (
        rows(db, "SELECT COUNT(*) AS n FROM llm_cache WHERE kind = 'jdfit_req'")[0]["n"] >= 1
    )  # JD-only cache


def test_delete_me_keeps_cache_shared_with_another_live_profile(env):
    make_client, db = env
    client, _, pid = make_client(FakeGemini())
    other, _, other_pid = make_client(FakeGemini())  # same fictional text, different session
    _run_to_done(client, pid)
    assert client.delete("/api/me").json()["deleted"]["rerank_cache"] == 0
    assert len(rows(db, "SELECT * FROM match_cache WHERE stage = 'rerank'")) == TOP_N
    d = other.delete("/api/me").json()["deleted"]
    assert d["profiles"] == 1 and d["rerank_cache"] == TOP_N  # the last profile with that text takes the rows
    _assert_gone(db)


def test_24h_purge_sweeps_orphan_rerank_rows(env):
    make_client, db = env
    client, _, pid = make_client(FakeGemini())
    _run_to_done(client, pid)
    c = connect(db)
    try:  # simulate rows left by a run that outlived its profile (no profile has that text hash any more)
        c.execute("UPDATE profiles SET resume_text_sha256 = 'x' WHERE id = ?", (pid,))
        c.execute("UPDATE rerank_jobs SET resume_text_sha256 = 'x'")
        assert purge_expired(c)["rerank_cache"] == 0  # younger than 24 h: kept
        c.execute("UPDATE match_cache SET created_at = '2000-01-01T00:00:00Z'")
        assert purge_expired(c)["rerank_cache"] == TOP_N
    finally:
        c.close()


def test_24h_purge_removes_text_and_rerank_cache(env):
    make_client, db = env
    client, _, pid = make_client(FakeGemini())
    _run_to_done(client, pid)
    c = connect(db)
    try:
        assert purge_expired(c)["profiles"] == 0
        out = purge_expired(c, now=store.now_utc() + timedelta(hours=24, minutes=1))
        assert out["profiles"] == 1 and out["sessions"] == 1 and out["rerank_cache"] == TOP_N
        assert out["llm_cache"] >= 1
    finally:
        c.close()
    _assert_gone(db)


def test_profile_deleted_while_job_runs_leaves_nothing(env):
    make_client, db = env
    gate = threading.Event()
    client, _, pid = make_client(FakeGemini(gate))
    timed(client.post, f"/api/feed/{pid}/rerank")
    assert client.delete("/api/me").json()["deleted"]["profiles"] == 1
    gate.set()
    assert rerank_jobs.wait_idle(30)
    _assert_gone(db)


def test_top_n_setting_is_clamped(monkeypatch):
    monkeypatch.setenv("JOBLENS_RERANK_TOP_N", "500")
    assert rerank_jobs.top_n_setting() == rerank_jobs.MAX_TOP_N
    monkeypatch.setenv("JOBLENS_RERANK_TOP_N", "x")
    assert rerank_jobs.top_n_setting() == rerank_jobs.DEFAULT_TOP_N
    monkeypatch.delenv("JOBLENS_RERANK_TOP_N")
    assert rerank_jobs.top_n_setting() == 10
