"""P6 paste a job URL: routes, SSRF guard, politeness, JSON-LD / OpenGraph / ATS parsing and POST /api/paste.

All pages and API answers are synthetic fixtures (tests/fixtures/paste/, fictional companies) served by
httpx.MockTransport with a fake DNS resolver: no network.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.ingest.http import BOT_UA
from joblens.main import create_app
from joblens.paste import api as paste_api
from joblens.paste.extract import Route, classify, find_jobpostings, from_page
from joblens.paste.fetch import (
    PasteError,
    SafeFetcher,
    Spacer,
    _GuardedBackend,
    check_url,
    ip_allowed,
)
from joblens.profile import store as pstore

FIX = Path(__file__).parent / "fixtures" / "paste"
PUBLIC_IP = "93.184.215.14"

DNS = {
    "careers.fernbrook.example": [PUBLIC_IP],
    "jobs.quillmoor.example": [PUBLIC_IP],
    "lumenwick.example": [PUBLIC_IP],
    "blog.fictional.example": [PUBLIC_IP],
    "brindle.example": [PUBLIC_IP],
    "boards-api.greenhouse.io": [PUBLIC_IP],
    "boards.greenhouse.io": [PUBLIC_IP],
    "api.lever.co": [PUBLIC_IP],
    "jobs.lever.co": [PUBLIC_IP],
    "redirector.example": [PUBLIC_IP],
    "sneaky.example": ["10.1.2.3"],
    "rebind.example": [PUBLIC_IP, "127.0.0.1"],
    "metadata.example": ["169.254.169.254"],
    "v6.example": ["::1"],
    "mapped.example": ["::ffff:192.168.1.10"],
    "big.example": [PUBLIC_IP],
    "slow.example": [PUBLIC_IP],
}


def fake_resolver(host: str, port: int) -> list[str]:
    if host not in DNS:
        raise OSError("NXDOMAIN")
    return DNS[host]


def _page(name: str) -> httpx.Response:
    return httpx.Response(
        200, headers={"content-type": "text/html; charset=utf-8"}, content=(FIX / name).read_bytes()
    )


class Site:
    """MockTransport handler: a tiny fictional internet. Records every request."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        assert request.headers["user-agent"] == BOT_UA
        u = str(request.url)
        host = request.url.host
        if host == "careers.fernbrook.example":
            return _page("jsonld_graph.html")
        if host == "jobs.quillmoor.example":
            return _page("jsonld_remote.html")
        if host == "lumenwick.example":
            return _page("og_job.html")
        if host == "blog.fictional.example":
            return _page("not_a_job.html")
        if host == "brindle.example":
            return _page("listing.html")
        if u == "https://boards-api.greenhouse.io/v1/boards/gildwater/jobs/7012345":
            return httpx.Response(200, json=json.loads((FIX / "greenhouse_job.json").read_text()))
        if u.startswith("https://boards-api.greenhouse.io/"):
            return httpx.Response(404, json={"status": 404})
        if u.startswith("https://api.lever.co/v0/postings/tallowcraft/4f1d2c3b-aaaa-4bbb-8ccc-123456789abc"):
            return httpx.Response(200, json=json.loads((FIX / "lever_posting.json").read_text()))
        if host == "redirector.example":
            n = int(request.url.params.get("n", "0"))
            target = {
                "private": "http://sneaky.example/admin",
                "metadata": "http://169.254.169.254/latest/meta-data/",
                "ok": "https://careers.fernbrook.example/jobs/senior-data-engineer/",
                "loop": f"https://redirector.example/?n={n + 1}&to=loop",
            }[request.url.params.get("to", "ok")]
            return httpx.Response(302, headers={"location": target})
        if host == "big.example":
            return httpx.Response(
                200, headers={"content-type": "text/html"}, content=b"x" * (3 * 1024 * 1024 + 1)
            )
        raise AssertionError(f"unexpected request to {u}")


def make_fetcher(site: Site | None = None, **kw) -> SafeFetcher:
    return SafeFetcher(
        transport=httpx.MockTransport(site or Site()),
        resolver=fake_resolver,
        spacer=Spacer(gap=0.0),
        sleep=lambda s: None,
        **kw,
    )


# --- routes --------------------------------------------------------------------------------------------------------


