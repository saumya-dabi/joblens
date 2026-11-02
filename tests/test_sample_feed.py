"""Public sample feed /jobs/sample (S6 option B, docs/design/S6_FEED_SEO.md): a cookie-free, indexable ranked feed
for the FICTIONAL sample resume (joblens/web/demo_resume.txt), cached server-side. Synthetic index from
test_match_retrieve; no real person's data."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app
from joblens.match import api as A
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import retrieve as R
from joblens.match.vectors import load_index
from joblens.ops.vercel import PUBLIC_PATHS, vercel_json
from joblens.web import demo as D
from joblens.web import sample as S
from joblens.web import stats as web_stats
from tests.test_match_retrieve import FakeEmbedder, make_db

BASE = "https://getjoblens.vercel.app"


@pytest.fixture
def client(tmp_path, monkeypatch):
    db = tmp_path / "sample.db"
    make_db(db).close()
    fake = FakeEmbedder()
    E.run_embed(db, root=tmp_path / "vectors", embedder=fake, log=lambda **k: None)
    index = load_index(tmp_path / "vectors")
    monkeypatch.setattr(F, "get_index", lambda: index)
    E.set_query_embedder(fake)
    R.clear_meta_cache()
    F.VEC_CACHE.clear()
    A.clear_cache()
    web_stats.clear()
    D.limiter.reset()
    S.clear_cache()
    settings = Settings(PUBLIC_BASE_URL=BASE + "/", JOBLENS_DB_PATH=db, JOBLENS_LLM_ENABLED=False)
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        yield c
    E.set_query_embedder(None)
    R.clear_meta_cache()
    A.clear_cache()
    S.clear_cache()


def _count(client, table: str) -> int:
    return client.app.state.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_sample_feed_is_public_and_creates_no_session(client):
    sessions, profiles = _count(client, "sessions"), _count(client, "profiles")
    r = client.get(S.PATH, follow_redirects=False)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert "set-cookie" not in r.headers
    assert _count(client, "sessions") == sessions and _count(client, "profiles") == profiles
    assert not client.cookies
    assert client.head(S.PATH).status_code == 200


def test_sample_feed_shows_ranked_cards_banner_and_ctas(client):
    html = client.get(S.PATH).text
    assert "Sample feed for a fictional resume." in html and "Upload yours to rank jobs for you." in html
    assert 'href="/start"' in html and 'href="/demo"' in html
    cards = re.findall(r'<li class="job[^"]*" id="job-(\d+)"', html)
    assert cards, "the sample resume should match jobs in the synthetic index"
    # links go to the public job pages, never to a private profile
    for jid in cards:
        assert f'href="/jobs/{jid}"' in html
    assert "?p=" not in html and "/p/" not in html
    assert "/saved/" not in html  # no save buttons without a session
    assert "estimate" in html  # the real feed's card partial


def test_sample_feed_is_indexable_with_full_seo(client):
    html = client.get(S.PATH).text
    assert 'name="robots"' not in html  # no noindex
    assert f'<link rel="canonical" href="{BASE}{S.PATH}">' in html
    title = re.search(r"<title>(.*?)</title>", html).group(1)
    assert "Sample" in title and title != "JobLens: every job board, one lens"
    desc = re.search(r'<meta name="description" content="([^"]+)"', html).group(1)
    assert "fictional" in desc and len(desc) <= 200
    assert f'<meta property="og:url" content="{BASE}{S.PATH}">' in html
    assert '<meta property="og:title" content="Sample' in html
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1))
    assert ld["@type"] == "ItemList"
    cards = re.findall(r'<li class="job[^"]*" id="job-(\d+)"', html)
    assert [e["url"] for e in ld["itemListElement"]] == [f"{BASE}/jobs/{j}" for j in cards]
    assert [e["position"] for e in ld["itemListElement"]] == list(range(1, len(cards) + 1))


def test_sample_feed_is_in_sitemap_robots_and_vercel_public_paths(client):
    root = ET.fromstring(client.get("/sitemap.xml").content)
    locs = [e.text for e in root.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert f"{BASE}{S.PATH}" in locs
    disallow = [
        ln.split(":", 1)[1].strip()
        for ln in client.get("/robots.txt").text.splitlines()
        if ln.lower().startswith("disallow:")
    ]
    assert disallow and not any(S.PATH.startswith(d) for d in disallow)
    assert S.PATH in PUBLIC_PATHS
    cfg = vercel_json("https://abc.trycloudflare.com")
    values = [
        h["value"]
        for rule in cfg["headers"]
        if re.compile("^" + rule["source"] + "$").match(S.PATH)
        for h in rule["headers"]
    ]
    assert values == ["all"]
    assert 'href="/jobs/sample"' in client.get("/").text  # footer link


def test_job_detail_route_still_works_next_to_sample(client):
    html = client.get(S.PATH).text
    jid = re.search(r'id="job-(\d+)"', html).group(1)
    assert client.get(f"/jobs/{jid}").status_code == 200
    assert client.get("/jobs/999999").status_code == 404


def test_sample_ranking_is_cached_and_refreshed_at_most_once_per_ttl(client, monkeypatch):
    calls = []
    real = S.rank_feed

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(S, "rank_feed", counting)
    first = client.get(S.PATH).text
    for _ in range(5):
        assert client.get(S.PATH).text.count('class="job') == first.count('class="job')
    assert len(calls) == 1

    # Expired: the stale copy is served at once and a single background refresh re-ranks.
    import time

    key = next(iter(S._cache))
    old = S._cache[key]
    S._cache[key] = S.SampleFeed(old.items, old.total, old.ranked_at, time.monotonic() - S.TTL_S - 1)
    for _ in range(3):
        assert client.get(S.PATH).status_code == 200
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and (S._refreshing or S._cache[key].monotonic < old.monotonic):
        time.sleep(0.05)
    assert len(calls) == 2
    assert S._cache[key].monotonic > old.monotonic
    client.get(S.PATH)
    assert len(calls) == 2


def _sample_top_ids(conn, n: int = 10) -> list[int]:
    """The sample persona's top n job ids in feed order (the same ranking the warm-up pre-checks)."""
    from joblens.match.feed import filter_feed, pool_seniority
    from joblens.match.retrieve import FeedOptions
    from joblens.profile import api as profile_api

    s = D.sample(profile_api._as_of())
    items = F.rank_feed(
        conn, s.profile, s.prefs, links=[], options=FeedOptions(seniority=pool_seniority(s.prefs, None))
    )
    return [r.job_id for r in filter_feed(items, s.prefs, FeedOptions())[:n]]


