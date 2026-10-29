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