def test_classify_routes():
    assert classify("https://boards.greenhouse.io/gildwater/jobs/7012345?gh_src=x") == Route(
        "greenhouse", "gildwater", "7012345", "boards.greenhouse.io"
    )
    assert classify("https://job-boards.greenhouse.io/embed/job_app?for=acme&token=123").kind == "greenhouse"
    r = classify("https://jobs.eu.lever.co/acme/4F1D2C3B-AAAA-4BBB-8CCC-123456789ABC/apply")
    assert (r.kind, r.slug, r.job_id) == ("lever", "acme", "4f1d2c3b-aaaa-4bbb-8ccc-123456789abc")
    assert classify("https://jobs.ashbyhq.com/acme/4f1d2c3b-aaaa-4bbb-8ccc-123456789abc").kind == "ashby"
    assert classify("https://apply.workable.com/acme/j/ab12cd34/").job_id == "AB12CD34"
    assert (
        classify("https://jobs.smartrecruiters.com/AcmeCo/744000012345678-data-engineer").kind
        == "smartrecruiters"
    )
    assert classify("https://acme.recruitee.com/o/backend-engineer").slug == "acme"
    wd = classify("https://acme.wd5.myworkdayjobs.com/en-US/External/job/Pune/Data-Engineer_JR123")
    assert (wd.kind, wd.slug, wd.extra, wd.job_id) == (
        "workday",
        "acme",
        "External",
        "job/Pune/Data-Engineer_JR123",
    )
    assert classify("https://careers.fictional.example/jobs/42").kind == "page"


@pytest.mark.parametrize(
    "url",
    [
        "https://www.naukri.com/job-listings-x-281025500123",
        "https://in.indeed.com/viewjob?jk=0123456789abcdef",
        "https://www.glassdoor.co.in/job-listing/j?jl=1009512345678",
        "https://wellfound.com/jobs/2891234-x",
        "https://www.instahyre.com/job-312345-x/",
        "https://www.foundit.in/job/x-34567890",
    ],
)
def test_blocked_platforms_are_unsupported(url):
    with pytest.raises(PasteError) as e:
        classify(url)
    assert (
        e.value.code == "unsupported_url" and "browser extension or import the alert email" in e.value.detail
    )


def test_linkedin_is_unsupported_with_extension_hint():
    with pytest.raises(PasteError) as e:
        classify("https://www.linkedin.com/jobs/view/4012345678/")
    assert e.value.code == "unsupported_url" and "extension" in e.value.detail


# --- SSRF guard ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url,code",
    [
        ("http://127.0.0.1/", "blocked_host"),
        ("http://10.0.0.5/jobs/1", "blocked_host"),
        ("http://169.254.169.254/latest/meta-data/", "blocked_host"),
        ("http://localhost:8080/", "blocked_host"),
        ("http://[::1]/", "blocked_host"),
        ("http://[::ffff:127.0.0.1]/", "blocked_host"),
        ("http://192.168.0.1/", "blocked_host"),
        ("http://100.64.0.1/", "blocked_host"),
        ("http://0.0.0.0/", "blocked_host"),
        ("http://metadata.google.internal/", "blocked_host"),
        ("http://intranet/", "blocked_host"),
        ("https://careers.fernbrook.example:22/", "blocked_host"),
        ("file:///etc/passwd", "unsupported_url"),
        ("gopher://careers.fernbrook.example/", "unsupported_url"),
        ("https://user:pw@careers.fernbrook.example/", "unsupported_url"),
    ],
)
def test_check_url_refuses(url, code):
    with pytest.raises(PasteError) as e:
        check_url(url)
    assert e.value.code == code


def test_ip_allowed():
    assert ip_allowed(PUBLIC_IP) and ip_allowed("2606:4700:4700::1111")
    for ip in (
        "127.0.0.1",
        "10.1.1.1",
        "172.16.0.1",
        "169.254.169.254",
        "::1",
        "fd00::1",
        "fe80::1",
        "224.0.0.1",
    ):
        assert not ip_allowed(ip), ip
    assert not ip_allowed("::ffff:10.0.0.1") and not ip_allowed("not-an-ip")


