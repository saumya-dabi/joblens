"""Job detail: fields, source badges, visibility, private-job ownership, the per-profile Stage 2 breakdown (equal to
the feed's score) and the cached Stage 3 fit. Fictional data, fake embedder, no LLM calls.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from joblens.config import get_settings
from joblens.jobs.detail import job_detail
from joblens.main import create_app
from joblens.match import api as A
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import retrieve as R
from joblens.match.jdfit.engine import PROMPT_VERSION
from joblens.match.jdfit.lines import resume_lines, resume_sha256
from joblens.match.retrieve import FeedOptions
from joblens.match.vectors import load_index
from joblens.profile import store as pstore
from joblens.tracker import store as T
from joblens.tracker.store import Owner
from tests.test_match_api import PREFS, PROFILE
from tests.test_match_retrieve import NOW, FakeEmbedder, make_db

RESUME = (
    "FICTIONAL synthetic test resume, not a real person\n"
    "Senior Backend Engineer - Fictional Corp | 2018 - Present\n"
    "- Built Python services on PostgreSQL and Kafka for 8 years\n"
)


@pytest.fixture
def env(tmp_path, monkeypatch):
    db_path = tmp_path / "detail.db"
    monkeypatch.setenv("JOBLENS_DB_PATH", str(db_path))
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://getjoblens.vercel.app")
    get_settings.cache_clear()
    conn = make_db(db_path)
    fake = FakeEmbedder()
    E.run_embed(db_path, root=tmp_path / "vectors", embedder=fake, log=lambda **k: None)
    index = load_index(tmp_path / "vectors")
    monkeypatch.setattr(F, "get_index", lambda: index)
    E.set_query_embedder(fake)
    R.clear_meta_cache()
    F.VEC_CACHE.clear()
    A.clear_cache()
    ids = {r["company_name"]: r["id"] for r in conn.execute("SELECT id, company_name FROM jobs")}
    conn.execute("INSERT INTO sources(id, kind) VALUES ('greenhouse', 'ats'), ('himalayas', 'aggregator')")
    alpha = ids["Fictional Alpha"]
    conn.execute(
        "INSERT INTO job_sources(job_id, source_id, external_id, source_url, gone_at) VALUES"
        " (?, 'greenhouse', 'gh-1', 'https://boards.example.com/alpha/1', NULL),"
        " (?, 'himalayas', 'hm-1', 'https://himalayas.example.com/alpha', '2026-10-01T00:00:00Z')",
        (alpha, alpha),
    )
    token, sid = pstore.new_guest_session(conn)
    pid = pstore.insert_profile(conn, sid, "f" * 64, PROFILE, PREFS, "disabled", resume_text=RESUME)
    me = Owner(session_id=sid, user_id=None)
    other_token, other_sid = pstore.new_guest_session(conn)
    other_pid = pstore.insert_profile(conn, other_sid, "e" * 64, PROFILE, PREFS, "disabled")
    yield {
        "conn": conn,
        "db_path": db_path,
        "ids": ids,
        "index": index,
        "fake": fake,
        "token": token,
        "pid": pid,
        "me": me,
        "other_pid": other_pid,
    }
    conn.close()
    E.set_query_embedder(None)
    R.clear_meta_cache()
    F.VEC_CACHE.clear()
    A.clear_cache()
    get_settings.cache_clear()


def test_public_job_fields_sources_and_visibility(env):
    conn, ids = env["conn"], env["ids"]
    d = job_detail(conn, ids["Fictional Alpha"])
    assert d is not None
    for k in ("title", "company_name", "location_raw", "city", "country_code", "workplace", "employment_type",
              "seniority", "salary_min", "salary_max", "salary_currency", "salary_period", "posted_at",
              "first_seen_at", "closed_at", "applicant_count", "apply_url", "description_text"):  # fmt: skip
        assert k in d, k
    assert d["title"] == "Senior Backend Engineer" and d["city"] == "Austin"
    assert d["apply_url"].startswith("https://example.com/jobs/")
    assert d["visible"] is True and d["private"] is False and d["age_days"] is not None
    assert d["sources"] == [
        {"source_id": "greenhouse", "source_url": "https://boards.example.com/alpha/1", "gone": False},
        {"source_id": "himalayas", "source_url": "https://himalayas.example.com/alpha", "gone": True},
    ]
    assert d["score"] is None and d["fit"] is None and d["profile_id"] is None and d["saved"] is None

    # the same posting listed twice by one board (two external ids, one URL) is one badge, live while either is
    conn.execute(
        "INSERT INTO job_sources(job_id, source_id, external_id, source_url, gone_at) VALUES"
        " (?, 'greenhouse', 'gh-1-dup', 'https://boards.example.com/alpha/1', '2026-10-02T00:00:00Z')",
        (ids["Fictional Alpha"],),
    )
    badges = job_detail(conn, ids["Fictional Alpha"])["sources"]
    assert [(b["source_id"], b["gone"]) for b in badges] == [("greenhouse", False), ("himalayas", True)]

    assert job_detail(conn, ids["Fictional Closed"])["visible"] is False
    assert job_detail(conn, ids["Fictional Stale"])["visible"] is False
    assert job_detail(conn, 999_999) is None


def test_private_job_only_for_its_owner(env):
    conn, pid = env["conn"], env["ids"]["Fictional Private"]
    assert job_detail(conn, pid) is None
    assert job_detail(conn, pid, owner=env["me"]) is None
    assert job_detail(conn, pid, owner=Owner(session_id=None, user_id=8)) is None
    d = job_detail(conn, pid, owner=Owner(session_id=None, user_id=7))
    assert d is not None and d["private"] is True


def test_score_matches_the_feed(env):
    conn = env["conn"]
    ranked = F.rank_all(
        conn, PROFILE, PREFS, now=NOW, options=FeedOptions(), embedder=env["fake"], index=env["index"],
        diversity=False,
    )  # fmt: skip
    assert len(ranked) >= 5
    for r in ranked:
        d = job_detail(conn, r.job_id, profile_id=env["pid"], owner=env["me"], now=NOW, llm_enabled=True)
        sc = d["score"]
        assert sc["score"] == pytest.approx(r.score), r.title
        assert sc["components"] == r.components
        assert sc["evidence"]["matched_skills"] == r.evidence["matched_skills"]
        assert sc["filtered_out"] == []
    top = job_detail(conn, ranked[0].job_id, profile_id=env["pid"], owner=env["me"], now=NOW)["score"]
    assert set(top["weights"]) == set(top["components"])
    assert top["evidence"]["title_sim"] is not None


def test_score_matches_the_feed_with_seniority_words_in_target_titles(env):
    """Stage 2 compares job titles with the targets' role titles (seniority words removed, feed.role_title); the
    detail page must use the same per-target cosines, or its score drifts from the feed card's."""
    conn = env["conn"]
    prefs = PREFS.model_copy(update={"target_titles": ["Senior Backend Engineer", "Sr. Data Engineer II"]})
    profile = PROFILE.model_copy(update={"titles": ["Senior Backend Engineer", "Junior Platform Engineer"]})
    sid = pstore.new_guest_session(conn)[1]
    pid = pstore.insert_profile(conn, sid, "d" * 64, profile, prefs, "disabled", resume_text=RESUME)
    me = Owner(session_id=sid, user_id=None)
    assert F.role_query_texts(profile, prefs) != F.title_query_texts(profile, prefs)  # the case under test
    ranked = F.rank_all(
        conn, profile, prefs, now=NOW, options=FeedOptions(), embedder=env["fake"], index=env["index"],
        diversity=False,
    )  # fmt: skip
    assert len(ranked) >= 5
    for r in ranked:
        sc = job_detail(conn, r.job_id, profile_id=pid, owner=me, now=NOW)["score"]
        assert sc["score"] == pytest.approx(r.score), r.title
        assert sc["components"] == r.components, r.title
        assert sc["evidence"].get("title_sim") == r.evidence.get("title_sim"), r.title