def put_fixture_fits(conn, n: int = 3) -> list[int]:
    """TEST-LOCAL fixture fits: n rows in the real engine's match_cache format (stage 'rerank', keyed by the sample
    resume hash) for the sample persona's top n jobs, standing in for rows the real rerank engine wrote. Their
    model id is 'fixture-model' so nothing can mistake them for production output. Returns the job ids."""
    from joblens.match.jdfit.engine import PROMPT_VERSION, band_for
    from joblens.match.jdfit.lines import resume_lines, resume_sha256
    from joblens.profile import api as profile_api

    s = D.sample(profile_api._as_of())
    rsha = resume_sha256(s.text)
    line_ids = [ln.id for ln in resume_lines(s.text)]
    ids = _sample_top_ids(conn, n)
    for i, jid in enumerate(ids):
        score = 84 - 7 * i
        payload = {
            "v": PROMPT_VERSION,
            "score": score,
            "band": band_for(score),
            "capped": False,
            "must_gaps": [],
            "models": ["fixture-model"],
            "requirements": [
                {
                    "text": f"Fixture requirement A for job {jid}",
                    "must": True,
                    "category": "experience",
                    "verdict": "strong",
                    "evidence_line_id": line_ids[0],
                    "reason": "fixture",
                },
                {
                    "text": f"Fixture requirement B for job {jid}",
                    "must": False,
                    "category": "skills",
                    "verdict": "partial",
                    "evidence_line_id": line_ids[1],
                    "reason": "fixture",
                },
            ],
        }
        conn.execute(
            "INSERT INTO match_cache(resume_sha256, job_id, stage, result_json) VALUES (?, ?, 'rerank', ?)",
            (rsha, jid, json.dumps(payload)),
        )
    return ids


