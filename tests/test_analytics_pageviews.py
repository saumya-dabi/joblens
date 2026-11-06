"""PostHog B2: server-side `$pageview` (spec 2026-11-05 section 6.1). One event per full-page HTML GET, sent from a
middleware after the response: the path is the route template (never a report token or a 404's requested path),
the referrer is external-only with no query, HTMX partials, static files, robots/sitemap/healthz and bots send nothing.
Fictional data only; events go to `testing.Recorder` (the `ph_events` fixture)."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from joblens.analytics import web
from joblens.config import Settings
from joblens.main import create_app
from joblens.match import api as A
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import retrieve as R
from joblens.match.jdfit import report as fit_report
from joblens.match.vectors import load_index
from joblens.profile import store as profile_store
from joblens.web import demo as D
from joblens.web import stats as web_stats
from tests.test_match_retrieve import FakeEmbedder, make_db

JD = "FICTIONAL posting. Product Manager, analytics. You know SQL and product analytics."
SENTINEL_EMAIL = "alice@example.com"


def pageviews(rec) -> list[dict]:
    return rec.by("$pageview")


@pytest.fixture
def demo_client(tmp_path, monkeypatch):
    """A synthetic job index with vectors (as tests/test_launch_readiness), so /demo lands on a real feed."""
    db = tmp_path / "pv.db"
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
    settings = Settings(
        PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=db, JOBLENS_LLM_ENABLED=False
    )
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        yield c
    E.set_query_embedder(None)
    R.clear_meta_cache()
    A.clear_cache()
    D.limiter.reset()


# ------------------------------------------------------------------------------------------------ the brief's tests


def test_landing_sends_one_pageview_as_a_visitor(client, ph_events):
    r = client.get("/")
    assert r.status_code == 200
    (pv,) = pageviews(ph_events)
    props = pv["properties"]
    assert props["$pathname"] == "/"
    assert props["$current_url"] == "https://joblens.club/"
    assert props["$host"] == "joblens.club"
    assert props["status"] == 200
    assert re.fullmatch(r"v_[0-9a-f]{16}", pv["distinct_id"])
    assert props["$process_person_profile"] is False and props["signed_in"] is False
    assert props["app"] == "joblens" and props["$session_id"]


def test_fit_report_path_is_a_template_and_no_token_leaks(client, ph_events):
    conn = client.app.state.db
    token, sid = profile_store.new_guest_session(conn)
    rid = fit_report.create(
        conn, session_id=sid, resume_source="sample", jd_text=JD, status="fallback", note="x"
    )
    client.cookies.set("jl_sid", token)
    r = client.get(f"/fit/{rid}")
    assert r.status_code == 200, r.text[:300]
    (pv,) = pageviews(ph_events)
    assert pv["properties"]["$pathname"] == "/fit/:rid"
    assert pv["properties"]["$current_url"] == "https://joblens.club/fit/:rid"
    assert re.fullmatch(r"g_[0-9a-f]{20}", pv["distinct_id"])
    for event in ph_events.events:
        dumped = json.dumps(event)
        assert rid not in dumped and token not in dumped and sid not in dumped


def test_htmx_partials_static_and_bots_send_nothing(client, ph_events):
    assert client.get("/", headers={"HX-Request": "true"}).status_code == 200
    assert client.get("/static/app.css").status_code == 200
    assert client.head("/").status_code in (200, 405)
    for path in ("/healthz", "/robots.txt", "/sitemap.xml", "/favicon.ico"):
        client.get(path)
    for ua in (
        "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/120.0 Safari/537.36",
        "Mozilla/5.0 (Linux; Android 11; moto g power) Chrome-Lighthouse",
        "Mozilla/5.0 Playwright/1.40",
        "python-requests/2.32",
        "curl/8.5.0",
    ):
        assert client.get("/", headers={"user-agent": ua}).status_code == 200
    assert pageviews(ph_events) == []


def test_404_page_is_counted_as_not_found(client, ph_events):
    r = client.get(f"/nowhere/{SENTINEL_EMAIL}/x?q={SENTINEL_EMAIL}")
    assert r.status_code == 404 and "text/html" in r.headers["content-type"]
    (pv,) = pageviews(ph_events)
    assert pv["properties"]["$pathname"] == "(not found)"
    assert pv["properties"]["status"] == 404
    assert pv["properties"]["$current_url"] == "https://joblens.club/(not found)"
    for event in ph_events.events:
        dumped = json.dumps(event)
        assert SENTINEL_EMAIL not in dumped and "nowhere" not in dumped


def test_utm_kept_and_external_referrer_has_no_query(client, ph_events):
    long_campaign = "c" * 200
    client.get(
        "/",
        params={"utm_source": "hn", "utm_medium": "social", "utm_campaign": long_campaign, "utm_term": "pm"},
        headers={"referer": "https://news.ycombinator.com/item?id=4242#top"},
    )
    (pv,) = pageviews(ph_events)
    props = pv["properties"]
    assert props["utm_source"] == "hn" and props["utm_medium"] == "social" and props["utm_term"] == "pm"
    assert props["utm_campaign"] == "c" * 80
    assert "utm_content" not in props
    assert props["$referrer"] == "https://news.ycombinator.com/item"
    assert props["$referring_domain"] == "news.ycombinator.com"
    assert props["$pathname"] == "/" and props["$current_url"] == "https://joblens.club/"
    dumped = json.dumps(pv)
    assert "4242" not in dumped and "#top" not in dumped


def test_own_site_referrer_is_not_sent(client, ph_events):
    client.get("/", headers={"referer": "https://joblens.club/jobs?q=secret-query"})
    (pv,) = pageviews(ph_events)
    assert "$referrer" not in pv["properties"] and "$referring_domain" not in pv["properties"]
    assert "secret-query" not in json.dumps(pv)


def test_referrer_path_with_an_email_keeps_only_the_origin(client, ph_events):
    client.get("/", headers={"referer": f"https://mail.example.org/u/{SENTINEL_EMAIL}/inbox?x=1"})
    (pv,) = pageviews(ph_events)
    assert pv["properties"]["$referrer"] == "https://mail.example.org"
    assert SENTINEL_EMAIL not in json.dumps(pv)


def test_feed_pageview_uses_the_guest_id(demo_client, ph_events):
    r = demo_client.get("/demo")  # follows the 303 to /p/{id}/feed with the new guest cookie
    assert r.status_code == 200 and re.search(r"/p/\d+/feed$", str(r.url))
    feed = [pv for pv in pageviews(ph_events) if pv["properties"]["$pathname"] == "/p/:profile_id/feed"]
    assert len(feed) == 1
    assert re.fullmatch(r"g_[0-9a-f]{20}", feed[0]["distinct_id"])
    assert feed[0]["properties"]["$process_person_profile"] is False


def test_analytics_off_sends_nothing_and_pages_still_render(client):
    from joblens import analytics

    assert not analytics.enabled()
    assert client.get("/").status_code == 200
    assert client.get("/nowhere").status_code == 404


def test_a_failing_tracker_never_breaks_the_page(client, ph_events, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("tracker down")

    monkeypatch.setattr(ph_events, "capture", boom)
    assert client.get("/").status_code == 200


# ------------------------------------------------------------------------------------------------ units


def _request(path: str = "/", headers: dict[str, str] | None = None, route=None) -> Request:
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
    }
    if route is not None:
        scope["route"] = route
    return Request(scope)


class _Route:
    def __init__(self, path: str) -> None:
        self.path = path


@pytest.mark.parametrize(
    ("path", "template"),
    [
        ("/", "/"),
        ("/p/{profile_id}/feed", "/p/:profile_id/feed"),
        ("/fit/{rid}", "/fit/:rid"),
        ("/jobs/{job_id:int}", "/jobs/:job_id"),
        ("/files/{rest:path}", "/files/:rest"),
    ],
)
def test_route_template_turns_params_into_colon_names(path, template):
    assert web.route_template(_request(route=_Route(path))) == template


def test_route_template_without_a_route_is_not_found():
    assert web.route_template(_request("/nope")) == "(not found)"


@pytest.mark.parametrize(
    "ua",
    [
        "Mozilla/5.0 (compatible; bingbot/2.0)",
        "facebookexternalhit/1.1",
        "Mozilla/5.0 HeadlessChrome/120",
        "Chrome-Lighthouse",
        "Playwright",
        "Puppeteer",
        "Prerender (+https://github.com/prerender/prerender)",
        "python-httpx/0.28",
        "curl/8.0",
        "Wget/1.21",
        "httpx",
        "Slackbot-LinkExpanding 1.0",
    ],
)
def test_is_bot_catches_crawlers_and_headless_qa(ua):
    assert web.is_bot(_request(headers={"user-agent": ua}))


def test_is_bot_lets_real_browsers_through():
    ua = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari"
    assert not web.is_bot(_request(headers={"user-agent": ua}))