@pytest.mark.parametrize(
    "url,code",
    [
        ("http://sneaky.example/", "blocked_host"),  # DNS answer is private
        ("http://metadata.example/", "blocked_host"),
        ("http://v6.example/", "blocked_host"),
        ("http://mapped.example/", "blocked_host"),
        ("http://rebind.example/", "blocked_host"),  # any private answer blocks
        ("https://redirector.example/?to=private", "blocked_host"),  # redirect to a private host
        ("https://redirector.example/?to=metadata", "blocked_host"),  # redirect to the metadata IP
        ("https://redirector.example/?to=loop", "fetch_failed"),  # more than 5 redirects
        ("https://big.example/", "fetch_failed"),  # over 3 MB
        ("https://nxdomain.example/", "fetch_failed"),
    ],
)
def test_fetcher_refuses(url, code):
    site = Site()
    f = make_fetcher(site)
    with pytest.raises(PasteError) as e:
        f.get(url)
    assert e.value.code == code
    assert all(r.url.host not in ("sneaky.example", "169.254.169.254") for r in site.seen)


def test_redirect_to_public_is_followed_and_capped_at_five():
    site = Site()
    r = make_fetcher(site).get("https://redirector.example/?to=ok")
    assert r.status == 200 and r.url == "https://careers.fernbrook.example/jobs/senior-data-engineer/"
    site2 = Site()
    with pytest.raises(PasteError):
        make_fetcher(site2).get("https://redirector.example/?to=loop")
    assert len(site2.seen) == 6  # the first request + 5 redirects, then stop


def test_guarded_backend_rechecks_at_connect_time():
    """DNS rebinding: the connection itself resolves again and refuses a private answer before connecting."""
    answers = iter([[PUBLIC_IP], ["127.0.0.1"]])
    backend = _GuardedBackend(lambda h, p: next(answers))
    f = SafeFetcher(resolver=lambda h, p: [PUBLIC_IP], spacer=Spacer(gap=0.0))
    f._client._transport._pool._network_backend = (
        backend  # the real (guarded) transport, pinned to our backend
    )
    next(answers)  # the pre-check got the public answer; the connect gets 127.0.0.1
    with pytest.raises(PasteError) as e:
        f.get("http://rebind.example/")
    assert e.value.code == "blocked_host"


def test_per_host_spacing():
    now = [100.0]
    sp = Spacer(gap=2.0, clock=lambda: now[0])
    assert sp.reserve("a.example", 4.0) == 0.0
    assert sp.reserve("a.example", 4.0) == 2.0  # second request waits 2 s
    assert sp.reserve("b.example", 4.0) == 0.0  # other hosts are independent
    assert sp.reserve("a.example", 4.0) == 4.0
    with pytest.raises(PasteError) as e:
        sp.reserve("a.example", 4.0)  # would wait 6 s: refuse instead of queueing
    assert e.value.code == "fetch_failed"
    now[0] += 10
    assert sp.reserve("a.example", 4.0) == 0.0


def test_fetcher_sleeps_for_spacing():
    slept: list[float] = []
    f = SafeFetcher(
        transport=httpx.MockTransport(Site()),
        resolver=fake_resolver,
        spacer=Spacer(gap=2.0),
        sleep=slept.append,
    )
    f.get("https://lumenwick.example/careers/backend-engineer")
    f.get("https://lumenwick.example/careers/backend-engineer")
    assert len(slept) == 1 and 1.5 < slept[0] <= 2.0


# --- page parsing ----------------------------------------------------------------------------------------------------


def test_jsonld_graph_page():
    doc = (FIX / "jsonld_graph.html").read_text()
    raw, method = from_page("https://careers.fernbrook.example/jobs/senior-data-engineer/", doc, "x")
    assert method == "jsonld"
    assert (raw.title, raw.company_name) == ("Senior Data Engineer", "Fernbrook Analytics")
    assert raw.location_raw == "Pune, Maharashtra, IN / Bengaluru, Karnataka, IN"
    assert (raw.city, raw.region, raw.country) == ("Pune", "Maharashtra", "IN")
    assert (raw.salary_min, raw.salary_max, raw.salary_currency, raw.salary_period) == (
        2800000,
        3600000,
        "INR",
        "year",
    )
    assert raw.posted_at == "2026-10-20T00:00:00Z" and raw.employment_type_raw == "FULL_TIME"
    assert raw.description_html.startswith("<p>Build <strong>Spark")
    assert raw.extra["identifier"] == "FB-1042"


