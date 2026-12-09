"""P9 scorecard row S12 (launch readiness): the one-click sample-resume demo, /terms, /sitemap.xml, robots.txt,
Twitter card meta, /favicon.ico and the 404 page. Fictional data only: the synthetic index from
test_match_retrieve and the fictional sample resume shipped in joblens/web/demo_resume.txt."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from html.parser import HTMLParser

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
from joblens.profile.retention import purge_expired
from joblens.web import demo as D
from joblens.web import stats as web_stats
from joblens.web import view
from tests.test_match_retrieve import FakeEmbedder, make_db

BASE = "https://joblens.club"


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A synthetic index with vectors; no session yet (a first-time visitor)."""
    db = tmp_path / "launch.db"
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
    settings = Settings(PUBLIC_BASE_URL=BASE + "/", JOBLENS_DB_PATH=db, JOBLENS_LLM_ENABLED=False)
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        yield c
    E.set_query_embedder(None)
    R.clear_meta_cache()
    A.clear_cache()
    D.limiter.reset()


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.anchors: list[dict[str, str | None]] = []
        self.meta: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a":
            self.anchors.append(a)
        elif tag == "meta" and (a.get("name") or a.get("property")):
            self.meta[a.get("name") or a.get("property")] = a.get("content") or ""


def _parse(html: str) -> _Links:
    p = _Links()
    p.feed(html)
    return p


def _pid(url: str) -> int:
    m = re.search(r"/p/(\d+)/feed", url)
    assert m, url
    return int(m.group(1))


# ------------------------------------------------------------------------------------------------ landing meta


def test_landing_has_demo_cta_and_twitter_card(client):
    r = client.get("/")
    assert r.status_code == 200
    page = _parse(r.text)
    demo = [a for a in page.anchors if "data-demo" in a]
    assert demo and demo[0]["href"] == "/demo"
    assert "Try with a sample resume" in r.text
    m = page.meta
    assert m["twitter:card"] == "summary_large_image"
    assert m["twitter:title"] and m["twitter:description"]
    assert m["twitter:image"].startswith(f"{BASE}/static/og.png?v=") and m["twitter:image"] == m["og:image"]
    assert m["og:image:width"] == "1200" and m["og:image:height"] == "630"


# ------------------------------------------------------------------------------------------------ static pages


def test_terms_and_privacy_pages(client):
    for path, text in (("/terms", "Terms of use"), ("/privacy", "Privacy")):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
        assert text in r.text
        assert f'rel="canonical" href="{BASE}{path}"' in r.text
    assert 'href="/terms"' in client.get("/").text  # footer link
    assert client.head("/terms").status_code == 200


def test_favicon_is_served_directly_as_an_image(client):
    """Served directly (no redirect) as a real ICO since 2026-11-06: Google Search lists ICO/PNG favicons, not SVG
    (tests/test_search_favicon.py checks the sizes and the edge's robots header)."""
    for method in ("get", "head"):
        r = getattr(client, method)("/favicon.ico", follow_redirects=False)
        assert r.status_code == 200, method
        assert r.headers["content-type"] == "image/x-icon"
    assert client.get("/favicon.ico").content[:4] == b"\x00\x00\x01\x00"


def test_unknown_path_is_a_helpful_404_page(client):
    r = client.get("/definitely/not/a/page")
    assert r.status_code == 404 and r.headers["content-type"].startswith("text/html")
    hrefs = {a.get("href") for a in _parse(r.text).anchors}
    assert "/" in hrefs and "/start" in hrefs and "/demo" in hrefs
    assert '<meta name="robots" content="noindex">' in r.text