def _rerank_rows(conn) -> dict[int, str]:
    return {
        int(r[0]): r[1]
        for r in conn.execute("SELECT job_id, result_json FROM match_cache WHERE stage = 'rerank'")
    }


def _llm(fake=None, **kw):
    import httpx

    from joblens.llm import LLMClient
    from tests.test_rerank_flow import FakeGemini

    fake = fake or FakeGemini()
    kw.setdefault("keys", {"gemini": "k"})
    kw.setdefault("daily_calls_cap", 600)
    return fake, LLMClient("gemini:fake-model", transport=httpx.MockTransport(fake), **kw)


def _cards(html: str) -> list[str]:
    return re.findall(r'<li class="job[^"]*" id="job-\d+".*?</li>', html, re.S)


def _assert_estimates_only(html: str) -> None:
    """Every card shows the estimate state and the bar claims no checked jobs."""
    cards = _cards(html)
    assert cards
    for card in cards:
        assert "is-estimate" in card and "is-checked" not in card
    assert "is-checked" not in html
    assert "Checked " not in html
    assert not re.findall(r"\[L\d+\]</a>", "".join(cards))


def test_sample_feed_renders_cited_cards_when_real_cached_fits_exist_and_zero_trial_cost(client):
    """When the cache holds deep checks for the sample's top jobs (here: test-local fixture rows in the engine's
    format), /jobs/sample opens with >= 3 cited lines with [L...] tokens and never spends visitor trial or AI
    budget."""
    conn = client.app.state.db
    assert len(put_fixture_fits(conn)) >= 3
    S.clear_cache()

    r = client.get(S.PATH)
    assert r.status_code == 200

    html = r.text
    tokens = re.findall(r"\[L\d+\]", html)
    assert len(tokens) >= 3, f"Expected >= 3 citation tokens, got {tokens}"
    assert "checked" in html
    assert "Checked " in html
    assert "80+" in html or "60-79" in html
    assert 'class="onescore"' in html

    # Trial and budget never spent
    assert _count(client, "ai_usage") == 0
    assert _count(client, "sessions") == 0
    assert _count(client, "profiles") == 0

    # Privacy / links: no private profile links
    assert "?p=" not in html and "/p/" not in html
    assert "/saved/" not in html

    # Full SEO retained
    assert 'name="robots"' not in html
    assert f'<link rel="canonical" href="{BASE}{S.PATH}">' in html
    assert '<script type="application/ld+json">' in html


@pytest.mark.parametrize("cause", ["kill_switch", "no_keys", "budget", "cooldown"])
def test_warmup_writes_nothing_and_feeds_show_estimates_when_the_ai_cannot_run(client, cause):
    """RA-1: with a cold cache and the LLM unavailable (kill switch, no keys, site budget spent, every model cooling
    down), the warm-up writes 0 match_cache rows and makes no LLM call, and /demo and /jobs/sample render
    estimate cards with no "checked" state anywhere."""
    import sqlite3
    import time

    from joblens import llm as llm_mod
    from joblens.trial import record_global_ai_call

    llm_mod.reset_cooldowns()
    conn = client.app.state.db
    db_path = client.app.state.settings.db_path
    if cause == "kill_switch":
        fake, llm = _llm(enabled=False)
    elif cause == "no_keys":
        fake, llm = _llm(keys={})
    elif cause == "budget":
        fake, llm = _llm(daily_calls_cap=2)
        record_global_ai_call(conn, count=2)
    else:
        fake, llm = _llm()
        llm_mod._cool("gemini:fake-model", 3600.0, time.monotonic())
    ro_conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    ro_conn.row_factory = sqlite3.Row
    try:
        assert D.warm_sample_deep_check(ro_conn, client=llm, db_path=str(db_path)) == 0
    finally:
        ro_conn.close()
        llm_mod.reset_cooldowns()
    assert fake.calls == 0
    assert _rerank_rows(conn) == {}
    assert conn.execute("SELECT COUNT(*) FROM ai_usage WHERE kind = 'deep_check'").fetchone()[0] == 0

    S.clear_cache()
    _assert_estimates_only(client.get(S.PATH).text)
    _assert_estimates_only(client.get("/demo", follow_redirects=True).text)


