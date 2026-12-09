"""P5 web pages (joblens/web): every page renders real content, HTMX partials, the no-JS form fallbacks, error pages,
headers and static files. Fictional data only: the synthetic jobs from test_match_retrieve and a made-up resume."""

from __future__ import annotations

import json
import re
from pathlib import Path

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
from joblens.web import stats as web_stats
from tests.test_match_retrieve import FakeEmbedder, make_db

ROOT = Path(__file__).resolve().parents[1]
RESUME = b"""FICTIONAL - synthetic test resume. Not a real person.
Robin Example
Austin, TX, USA | robin.example@example.com

EXPERIENCE
Senior Backend Engineer, Example Systems, Austin, TX, Jan 2019 - Present
- Built Python and PostgreSQL services; Kafka pipelines.

SKILLS
Python, PostgreSQL, Kafka, Docker
"""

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
HX = {"HX-Request": "true"}


@pytest.fixture
def plain(tmp_path):
    web_stats.clear()
    settings = Settings(PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=tmp_path / "w.db")
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        yield c


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A synthetic index with vectors, and a guest session that owns a profile."""
    db = tmp_path / "web.db"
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
    settings = Settings(
        PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=db, JOBLENS_LLM_ENABLED=False
    )
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        conn = client.app.state.db
        token, sid = store.new_guest_session(conn)
        pid = store.insert_profile(conn, sid, "f" * 64, PROFILE, PREFS, "disabled")
        client.cookies.set("jl_sid", token)
        yield client, pid
    E.set_query_embedder(None)
    R.clear_meta_cache()
    A.clear_cache()


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("/", "Every"),
        ("/start", "Upload your resume"),
        ("/connect", "Gmail job alerts"),
        ("/privacy", "Your resume file: never."),
        ("/delete", "Delete my data"),
        ("/saved", "Sign in to save jobs"),  # activation R4: no session -> 401 that asks to sign in
        ("/tracker", "Sign in to save jobs"),
    ],
)
def test_guest_sees_sign_in_on_every_page(plain, path, text):
    """QA-26: the top bar offers "Sign in" to every guest on every page, not only on the landing or meter pages."""
    r = plain.get(path)
    assert r.status_code == (401 if path in ("/saved", "/tracker") else 200)
    topbar = r.text.split("<header", 1)[1].split("</header>", 1)[0]
    assert 'href="/signin?next=' in topbar and " data-signin>Sign in</a>" in topbar, (
        path
    )  # v3: opens the popup


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("/", "Every"),
        ("/start", "Upload your resume"),
        ("/connect", "Gmail job alerts"),
        ("/privacy", "Your resume file: never."),
        ("/delete", "Delete my data"),
        (
            "/applications",
            "Sign in to save jobs",
        ),  # activation R4: no session -> 401 that asks to sign in (DR-043)
    ],
)
def test_public_pages_render(plain, path, text):
    r = plain.get(path)
    assert r.status_code == (401 if path == "/applications" else 200)
    assert r.headers["content-type"].startswith("text/html")
    assert r.headers["cache-control"] == "no-store"
    assert text in r.text
    # shared layout: viewport, OpenGraph with absolute URLs from PUBLIC_BASE_URL, skip link, vendored assets
    assert '<meta name="viewport"' in r.text
    assert 'property="og:image" content="https://joblens.club/static/og.png?v=' in r.text
    assert f'property="og:url" content="https://joblens.club{path}"' in r.text
    assert 'href="#main"' in r.text and "/static/htmx.min.js?v=" in r.text and "/static/app.css?v=" in r.text


def test_landing_shows_live_index_stats(env):
    client, _ = env
    r = client.get("/")
    assert r.status_code == 200
    assert "open jobs, last 45 days" in r.text and "countries" in r.text


def test_404_page_is_html_but_api_404_stays_json(plain):
    r = plain.get("/no-such-page")
    assert (
        r.status_code == 404
        and "This page isn&#39;t here" in r.text
        and r.headers["content-type"].startswith("text/html")
    )
    api = plain.get("/api/no-such-thing")
    assert api.status_code == 404 and api.json() == {"detail": "Not Found"}
    assert plain.get("/jobs/999999").status_code == 404


def test_static_files_are_served_and_cacheable(plain):
    for name, ctype in [("app.css", "text/css"), ("htmx.min.js", "javascript"), ("app.js", "javascript"),
                        ("favicon.svg", "image/svg"), ("og.png", "image/png")]:  # fmt: skip
        r = plain.get(f"/static/{name}")
        assert r.status_code == 200, name
        assert ctype in r.headers["content-type"], name
        assert r.headers["cache-control"] == "public, max-age=86400"
    assert "htmx 2.0.4" in plain.get("/static/htmx.min.js").text[:200]
    fav = plain.get("/favicon.ico", follow_redirects=False)  # served directly since P9 S12 (was a 301)
    assert fav.status_code == 200 and fav.headers["content-type"].startswith("image/")


def test_profile_pages_need_the_owning_session(plain, env):
    assert plain.get("/p/1").status_code == 401  # no session
    assert "Your session has ended" in plain.get("/p/1/feed").text
    client, pid = env
    assert client.get(f"/p/{pid + 999}").status_code == 404


def test_no_js_upload_redirects_to_the_feed(env):
    client, _ = env
    r = client.post(
        "/start",
        files={"file": ("fictional.txt", RESUME, "text/plain")},
        data={"use_llm": "0"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert re.fullmatch(r"/p/\d+/feed", r.headers["location"])  # DR-026: the upload lands on the feed
    page = client.get(r.headers["location"].removesuffix("/feed"))  # the profile form stays at /p/{id}
    assert (
        page.status_code == 200 and "Senior Backend Engineer" in page.text and "From your resume" in page.text
    )
    bad = client.post("/start", files={"file": ("x.png", b"\x89PNG....", "image/png")}, data={"use_llm": "0"})
    assert bad.status_code in (400, 415, 422) and "Upload your resume" in bad.text


def test_profile_editor_saves_preferences_and_profile(env):
    client, pid = env
    page = client.get(f"/p/{pid}")
    assert page.status_code == 200 and "What you want" in page.text and "Python" in page.text
    form = {
        "titles": "Senior Backend Engineer\nPlatform Engineer",
        "total_years": "8.5",
        "seniority_level": "senior",
        "skills": "Python, PostgreSQL, Kafka, Go",
        "target_titles": "Backend Engineer",
        "locations": "Austin, TX, USA",
        "remote_ok": "1",
        "countries": "US",
        "seniority": ["senior", "lead"],
        "salary_floor": "150,000",
        "salary_currency": "usd",
        "job_types": ["full_time"],
        "dealbreakers": "unpaid, night shift",
        "next": "stay",
    }
    r = client.post(f"/p/{pid}", data=form, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/p/{pid}?saved=1"
    body = client.get(f"/api/profile/{pid}").json()
    assert body["preferences"]["salary_floor"] == 150000 and body["preferences"]["salary_currency"] == "USD"
    assert body["preferences"]["dealbreakers"] == ["unpaid", "night shift"]
    assert body["preferences"]["seniority"] == ["senior", "lead"]
    assert "Go" in body["profile"]["skills"] and body["profile"]["total_years"] == 8.5
    # HTMX save returns the form partial with the confirmation; errors come back inline with 200
    ok = client.post(f"/p/{pid}", data=form, headers=HX)
    assert ok.status_code == 200 and "Saved. Your feed now uses these settings." in ok.text
    bad = client.post(f"/p/{pid}", data={**form, "salary_currency": "dollars"}, headers=HX)
    assert bad.status_code == 200 and "need a fix" in bad.text and 'aria-invalid="true"' in bad.text
    nojs_bad = client.post(f"/p/{pid}", data={**form, "salary_floor": "lots"})
    assert nojs_bad.status_code == 422 and "whole number" in nojs_bad.text
    go = client.post(f"/p/{pid}", data={**form, "next": "feed"}, headers=HX)
    assert go.headers["HX-Redirect"] == f"/p/{pid}/feed"


def test_feed_page_filters_and_partials(env):
    client, pid = env
    r = client.get(f"/p/{pid}/feed")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert "Your ranked jobs" in r.text and 'id="results"' in r.text and "Fit check top 10" in r.text
    assert 'class="job"' in r.text and "match" in r.text
    # HTMX filter change: only the results partial (plus the out-of-band filter count)
    part = client.get(
        f"/p/{pid}/feed", params={"remote": "1", "age": "7"}, headers={**HX, "HX-Target": "results"}
    )
    assert part.status_code == 200 and part.text.lstrip().startswith('<section id="results"')
    assert "<html" not in part.text and 'id="filter-count" hx-swap-oob="true"' in part.text
    # bad filter values are ignored rather than erroring
    assert (
        client.get(f"/p/{pid}/feed", params={"seniority": "wizard", "source": "DROP TABLE"}).status_code
        == 200
    )
    more = client.get(f"/p/{pid}/feed", params={"offset": 1, "fragment": "more"}, headers=HX)
    assert more.status_code == 200 and 'id="more-slot" hx-swap-oob="true"' in more.text


def test_deep_check_starts_and_polls(env):
    client, pid = env
    ids = re.findall(r'id="fit-(\d+)"', client.get(f"/p/{pid}/feed").text)
    r = client.post(f"/p/{pid}/deep-check", params={"ids": ",".join(ids)}, headers=HX)
    assert r.status_code == 200 and 'id="deep-check"' in r.text
    poll = client.get(f"/p/{pid}/deep-check", params={"ids": ",".join(ids)}, headers=HX)
    assert poll.status_code == 200 and "Fit check" in poll.text
    if 'hx-trigger="every 2s"' not in poll.text:  # finished (LLM disabled: Stage 2 fallback bands)
        assert "Checked" in poll.text and 'hx-swap-oob="true"' in poll.text
    assert client.post(f"/p/{pid}/deep-check", follow_redirects=False).status_code == 303  # no-JS
    from joblens.match import rerank_jobs

    assert rerank_jobs.wait_idle(30)  # the job this test started ends inside the test


def test_job_detail_save_track_and_delete(env):
    client, pid = env
    feed = client.get(f"/p/{pid}/feed").text
    job_id = int(re.search(r'href="/jobs/(\d+)\?p=', feed).group(1))
    page = client.get(f"/jobs/{job_id}", params={"p": pid})
    assert page.status_code == 200 and "Evidence map" in page.text and "Estimate" in page.text
    assert "Apply on the original site" in page.text
    # save (HTMX) -> button flips; the tracker shows it in Saved
    saved = client.post(f"/saved/{job_id}", data={"action": "save", "next": "/saved"}, headers=HX)
    assert saved.status_code == 200 and "Saved" in saved.text and 'value="unsave"' in saved.text
    board = client.get("/tracker")
    assert board.status_code == 200 and 'id="board"' in board.text and f'id="st-{job_id}"' in board.text
    # keyboard-accessible status change via HTMX PATCH returns the board with focus kept on the moved card
    moved = client.patch(
        f"/tracker/{job_id}", data={"status": "applied"}, headers={**HX, "HX-Target": "board"}
    )
    assert moved.status_code == 200 and "Moved to Applied." in moved.text and "data-autofocus" in moved.text
    assert client.get("/api/saved").json()  # same data through the JSON API
    # no-JS fallback: POST + redirect; the note shows on /saved
    nojs = client.post(f"/tracker/{job_id}", data={"note": "Fictional recruiter call", "next": "/saved"},
                       follow_redirects=False)  # fmt: skip
    assert nojs.status_code == 303 and nojs.headers["location"] == "/saved"
    assert "Fictional recruiter call" in client.get("/saved").text
    assert "Applied" in client.get("/saved", params={"status": "applied"}).text
    # job page now shows the tracker stage
    assert 'id="track-status"' in client.get(f"/jobs/{job_id}", params={"p": pid}).text
    # delete my data: confirm page counts, then the result page, then the session is gone
    confirm = client.get("/delete")
    assert "Saved and tracked jobs (1)" in confirm.text
    done = client.post("/delete")
    assert done.status_code == 200 and "Your data is deleted" in done.text
    assert 'jl_sid=""' in done.headers.get("set-cookie", "") or "Max-Age=0" in done.headers.get(
        "set-cookie", ""
    )
    client.cookies.clear()
    assert client.get(f"/p/{pid}").status_code == 401


def test_connect_page_renders_every_tool_while_apis_are_stubs(plain):
    r = plain.get("/connect")
    assert r.status_code == 200
    for text in ("Paste a job link", 'id="paste-form"', "Import a job-alert email", 'id="alert-form"',
                 "Get a pairing code", "Unpair all", "Gmail job alerts", "Sync Gmail alerts",
                 "Continue with Google", "Your jobs", "Nothing yet. Paste a link"):  # fmt: skip
        assert text in r.text, text
    # the extension downloads from JobLens itself (a versioned /static zip) and installs from steps on the page
    version = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))["version"]
    link = re.search(
        r'<a\b([^>]*\bhref="/static/extension/joblens-extension-[^"]*"[^>]*)>(.*?)</a>', r.text, re.S
    )
    assert link, "a link to the extension zip"
    assert f'href="/static/extension/joblens-extension-{version}.zip?v=' in link.group(1)
    assert re.search(r"\sdownload\b", link.group(1)), "the zip link has the download attribute"
    assert f"Download the extension (v{version}, zip)" in link.group(2)
    for step in ("<code>chrome://extensions</code>", "Developer mode", "Load unpacked",
                 f"<code>joblens-extension-{version}</code>", "Get a pairing code"):  # fmt: skip
        assert step in r.text, step
    # accessible labels for every input; live regions for every result
    for field in ("paste-url", "alert-file", "alert-raw"):
        assert f'<label for="{field}">' in r.text
    assert r.text.count('aria-live="polite"') >= 5
    assert "enhanceConnect" in plain.get("/static/app.js").text


def test_deep_check_reranks_the_filtered_feed(env):
    client, pid = env
    page = client.get(f"/p/{pid}/feed", params={"remote": "1", "age": "7"})
    assert f"/p/{pid}/deep-check?ids=" in page.text and "&amp;age=7&amp;remote=1" in page.text
    assert "Read your top 10 jobs with these filters" in page.text
    ids = re.findall(r'id="fit-(\d+)"', page.text)
    r = client.post(
        f"/p/{pid}/deep-check", params={"ids": ",".join(ids), "age": "7", "remote": "1"}, headers=HX
    )
    assert r.status_code == 200 and "age=7&amp;remote=1" in r.text
    from joblens.match import rerank_jobs

    assert rerank_jobs.wait_idle(30)
    row = client.app.state.db.execute(
        "SELECT job_ids_json FROM rerank_jobs WHERE profile_id = ?", (pid,)
    ).fetchone()
    checked = [int(x) for x in re.findall(r"\d+", row[0])]
    workplaces = dict(client.app.state.db.execute("SELECT id, workplace FROM jobs").fetchall())
    assert checked and all(workplaces[j] == "remote" for j in checked)
    nojs = client.post(f"/p/{pid}/deep-check", params={"remote": "1"}, follow_redirects=False)
    assert nojs.status_code == 303 and nojs.headers["location"] == f"/p/{pid}/feed?remote=1#deep-check"


def test_fallback_reason_shows_on_each_card(env):
    client, pid = env
    ids = [int(x) for x in re.findall(r'id="fit-(\d+)"', client.get(f"/p/{pid}/feed").text)][:3]
    results = {
        str(ids[0]): {
            "source": "fallback",
            "score": 70,
            "band": "Medium",
            "note": "llm unavailable",
            "cached": False,
        },
        str(ids[1]): {
            "source": "fallback",
            "score": 60,
            "band": "Medium",
            "note": "time budget",
            "cached": False,
        },
        str(ids[2]): {
            "source": "fallback",
            "score": 50,
            "band": "Low",
            "note": "no description",
            "cached": False,
        },
    }
    client.app.state.db.execute(
        "INSERT OR REPLACE INTO rerank_jobs(profile_id, status, top_n, job_ids_json, stage2_json, results_json,"
        " n_done, n_total, created_at, finished_at) VALUES (?, 'partial', 10, ?, '{}', ?, 3, 3,"
        " strftime('%Y-%m-%dT%H:%M:%SZ','now'), strftime('%Y-%m-%dT%H:%M:%SZ','now'))",
        (pid, json.dumps(ids), json.dumps(results)),
    )
    page = client.get(f"/p/{pid}/feed").text
    assert "AI quota exhausted or the AI provider is down, showing the estimate" in page
    assert "AI ran out of time, showing the estimate" in page
    assert "This posting has no description to read, showing the estimate" in page
    assert "3 jobs fell back to the estimate; each of those cards says why." in page


def test_profile_fields_saved_through_the_store_api(env):
    client, pid = env
    r = client.put(f"/api/profile/{pid}/profile", json={"titles": ["Platform Engineer"], "total_years": 7})
    assert r.status_code == 200 and r.json()["profile"]["titles"] == ["Platform Engineer"]
    assert r.json()["profile"]["skills"] == ["Python", "PostgreSQL", "Kafka"]  # untouched
    page = client.get(f"/p/{pid}")
    assert "Platform Engineer" in page.text
    bad = client.post(f"/p/{pid}", data={"skills": "Python", "total_years": "75", "titles": "X"}, headers=HX)
    assert bad.status_code == 200 and "from 0 to 60" in bad.text


def test_home_screen_icons_and_manifest(plain):
    """QA-31: /apple-touch-icon.png (180x180 PNG) and /manifest.webmanifest are served, and every page links them."""
    import struct

    r = plain.get("/apple-touch-icon.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert struct.unpack(">II", r.content[16:24]) == (180, 180)
    m = plain.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.headers["content-type"].startswith("application/manifest+json")
    data = m.json()
    assert data["name"] == "JobLens" and data["start_url"] == "/"
    for icon in data["icons"]:
        assert plain.get(icon["src"]).status_code == 200, icon["src"]
    head = plain.get("/privacy").text.split("</head>", 1)[0]
    assert 'rel="apple-touch-icon"' in head and 'rel="manifest"' in head


def test_every_page_links_versioned_brand_icons_and_the_extension_ships_j_loupe(plain):
    """Browsers and the edge cache keep unversioned icon URLs for a day: every icon link carries ?v= so a logo
    change shows at once, and the extension's toolbar icons are the J-loupe tile (ink #0f1419 corner pixel area)."""
    from PIL import Image

    html = plain.get("/privacy").text
    for rel in (
        'rel="icon" href="/static/favicon.svg?v=',
        'href="/static/icon-192.png?v=',
        'rel="apple-touch-icon" href="/static/apple-touch-icon.png?v=',
    ):
        assert rel in html, rel
    root = Path(__file__).resolve().parents[1]
    for n in (16, 48, 128):
        im = Image.open(root / "extension" / "icons" / f"icon{n}.png").convert("RGB")
        r, g, b = im.getpixel((n // 2, n // 6))
        assert max(r, g, b) < 40, (n, (r, g, b))  # ink tile, not the old blue magnifier (#1e5f8c)


def test_saved_and_tracker_redirect_permanently_to_applications(plain):
    """DR-043: the two old pages are one Applications page; old links and bookmarks keep working."""
    for old, new in (
        ("/saved", "/applications?view=list"),
        ("/saved?status=applied", "/applications?view=list&status=applied"),
        ("/tracker", "/applications"),
    ):
        r = plain.get(old, follow_redirects=False)
        assert r.status_code == 301 and r.headers["location"] == new, old


def test_expired_feed_says_so_and_offers_both_ways_back(env):  # noqa: F811
    """DR-044: a feed link whose guest data is gone names what happened, with Upload again and the sign-in invite."""
    client, pid = env
    r = client.get(f"/p/{pid + 999}/feed")
    assert r.status_code == 404
    assert "This feed has expired" in r.text and 'href="/start"' in r.text and "Upload again" in r.text


def test_feed_says_when_the_rules_parser_read_the_resume(env):  # noqa: F811
    """DR-044: ?read=rules (set by the upload when today's AI resume reads are spent) shows one status line."""
    client, pid = env
    assert "AI resume reads" not in client.get(f"/p/{pid}/feed").text
    r = client.get(f"/p/{pid}/feed?read=rules")
    assert "the rules parser read this resume" in r.text and 'data-signin-reason="keep"' in r.text
