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


def test_sample_feed_renders_cited_cards_when_precomputed_reports_exist_and_zero_trial_cost(client):
    """When cached reports exist, /jobs/sample opens with >= 3 cited lines with [L...] tokens

    and never spends visitor trial or AI budget.
    """
    conn = client.app.state.db
    seeded = D.seed_sample_fits(conn)
    assert seeded >= 3, f"Expected at least 3 seeded sample fits, got {seeded}"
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


def test_warmup_persists_sample_fits_when_called_with_readonly_conn(client, monkeypatch):
    """When warm_sample_deep_check is invoked with a read-only SQLite connection,

    it detects the disk database path, opens a write connection to persist sample
    fits without failing or swallowing write errors, and subsequent reads see the fits.
    """
    import sqlite3

    db_path = client.app.state.settings.db_path

    # Open with mode=ro
    ro_conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    ro_conn.row_factory = sqlite3.Row
    try:
        # 1. Direct seed on read-only conn fails and does not report seeded
        failed_seed = D.seed_sample_fits(ro_conn)
        assert failed_seed == 0

        # 2. warm_sample_deep_check opens rw connection to persist fits
        count = D.warm_sample_deep_check(ro_conn, db_path=str(db_path))
        assert count >= 3

        # 3. ro_conn can now read the persisted rows
        cached = ro_conn.execute("SELECT COUNT(*) FROM match_cache WHERE stage = 'rerank'").fetchone()[0]
        assert cached >= 3

        # 4. Calling warm_sample_deep_check again reuses existing fits
        re_count = D.warm_sample_deep_check(ro_conn, db_path=str(db_path))
        assert re_count == count
    finally:
        ro_conn.close()