def test_warmup_prechecks_through_the_real_engine_and_never_replaces_a_cached_row(client):
    """RA-1: the warm-up pre-checks the sample's top jobs only through the real rerank engine (the rows carry the
    engine's model id and the site AI budget counts the calls), never charges a guest trial, and leaves an
    existing cached row byte for byte as it was. It reads through a read-only connection and writes via db_path."""
    import sqlite3

    from joblens.trial import get_global_ai_calls

    conn = client.app.state.db
    db_path = client.app.state.settings.db_path
    (kept_id,) = put_fixture_fits(conn, n=1)
    kept_raw = _rerank_rows(conn)[kept_id]
    top = _sample_top_ids(conn)
    assert len(top) >= 3

    fake, llm = _llm()
    ro_conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    ro_conn.row_factory = sqlite3.Row
    try:
        count = D.warm_sample_deep_check(ro_conn, client=llm, db_path=str(db_path))
        rows = _rerank_rows(conn)
        assert count == len(rows) == len(top)
        assert rows[kept_id] == kept_raw  # never replaced
        for jid in set(top) - {kept_id}:
            assert json.loads(rows[jid])["models"] == ["gemini:fake-model"]  # written by the engine
        assert fake.calls > 0
        assert get_global_ai_calls(conn) > 0  # under the site AI budget
        assert conn.execute("SELECT COUNT(*) FROM ai_usage WHERE kind = 'deep_check'").fetchone()[0] == 0

        # a second warm-up has nothing left to compute: no LLM call, no row touched
        calls = fake.calls
        assert D.warm_sample_deep_check(ro_conn, client=llm, db_path=str(db_path)) == count
        assert fake.calls == calls and _rerank_rows(conn) == rows
    finally:
        ro_conn.close()


def test_demo_feed_get_writes_no_rerank_rows(client):
    """RA-27: a demo feed GET (page, results fragment, deep-check bar) is read-only. Real fits that appear after
    the demo profile was created show on the cards, but no GET writes a rerank_jobs row."""
    r = client.get("/demo", follow_redirects=False)
    pid = int(re.search(r"/p/(\d+)/feed", r.headers["location"]).group(1))
    conn = client.app.state.db
    assert conn.execute("SELECT COUNT(*) FROM rerank_jobs").fetchone()[0] == 0
    put_fixture_fits(conn)
    page = client.get(f"/p/{pid}/feed")
    assert page.status_code == 200
    client.get(f"/p/{pid}/feed", headers={"HX-Request": "true", "HX-Target": "results"})
    client.get(f"/p/{pid}/deep-check", headers={"HX-Request": "true"})  # the bar's poll
    assert conn.execute("SELECT COUNT(*) FROM rerank_jobs").fetchone()[0] == 0
    assert page.text.count("is-checked") == 3  # the cards show exactly the real cached fits
    # the bar may claim checked jobs only up to the real fits (its count agreeing with the cards is RA-4, later)
    assert all(int(n) <= 3 for n in re.findall(r"Checked (\d+) jobs", page.text))


def test_no_source_file_can_fabricate_a_deep_check():
    """RA-1 guard: the canned demo fits (fixed requirement texts, a hard-coded model id) never come back."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "joblens"
    banned = (
        "gpt-4o-mini",
        "Data-informed product roadmaps and feature discovery",
        "B2B SaaS product ownership and revenue growth",
        "Product metrics, dashboards and SQL analysis",
        "seed_sample_fits",
    )
    hits = [
        f"{path.relative_to(root.parent)}: {word}"
        for path in root.rglob("*")
        if path.is_file() and path.suffix in {".py", ".html", ".js", ".txt", ".json", ".css"}
        for word in banned
        if word in path.read_text(encoding="utf-8", errors="ignore")
    ]
    assert hits == []
