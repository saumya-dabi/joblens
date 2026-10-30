"""Feed API: session/owner checks, items + timing, filters, paging cache. Fictional data, fake embedder."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app
from joblens.match import api as A
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import retrieve as R
from joblens.match.vectors import load_index
from joblens.profile import store
from joblens.profile.models import Preferences, Profile
from tests.test_match_retrieve import FakeEmbedder, make_db

PROFILE = Profile(
    titles=["Senior Backend Engineer"],
    total_years=8,
    seniority="senior",
    skills=["Python", "PostgreSQL", "Kafka"],
    locations=["Austin, TX, USA"],
)  # fictional
PREFS = Preferences(
    target_titles=["Backend Engineer"], countries=["US"], remote_ok=True, seniority=["senior"]
)


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    db = tmp_path / "api.db"
    make_db(db).close()
    fake = FakeEmbedder()
    E.run_embed(db, root=tmp_path / "vectors", embedder=fake, log=lambda **k: None)
    index = load_index(tmp_path / "vectors")
    monkeypatch.setattr(F, "get_index", lambda: index)
    E.set_query_embedder(fake)
    R.clear_meta_cache()
    F.VEC_CACHE.clear()
    A.clear_cache()
    settings = Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app/", JOBLENS_DB_PATH=db)
    with TestClient(create_app(settings)) as client:
        conn = client.app.state.db
        token, sid = store.new_guest_session(conn)
        pid = store.insert_profile(conn, sid, "f" * 64, PROFILE, PREFS, "disabled")
        other_token, other_sid = store.new_guest_session(conn)
        other_pid = store.insert_profile(conn, other_sid, "e" * 64, PROFILE, PREFS, "disabled")
        yield client, token, pid, other_pid
    E.set_query_embedder(None)
    R.clear_meta_cache()
    A.clear_cache()


def test_feed_requires_session_and_ownership(app_env):
    client, token, pid, other_pid = app_env
    assert client.get(f"/api/feed/{pid}").status_code == 401
    client.cookies.set("jl_sid", token)
    assert client.get(f"/api/feed/{other_pid}").status_code == 404
    assert client.get("/api/feed/999999").status_code == 404


def test_feed_returns_ranked_items_with_timing(app_env):
    client, token, pid, _ = app_env
    client.cookies.set("jl_sid", token)
    r = client.get(f"/api/feed/{pid}", params={"limit": 5})
    assert r.status_code == 200
    body = r.json()
    assert body["profile_id"] == pid and len(body["items"]) == 5 and body["total"] >= 5
    scores = [it["score"] for it in body["items"]]
    assert scores == sorted(scores, reverse=True)
    it = body["items"][0]
    assert {"job_id", "score", "components", "evidence", "title", "company_name", "location", "posted_at", "url",
            "retrieval"} <= set(it)  # fmt: skip
    assert {"bm25_ms", "dense_ms", "total_ms", "request_ms"} <= set(body["timing_ms"])
    assert body["cached"] is False
    assert r.headers["cache-control"] == "no-store"
    # page 2 comes from the cache and doesn't overlap page 1
    r2 = client.get(f"/api/feed/{pid}", params={"limit": 5, "offset": 5}).json()
    assert r2["cached"] is True
    assert not {i["job_id"] for i in r2["items"]} & {i["job_id"] for i in body["items"]}


def test_feed_filters(app_env):
    client, token, pid, _ = app_env
    client.cookies.set("jl_sid", token)
    remote = client.get(f"/api/feed/{pid}", params={"remote": "true", "limit": 50}).json()["items"]
    assert remote
    rows = {r["id"]: r["workplace"] for r in client.app.state.db.execute("SELECT id, workplace FROM jobs")}
    assert all(rows[i["job_id"]] == "remote" for i in remote)
    high = client.get(f"/api/feed/{pid}", params={"min_fit": 99.9}).json()
    assert high["total"] == 0 and high["items"] == []
    assert client.get(f"/api/feed/{pid}", params={"seniority": "wizard"}).status_code == 422
    jr = client.get(f"/api/feed/{pid}", params={"seniority": "intern", "limit": 50}).json()["items"]
    sens = {r["id"]: r["seniority"] for r in client.app.state.db.execute("SELECT id, seniority FROM jobs")}
    assert all(sens[i["job_id"]] in {"intern", "junior", None, "unknown"} for i in jr)
    assert client.get(f"/api/feed/{pid}", params={"limit": 0}).status_code == 422
    assert client.get(f"/api/feed/{pid}", params={"source": "bad source!"}).status_code == 422
    assert client.get(f"/api/feed/{pid}", params={"source": "greenhouse"}).json()["items"] == []


def _all_ids(client, pid, **params):
    body = client.get(f"/api/feed/{pid}", params={"limit": 100, **params}).json()
    return body["total"], [i["job_id"] for i in body["items"]]


def test_narrower_filters_never_return_more(app_env, monkeypatch):
    """Regression (run 4 audit: a 14-day filter showed 349 jobs vs 299 with no filter). Retrieval is the union of
    capped channels, so filtering inside retrieval changed the union's size; small caps reproduce it here."""
    client, token, pid, _ = app_env
    client.cookies.set("jl_sid", token)
    bm25, dense = R.bm25_search, R.dense_search
    monkeypatch.setattr(R, "bm25_search", lambda *a, **k: bm25(*a, **{**k, "k": 3}))
    monkeypatch.setattr(R, "dense_search", lambda *a, **k: dense(*a, **{**k, "k": 3, "local_k": 2}))
    A.clear_cache()
    total, ids = _all_ids(client, pid)
    assert total == len(ids) and total > 0
    narrower = [
        {"max_age_days": 3},
        {"max_age_days": 7},
        {"remote": "true"},
        {"remote": "true", "max_age_days": 7},
        {"seniority": "senior"},
        {"min_fit": 30},
    ]
    for params in narrower:
        n, sub = _all_ids(client, pid, **params)
        assert n <= total and set(sub) <= set(ids), params
    # and nested filters nest
    n7, ids7 = _all_ids(client, pid, max_age_days=7)
    n3, ids3 = _all_ids(client, pid, max_age_days=3)
    assert n3 <= n7 and set(ids3) <= set(ids7)