def test_jsonld_remote_array_cdata():
    doc = (FIX / "jsonld_remote.html").read_text()
    assert len(find_jobpostings(doc)) == 1
    raw, method = from_page("https://jobs.quillmoor.example/openings/platform", doc, "x")
    assert method == "jsonld" and raw.company_name == "Quillmoor Systems"
    assert raw.location_raw == "Remote (India)" and raw.workplace_raw == "remote" and raw.country == "India"
    assert (raw.salary_min, raw.salary_max, raw.salary_currency, raw.salary_period) == (55, 55, "USD", "hour")


def test_opengraph_only_on_clear_job_pages():
    doc = (FIX / "og_job.html").read_text()
    raw, method = from_page("https://lumenwick.example/careers/backend-engineer", doc, "x")
    assert method == "opengraph" and (raw.title, raw.company_name) == ("Backend Engineer", "Lumenwick")
    # same page on a non-job path: not trusted
    assert from_page("https://lumenwick.example/about", doc, "x")[0] is None
    assert (
        from_page("https://blog.fictional.example/posts/tips", (FIX / "not_a_job.html").read_text(), "x")[0]
        is None
    )
    # a listing with several postings is not one job
    assert from_page("https://brindle.example/careers", (FIX / "listing.html").read_text(), "x")[0] is None
    # ...unless the URL names one of them
    raw, _ = from_page("https://brindle.example/jobs/2", (FIX / "listing.html").read_text(), "x")
    assert raw.title == "Engineer"


# --- API ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def api(tmp_path):
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app",
        JOBLENS_DB_PATH=tmp_path / "paste.db",
        JOBLENS_LLM_ENABLED=False,
    )
    app = create_app(settings)
    site = Site()
    app.dependency_overrides[paste_api.get_fetcher] = lambda: make_fetcher(site)
    with TestClient(app, base_url="https://testserver") as client:
        token, sid = pstore.new_guest_session(app.state.db)
        client.cookies.set("jl_sid", token)
        yield client, app, sid, site


def test_paste_requires_session(tmp_path):
    settings = Settings(PUBLIC_BASE_URL="https://getjoblens.vercel.app", JOBLENS_DB_PATH=tmp_path / "p.db")
    with TestClient(create_app(settings), base_url="https://testserver") as client:
        r = client.post("/api/paste", json={"url": "https://careers.fernbrook.example/jobs/x"})
        assert r.status_code == 401 and r.json()["error"] == "no_session"


def test_paste_greenhouse_uses_api_and_is_idempotent(api):
    client, app, sid, site = api
    url = "https://boards.greenhouse.io/gildwater/jobs/7012345?gh_src=abc"
    r = client.post("/api/paste", json={"url": url})
    assert r.status_code == 200, r.text
    b = r.json()
    assert (
        b["method"] == "greenhouse" and b["created"] is True and b["public"] is False and b["match"] is None
    )
    assert (b["title"], b["company"], b["location"]) == (
        "Senior Backend Engineer, Payments",
        "Gildwater Fictional Inc",
        "Bengaluru, Karnataka, India",
    )
    assert [str(x.url) for x in site.seen] == [
        "https://boards-api.greenhouse.io/v1/boards/gildwater/jobs/7012345"
    ]
    link = app.state.db.execute("SELECT via, platform, session_id FROM user_jobs").fetchone()
    assert tuple(link) == ("paste", "greenhouse", sid)
    r2 = client.post("/api/paste", json={"url": url})
    assert r2.json()["job_id"] == b["job_id"] and r2.json()["created"] is False


def _public(app, source: str, ext: str, title: str, company: str, url: str) -> None:
    from joblens.ingest.models import RawJob
    from joblens.ingest.normalize import normalize
    from joblens.ingest.store import ensure_source, upsert_jobs

    ensure_source(app.state.db, source, "ats")
    raw = RawJob(source_id=source, external_id=ext, title=title, company_name=company, source_url=url)
    upsert_jobs(app.state.db, [normalize(raw)])