def test_robots_txt_points_to_the_sitemap_and_keeps_crawlers_off_demo(client):
    r = client.get("/robots.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    lines = r.text.splitlines()
    assert f"Sitemap: {BASE}/sitemap.xml" in lines
    assert "User-agent: *" in lines and "Disallow: /demo" in lines and "Disallow: /p/" in lines
    assert r.headers["cache-control"] == "no-store"  # never an edge-cached (pre-gzipped) copy


def test_sitemap_is_valid_xml_with_absolute_public_urls(client):
    r = client.get("/sitemap.xml")
    assert r.status_code == 200 and "xml" in r.headers["content-type"]
    assert r.headers["cache-control"] == "no-store"
    root = ET.fromstring(r.content)
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    assert root.tag == f"{ns}urlset"
    locs = [e.text for e in root.iter(f"{ns}loc")]
    assert f"{BASE}/" in locs
    for path in ("/privacy", "/terms", "/connect", "/start"):
        assert f"{BASE}{path}" in locs
    assert all(loc.startswith(BASE + "/") for loc in locs)
    assert not any("/demo" in loc or "/p/" in loc for loc in locs)
    for loc in locs:  # every listed page really exists
        assert client.get(loc.removeprefix(BASE)).status_code == 200, loc


# ------------------------------------------------------------------------------------------------ demo


def test_demo_lands_on_a_ranked_feed_in_a_guest_session(client):
    r = client.get("/demo")  # follows the 303 like a browser with a cookie jar
    assert r.status_code == 200
    assert re.search(r"/p/\d+/feed$", str(r.url))
    assert r.text.count('class="job-card"') >= 1
    assert 'Demo</b><span class="long"> with a fictional resume: Alex Rivera' in r.text  # v2 demo strip (D2)
    assert any(a.get("href") == "/start" and "Upload yours" in r.text for a in _parse(r.text).anchors)
    assert client.cookies.get("jl_sid")
    pid = _pid(str(r.url))
    conn = client.app.state.db
    row = conn.execute(
        "SELECT p.resume_sha256, p.resume_text, p.use_llm, p.llm_status, s.user_id, s.created_at, s.expires_at"
        " FROM profiles p JOIN sessions s ON s.id = p.session_id WHERE p.id = ?",
        (pid,),
    ).fetchone()
    assert row["resume_sha256"] == D.demo_sha256()
    assert "Alex Rivera" in row["resume_text"] and "FICTIONAL" in row["resume_text"]
    assert row["use_llm"] == 1 and row["llm_status"] == "disabled" and row["user_id"] is None
    # an ordinary 24 h guest session
    from datetime import datetime

    created = datetime.strptime(row["created_at"], store.TS)
    expires = datetime.strptime(row["expires_at"], store.TS)
    assert expires - created == timedelta(hours=24)
    # the parsed sample is a usable product profile
    profile = D.sample((2026, 10)).profile
    assert "Senior Product Manager" in profile.titles and profile.seniority == "senior"


def test_demo_redirect_sets_a_secure_cookie_and_relative_location(client):
    r = client.get("/demo", follow_redirects=False)
    assert r.status_code == 303
    assert re.fullmatch(r"/p/\d+/feed", r.headers["location"])
    cookie = r.headers["set-cookie"].lower()
    assert "jl_sid=" in cookie and "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def test_demo_reuses_the_sessions_demo_profile(client):
    first = _pid(str(client.get("/demo").url))
    conn = client.app.state.db
    n_sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    n_profiles = conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
    for _ in range(3):
        assert _pid(str(client.get("/demo").url)) == first
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == n_sessions
    assert conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == n_profiles


def test_demo_asks_before_replacing_a_real_profile(client):
    conn = client.app.state.db
    token, sid = store.new_guest_session(conn)
    real = Profile(
        titles=["Backend Engineer"], total_years=5, seniority="mid", skills=["Python"]
    )  # fictional
    pid = store.insert_profile(conn, sid, "a" * 64, real, Preferences(), "disabled")
    client.cookies.set("jl_sid", token)
    r = client.get("/demo")
    assert r.status_code == 200 and "Swap your profile for the demo?" in r.text
    assert f'href="/p/{pid}/feed"' in r.text and 'action="/demo"' in r.text
    assert store.get_profile_row(conn, pid, sid) is not None  # untouched
    r = client.post("/demo")
    assert (
        r.status_code == 200 and 'Demo</b><span class="long"> with a fictional resume' in r.text
    )  # v2 demo strip
    new_pid = _pid(str(r.url))
    rows = conn.execute("SELECT id, resume_sha256 FROM profiles WHERE session_id = ?", (sid,)).fetchall()
    assert [(x["id"], x["resume_sha256"]) for x in rows] == [(new_pid, D.demo_sha256())]  # replaced in place


def test_demo_session_can_open_save_and_track_jobs(client):
    r = client.get("/demo")
    pid = _pid(str(r.url))
    job_id = int(re.search(r'href="/jobs/(\d+)\?p=' + str(pid), r.text).group(1))
    detail = client.get(f"/jobs/{job_id}?p={pid}")
    assert detail.status_code == 200 and "demo-strip demo-banner" in detail.text  # v2 demo strip
    saved = client.post(f"/saved/{job_id}", data={"next": "/applications?view=list"})
    assert saved.status_code == 200 and str(saved.url).endswith("/applications?view=list")
    assert f"/jobs/{job_id}" in saved.text
    assert client.get("/applications").status_code == 200


def test_demo_data_goes_with_delete_and_the_24h_purge(client):
    conn = client.app.state.db
    pid = _pid(str(client.get("/demo").url))
    r = client.post("/delete")
    assert r.status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM profiles WHERE id = ?", (pid,)).fetchone()[0] == 0
    client.cookies.clear()
    pid2 = _pid(str(client.get("/demo").url))
    assert conn.execute("SELECT COUNT(*) FROM profiles WHERE id = ?", (pid2,)).fetchone()[0] == 1
    out = purge_expired(conn, now=store.now_utc() + timedelta(hours=25))
    assert out["profiles"] >= 1 and out["sessions"] >= 1
    assert conn.execute("SELECT COUNT(*) FROM profiles WHERE id = ?", (pid2,)).fetchone()[0] == 0


def test_demo_session_creation_is_capped_per_ip(client, monkeypatch):
    monkeypatch.setattr(D, "limiter", D.CreationLimiter(per_ip=2, total=100))
    hdr = {"X-Vercel-Forwarded-For": "203.0.113.7"}  # documentation range
    for _ in range(2):
        client.cookies.clear()
        assert client.get("/demo", headers=hdr, follow_redirects=False).status_code == 303
    client.cookies.clear()
    blocked = client.get("/demo", headers=hdr, follow_redirects=False)
    assert blocked.status_code == 429 and "Too many demo sessions" in blocked.text
    assert "set-cookie" not in blocked.headers
    client.cookies.clear()
    other = {"X-Vercel-Forwarded-For": "198.51.100.9"}
    assert client.get("/demo", headers=other, follow_redirects=False).status_code == 303


def test_creation_limiter_window_and_global_cap():
    lim = D.CreationLimiter(per_ip=2, total=3, window_s=60)
    assert lim.allow("a", now=0) and lim.allow("a", now=1) and not lim.allow("a", now=2)
    assert lim.allow("b", now=3) and not lim.allow("c", now=4)  # global cap of 3
    assert lim.allow("a", now=61.5)  # the first two fell out of the window


def test_sample_is_parsed_once_and_never_mutated():
    D._parse.cache_clear()
    a = D.sample((2026, 10))
    a.profile.titles.append("Mutated by a caller")
    b = D.sample((2026, 10))
    assert D._parse.cache_info().misses == 1 and D._parse.cache_info().hits >= 1
    assert "Mutated by a caller" not in b.profile.titles
    assert b.sha256 == D.demo_sha256()
    head = D.SAMPLE_PATH.read_text().splitlines()[0]
    assert "FICTIONAL" in head and "not a real person" in head


def test_robots_disallowed_demo_link_is_nofollow(client):
    demo_links = [a for a in _parse(client.get("/").text).anchors if a.get("href") == "/demo"]
    assert demo_links and all("nofollow" in (a.get("rel") or "") for a in demo_links)


# ------------------------------------------------------------------------------------------------ DR-015


def test_dropped_sources_are_not_user_facing(client):
    assert "adzuna" not in view.SOURCE_LABELS and "jooble" not in view.SOURCE_LABELS
    for path in ("/", "/connect", "/privacy", "/terms", "/start"):
        text = client.get(path).text.lower()
        assert "adzuna" not in text and "jooble" not in text, path


def test_landing_warms_the_sample_parse_and_ranking_once(client, monkeypatch):
    D._parse.cache_clear()
    R.clear_meta_cache()
    monkeypatch.setattr(D, "_warm_started", set())
    db = str(client.app.state.settings.db_path)
    assert (
        D.warm((2031, 1), db) is True and D.warm((2031, 1), db) is False
    )  # one thread per month per process
    for t in __import__("threading").enumerate():
        if t.name == "demo-warm":
            t.join(timeout=60)
    assert D._parse.cache_info().currsize >= 1
    assert R._META, "the warm-up ranking loaded the job metadata snapshot"
    assert client.get("/").status_code == 200  # the landing route calls warm() without failing