def test_score_reports_hard_filter_failures(env):
    conn, ids = env["conn"], env["ids"]
    d = job_detail(conn, ids["Fictional Gamma"], profile_id=env["pid"], owner=env["me"], now=NOW)  # DE job
    assert d["score"] is not None and "country" in " ".join(d["score"]["filtered_out"])
    d = job_detail(conn, ids["Fictional Closed"], profile_id=env["pid"], owner=env["me"], now=NOW)
    assert "closed" in d["score"]["filtered_out"]


def test_foreign_or_missing_profile_gets_no_score(env):
    conn, alpha = env["conn"], env["ids"]["Fictional Alpha"]
    d = job_detail(conn, alpha, profile_id=env["other_pid"], owner=env["me"])
    assert d is not None and d["profile_id"] is None and d["score"] is None and d["fit"] is None
    assert job_detail(conn, alpha, profile_id=env["pid"], owner=None)["score"] is None
    assert job_detail(conn, alpha, profile_id=424242, owner=env["me"])["score"] is None


def _rerank_row(conn, pid, results: dict, stage2: dict):
    conn.execute(
        "INSERT OR REPLACE INTO rerank_jobs(profile_id, resume_text_sha256, status, top_n, job_ids_json,"
        " stage2_json, results_json, n_done, n_total, finished_at) VALUES (?, ?, 'done', 10, ?, ?, ?, ?, ?,"
        " strftime('%Y-%m-%dT%H:%M:%SZ','now'))",
        (pid, resume_sha256(RESUME), json.dumps(list(results)), json.dumps(stage2), json.dumps(results),
         len(results), len(results)),
    )  # fmt: skip


def _cache_llm_fit(conn, job_id: int, line_id: str):
    payload = {
        "v": PROMPT_VERSION,
        "score": 82,
        "band": "strong",
        "capped": False,
        "must_gaps": [],
        "models": ["fake-model"],
        "requirements": [
            {"text": "FICTIONAL: 5+ years of Python", "must": True, "category": "skill", "verdict": "met",
             "evidence_line_id": line_id, "reason": "FICTIONAL reason"},
            {"text": "FICTIONAL: Go", "must": False, "category": "skill", "verdict": "gap",
             "evidence_line_id": None, "reason": "not in resume"},
        ],
    }  # fmt: skip
    conn.execute(
        "INSERT INTO match_cache(resume_sha256, job_id, stage, result_json) VALUES (?, ?, 'rerank', ?)",
        (resume_sha256(RESUME), job_id, json.dumps(payload)),
    )