def test_feed_items_carry_card_fields(app_env):
    client, token, pid, _ = app_env
    client.cookies.set("jl_sid", token)
    db = client.app.state.db
    db.execute("INSERT INTO sources(id, kind) VALUES ('greenhouse', 'ats') ON CONFLICT DO NOTHING")
    db.execute(
        "INSERT INTO job_sources(job_id, source_id, external_id, source_url, first_seen_at, last_seen_at)"
        " VALUES (12, 'greenhouse', 'fictional-12', 'https://boards.example.com/12', '2026-01-01T00:00:00Z',"
        " '2026-01-01T00:00:00Z')"
    )
    items = client.get(f"/api/feed/{pid}", params={"limit": 100}).json()["items"]
    by_id = {i["job_id"]: i for i in items}
    hp = by_id[12]  # Fictional Highpay
    assert hp["salary"] == {"min": 170000, "max": 200000, "currency": "USD", "period": "year"}
    assert hp["workplace"] == "onsite" and hp["seniority"] == "senior" and hp["fresh_at"] == hp["posted_at"]
    assert hp["sources"] == [{"id": "greenhouse", "url": "https://boards.example.com/12"}]
    assert hp["yours"] is None
    assert by_id[2]["salary"] is None and by_id[2]["workplace"] == "remote"
    only = client.get(f"/api/feed/{pid}", params={"source": "greenhouse"}).json()
    assert [i["job_id"] for i in only["items"]] == [12] and only["total"] == 1


def test_profile_edit_invalidates_cached_feed(app_env):
    client, token, pid, _ = app_env
    client.cookies.set("jl_sid", token)
    assert client.get(f"/api/feed/{pid}").json()["cached"] is False
    assert client.get(f"/api/feed/{pid}").json()["cached"] is True
    r = client.put(f"/api/profile/{pid}/profile", json={"skills": ["Python", "Go", "Rust"]})
    assert r.status_code == 200
    assert not any(k[0] == pid for k in A._cache)
    body = client.get(f"/api/feed/{pid}").json()
    assert body["cached"] is False
    assert A.invalidate_profile(pid) == 1 and A.invalidate_profile(pid) == 0


def test_rerank_uses_the_filtered_feed(app_env, monkeypatch):
    client, token, pid, _ = app_env
    client.cookies.set("jl_sid", token)
    from joblens.match import rerank_jobs

    seen: dict = {}

    def fake_start(open_conn, profile_id, *, rank_fn, client):
        conn, close = open_conn()
        try:
            row = store.get_rerank_inputs(conn, profile_id)
            prof = Profile.model_validate_json(row["profile_json"])
            prefs = Preferences.model_validate_json(row["preferences_json"])
            seen["ids"] = [r.job_id for r in rank_fn(conn, prof, prefs, None)]
        finally:
            if close:
                conn.close()
        return True, {"status": "queued", "top_n": 10}

    monkeypatch.setattr(rerank_jobs, "start", fake_start)
    r = client.post(f"/api/feed/{pid}/rerank", params={"remote": "true", "max_age_days": 7})
    assert r.status_code == 202
    feed = client.get(f"/api/feed/{pid}", params={"remote": "true", "max_age_days": 7, "limit": 100}).json()
    assert seen["ids"] == [i["job_id"] for i in feed["items"]]
    rows = {r["id"]: r["workplace"] for r in client.app.state.db.execute("SELECT id, workplace FROM jobs")}
    assert seen["ids"] and all(rows[j] == "remote" for j in seen["ids"])
    assert client.post(f"/api/feed/{pid}/rerank", params={"seniority": "wizard"}).status_code == 422