def test_paste_links_to_indexed_public_job_without_fetching(api):
    client, app, _, site = api
    lever = "https://jobs.lever.co/tallowcraft/4f1d2c3b-aaaa-4bbb-8ccc-123456789abc"
    _public(app, "lever", "tallowcraft:4f1d", "Product Designer", "Tallowcraft", lever)
    r = client.post("/api/paste", json={"url": lever + "/apply?lever-source=x"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert (b["method"], b["public"], b["created"], b["title"]) == ("index", True, False, "Product Designer")
    assert site.seen == []  # nothing fetched
    link = app.state.db.execute("SELECT via, platform FROM user_jobs").fetchone()
    assert tuple(link) == ("paste", "lever")
    # a LinkedIn job the guest connector indexed: linked, LinkedIn never contacted
    _public(
        app,
        "linkedin_guest",
        "4019999999",
        "Data Engineer",
        "Fictional Lakes",
        "https://www.linkedin.com/jobs/view/4019999999",
    )
    r = client.post(
        "/api/paste",
        json={"url": "https://in.linkedin.com/jobs/view/data-engineer-at-fictional-lakes-4019999999?trk=x"},
    )
    assert r.status_code == 200 and r.json()["method"] == "index" and r.json()["public"] is True
    assert site.seen == []


def test_paste_ats_links_to_public_job_by_canonical_url(api):
    client, app, _, _ = api
    _public(app, "greenhouse", "gildwater:7012345", "Senior Backend Engineer, Payments", "Gildwater Fictional Inc",
            "https://boards.greenhouse.io/gildwater/jobs/7012345")  # fmt: skip
    r = client.post(
        "/api/paste", json={"url": "https://boards.greenhouse.io/embed/job_app?for=gildwater&token=7012345"}
    )
    assert r.status_code == 200 and r.json()["method"] == "greenhouse" and r.json()["public"] is True


def test_paste_generic_pages(api):
    client, *_ = api
    r = client.post(
        "/api/paste", json={"url": "https://careers.fernbrook.example/jobs/senior-data-engineer/"}
    )
    assert (
        r.status_code == 200
        and r.json()["method"] == "jsonld"
        and r.json()["company"] == "Fernbrook Analytics"
    )
    r = client.post("/api/paste", json={"url": "https://lumenwick.example/careers/backend-engineer"})
    assert r.status_code == 200 and r.json()["method"] == "opengraph"
    r = client.post("/api/paste", json={"url": "https://blog.fictional.example/posts/tips"})
    assert r.status_code == 422 and r.json()["error"] == "no_job_found"


@pytest.mark.parametrize(
    "url,code",
    [
        ("https://www.linkedin.com/jobs/view/4012345678/", "unsupported_url"),
        ("https://www.naukri.com/job-listings-x-281025500123", "unsupported_url"),
        ("http://169.254.169.254/latest/meta-data/", "blocked_host"),
        ("http://sneaky.example/jobs/1", "blocked_host"),
        ("https://redirector.example/?to=private", "blocked_host"),
        ("ftp://careers.fernbrook.example/jobs/1", "unsupported_url"),
    ],
)
def test_paste_errors(api, url, code):
    client, *_ = api
    r = client.post("/api/paste", json={"url": url})
    assert r.status_code == 422 and r.json()["error"] == code and r.json()["detail"]


def test_paste_bad_body(api):
    client, *_ = api
    assert client.post("/api/paste", json={"nope": 1}).status_code == 400
    assert (
        client.post(
            "/api/paste", content=b"not json", headers={"content-type": "application/json"}
        ).status_code
        == 400
    )


def test_paste_scores_against_owned_profile(api, monkeypatch):
    from joblens.match import embed as E
    from tests.test_match_api import PREFS, PROFILE
    from tests.test_match_retrieve import FakeEmbedder

    client, app, sid, _ = api
    E.set_query_embedder(FakeEmbedder())
    try:
        pid = pstore.insert_profile(app.state.db, sid, "a" * 64, PROFILE, PREFS, "disabled")
        _, other_sid = pstore.new_guest_session(app.state.db)
        other_pid = pstore.insert_profile(app.state.db, other_sid, "b" * 64, PROFILE, PREFS, "disabled")
        url = "https://careers.fernbrook.example/jobs/senior-data-engineer/"
        m = client.post("/api/paste", json={"url": url, "profile_id": pid}).json()["match"]
        assert 0 <= m["score"] <= 100
        assert set(m["components"]) == {
            "title",
            "skills",
            "seniority",
            "location",
            "freshness",
            "salary",
            "competition",
        }
        # someone else's profile: stored, but no score
        assert client.post("/api/paste", json={"url": url, "profile_id": other_pid}).json()["match"] is None
    finally:
        E.set_query_embedder(None)