def test_fit_from_rerank_and_from_match_cache(env):
    conn, ids, pid, me = env["conn"], env["ids"], env["pid"], env["me"]
    alpha, beta, delta = ids["Fictional Alpha"], ids["Fictional Beta"], ids["Fictional Delta"]
    d = job_detail(conn, alpha, profile_id=pid, owner=me)
    assert d["fit"] is None and d["rerank"] == {"status": "none"}

    line = next(ln for ln in resume_lines(RESUME) if "Python services" in ln.text)
    _cache_llm_fit(conn, alpha, line.id)
    _rerank_row(
        conn,
        pid,
        {str(alpha): {"source": "llm", "score": 82, "band": "strong", "cached": False},
         str(beta): {"source": "fallback", "score": 61, "band": "fair", "note": "llm disabled"}},
        {str(alpha): 75.0, str(beta): 61.0},
    )  # fmt: skip
    d = job_detail(conn, alpha, profile_id=pid, owner=me, llm_enabled=True)
    fit = d["fit"]
    assert d["rerank"]["status"] == "done"
    assert fit["source"] == "llm" and fit["score"] == 82
    met = fit["requirements"][0]
    assert met["verdict"] == "met" and met["evidence_text"] == line.text
    assert fit["requirements"][1]["evidence_text"] is None

    fb = job_detail(conn, beta, profile_id=pid, owner=me, llm_enabled=True)["fit"]
    assert fb["source"] == "fallback" and fb["score"] == 61 and fb["requirements"] == []

    # kill switch: the cached LLM result is not served
    off = job_detail(conn, alpha, profile_id=pid, owner=me, llm_enabled=False)["fit"]
    assert off["source"] == "fallback"

    # a job outside the latest top N, reranked earlier for the same resume text: served from match_cache
    _cache_llm_fit(conn, delta, line.id)
    d = job_detail(conn, delta, profile_id=pid, owner=me, llm_enabled=True)
    assert d["fit"]["source"] == "llm" and d["fit"]["cached"] is True


def test_saved_status_on_detail(env):
    conn, alpha, me = env["conn"], env["ids"]["Fictional Alpha"], env["me"]
    T.save_job(conn, me, alpha, "applied")
    assert job_detail(conn, alpha, owner=me)["saved"] == "applied"
    assert job_detail(conn, alpha)["saved"] is None


def test_api_job_detail(env):
    ids, pid = env["ids"], env["pid"]
    with TestClient(create_app(get_settings()), base_url="https://testserver") as client:
        alpha = ids["Fictional Alpha"]
        r = client.get(f"/api/jobs/{alpha}")
        assert (
            r.status_code == 200
            and r.json()["title"] == "Senior Backend Engineer"
            and r.json()["score"] is None
        )
        assert client.get("/api/jobs/999999").status_code == 404
        assert client.get(f"/api/jobs/{ids['Fictional Private']}").status_code == 404
        assert client.get(f"/api/jobs/{alpha}", params={"profile_id": pid}).status_code == 401
        client.cookies.set("jl_sid", env["token"])
        r = client.get(f"/api/jobs/{alpha}", params={"profile_id": pid})
        assert r.status_code == 200
        body = r.json()
        assert body["profile_id"] == pid and 0 <= body["score"]["score"] <= 100
        assert set(body["score"]["components"]) == {"title", "skills", "seniority", "location", "freshness",
                                                    "salary", "competition"}  # fmt: skip
        assert client.get(f"/api/jobs/{alpha}", params={"profile_id": env["other_pid"]}).status_code == 404
        assert client.get(f"/api/jobs/{ids['Fictional Private']}").status_code == 404


def test_guest_private_job_only_for_its_session(env):
    """P6: a guest's private job (owner_user_id = 0 sentinel + owner_session_id) is visible to that session only."""
    from joblens.ingest.models import RawJob
    from joblens.profile.store import new_guest_session
    from joblens.userjobs.store import Owner as UOwner
    from joblens.userjobs.store import add_user_job

    conn = env["conn"]
    _, sid = new_guest_session(conn)
    raw = RawJob(
        source_id="x", external_id="fictional-1", title="Backend Engineer", company_name="Fictional Pasted Co",
        apply_url="https://careers.example.org/fictional/1", description_html="<p>FICTIONAL.</p>",
    )  # fmt: skip
    jid = add_user_job(conn, UOwner(session_id=sid), raw, via="paste", platform="web").job_id
    assert job_detail(conn, jid) is None
    assert job_detail(conn, jid, owner=env["me"]) is None
    assert job_detail(conn, jid, owner=Owner(session_id=None, user_id=0)) is None
    d = job_detail(conn, jid, owner=Owner(session_id=sid, user_id=None))
    assert d is not None and d["private"] is True and d["yours"]["via"] == "paste"
