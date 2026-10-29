"""Feed and Workday connectors against fictional payloads shaped like the real APIs (MockTransport, no network)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest

from joblens.db import connect, migrate
from joblens.ingest.base import get_connector
from joblens.ingest.http import PoliteClient, SourceBlocked
from joblens.ingest.run import run_source
from joblens.ingest.sources import _keys
from joblens.ingest.sources.workday import (
    clean_company,
    location_from_path,
    posted_on_to_iso,
    workday_targets,
)

KEY_NAMES = (
    "ADZUNA_APP_ID",
    "ADZUNA_APP_KEY",
    "JOOBLE_API_KEY",
    "USAJOBS_API_KEY",
    "USAJOBS_EMAIL",
    "JOBLENS_FEED_MAX_PAGES",
)


@pytest.fixture(autouse=True)
def no_real_keys(monkeypatch, tmp_path):
    """Never read the real ~/.hermes/.env in tests."""
    for k in KEY_NAMES:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(_keys, "ENV_FILE", tmp_path / "missing.env")


def mk_client(handler, calls=None):
    def wrapped(request: httpx.Request):
        if calls is not None:
            calls.append(request)
        return handler(request)

    return PoliteClient(min_interval=0, transport=httpx.MockTransport(wrapped), sleep=lambda s: None)


# --------------------------------------------------------------------------------------------------- Workday


def wd_posting(i: int) -> dict:
    return {
        "title": f"Fictional Engineer {i}",
        "externalPath": f"/job/California---San-Francisco/Fictional-Engineer-{i}_JR{i:04d}",
        "locationsText": "3 Locations" if i % 2 else "Berlin, Germany",
        "postedOn": ["Posted Today", "Posted Yesterday", "Posted 3 Days Ago", "Posted 30+ Days Ago"][i % 4],
        "bulletFields": [f"JR{i:04d}"],
    }


def wd_handler(total: int, reported_total: int | None = None, calls: list | None = None):
    postings = [wd_posting(i) for i in range(total)]

    def handler(request: httpx.Request):
        assert request.url.host == "fictco.wd5.myworkdayjobs.com"
        if request.method == "GET":  # detail call for the hiring organisation
            assert request.url.path.startswith("/wday/cxs/fictco/Careers/job/")
            return httpx.Response(200, json={"hiringOrganization": {"name": "100 Fictional Co, Inc."}})
        assert request.url.path == "/wday/cxs/fictco/Careers/jobs"
        body = json.loads(request.content)
        if calls is not None:
            calls.append(body["offset"])
        off, lim = body["offset"], body["limit"]
        # Workday reports `total` on the first page only.
        rt = (reported_total if reported_total is not None else total) if off == 0 else 0
        return httpx.Response(200, json={"total": rt, "jobPostings": postings[off : off + lim], "facets": []})

    return handler


def test_workday_relative_dates():
    now = datetime(2026, 10, 29, 15, 0, tzinfo=UTC)
    assert posted_on_to_iso("Posted Today", now) == ("2026-10-29T00:00:00Z", False)
    assert posted_on_to_iso("Posted Yesterday", now) == ("2026-10-28T00:00:00Z", False)
    assert posted_on_to_iso("Posted 3 Days Ago", now) == ("2026-10-26T00:00:00Z", False)
    assert posted_on_to_iso("Posted 30+ Days Ago", now) == ("2026-09-29T00:00:00Z", True)
    assert posted_on_to_iso("Something else", now) == (None, False)
    assert posted_on_to_iso(None, now) == (None, False)


def test_workday_helpers():
    assert workday_targets(
        ["acme.wd1/External", "acme.wd1/external", "acme.wd5/Other", "junk line", "beta.wd3/Site/extra"]
    ) == ["acme.wd1/External", "acme.wd5/Other"]
    assert location_from_path("/job/California---San-Francisco/Title_JR1") == "California, San Francisco"
    assert location_from_path("/other") is None
    assert clean_company("100 Salesforce, Inc.") == "Salesforce, Inc."
    assert clean_company("Fictional Corp - 1000") == "Fictional Corp"
    assert clean_company("2020 Companies, Inc.", "2020companies") == "2020 Companies, Inc."
    cases = {
        "FGCU Florida Gulf Coast University": "Florida Gulf Coast University",
        "BCCC Bucks County Community College": "Bucks County Community College",
        "INABB ABB India Limited": "ABB India Limited",
        "USA - 3310 Fictional Pharma U.S.A., Inc.": "Fictional Pharma U.S.A., Inc.",
        "United Kingdom  Fictional Budget UK Limited": "Fictional Budget UK Limited",
        "MBDA UK": "MBDA UK",
        "NASCAR Event Management, LLC": "NASCAR Event Management, LLC",
        "Palo Alto Networks, Inc.": "Palo Alto Networks, Inc.",
    }
    for raw, want in cases.items():
        assert clean_company(raw) == want, raw


def test_workday_pages_until_total_and_maps_fields():
    offsets: list[int] = []
    client = mk_client(wd_handler(45, calls=offsets))
    res = get_connector("workday").fetch(client, "fictco.wd5/Careers")
    assert offsets == [0, 20, 40]
    assert res.complete is True and res.error is None
    assert len(res.jobs) == 45
    j0, j1, j3 = res.jobs[0], res.jobs[1], res.jobs[3]
    assert j0.external_id == "fictco.wd5/Careers:/job/California---San-Francisco/Fictional-Engineer-0_JR0000"
    assert j0.source_url == (
        "https://fictco.wd5.myworkdayjobs.com/Careers/job/California---San-Francisco/Fictional-Engineer-0_JR0000"
    )
    assert j0.company_name == "Fictional Co, Inc."
    assert j0.location_raw == "Berlin, Germany"
    assert j1.location_raw == "California, San Francisco" and j1.extra["locations_text"] == "3 Locations"
    assert j0.extra["req_id"] == "JR0000" and j0.description_html is None
    assert j0.posted_at == f"{datetime.now(UTC).date().isoformat()}T00:00:00Z"
    assert j3.extra["posted_approx"] is True and "posted_approx" not in j0.extra
    assert j0.company_ats == "workday" and j0.company_ats_slug == "fictco.wd5/Careers"


def test_workday_cap_means_incomplete(monkeypatch):
    monkeypatch.setattr("joblens.ingest.sources.workday.MAX_JOBS_PER_SITE", 40)
    offsets: list[int] = []
    client = mk_client(wd_handler(100, calls=offsets))
    res = get_connector("workday").fetch(client, "fictco.wd5/Careers")
    assert offsets == [0, 20] and len(res.jobs) == 40 and res.complete is False


def test_workday_short_page_before_total_is_incomplete():
    client = mk_client(wd_handler(25, reported_total=200))
    res = get_connector("workday").fetch(client, "fictco.wd5/Careers")
    assert len(res.jobs) == 25 and res.complete is False


def test_workday_missing_site_and_company_fallback():
    def handler(request):
        return httpx.Response(404, json={})

    res = get_connector("workday").fetch(mk_client(handler), "fictco.wd5/Careers")
    assert res.jobs == [] and res.complete is False and "404" in res.error

    def handler2(request):
        if request.method == "GET":
            return httpx.Response(500)
        return httpx.Response(200, json={"total": 1, "jobPostings": [wd_posting(0)]})

    client = PoliteClient(
        min_interval=0, transport=httpx.MockTransport(handler2), sleep=lambda s: None, retries=0
    )
    res2 = get_connector("workday").fetch(client, "fict_co.wd5/Careers")
    assert res2.jobs[0].company_name == "Fict Co" and res2.complete is True


def test_workday_blocked_midway_keeps_jobs_but_not_complete():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={})
        off = json.loads(request.content)["offset"]
        if off >= 20:
            return httpx.Response(429)
        return httpx.Response(200, json={"total": 60, "jobPostings": [wd_posting(i) for i in range(20)]})

    res = get_connector("workday").fetch(mk_client(handler), "fictco.wd5/Careers")
    assert len(res.jobs) == 20 and res.complete is False and "blocked" in res.error
    with pytest.raises(SourceBlocked):
        get_connector("workday").fetch(mk_client(lambda r: httpx.Response(429)), "fictco.wd5/Careers")


def test_workday_run_source_closes_dropped(tmp_path):
    conn = connect(tmp_path / "j.db")
    migrate(conn)
    out = run_source(conn, "workday", targets=["fictco.wd5/Careers"], client=mk_client(wd_handler(5)))
    assert out["new"] + out.get("merged", 0) == 5 and out["ok_targets"] == 1
    out2 = run_source(conn, "workday", targets=["fictco.wd5/Careers"], client=mk_client(wd_handler(4)))
    assert out2["closed"] == 1


# --------------------------------------------------------------------------------------------------- Himalayas

HIMA_JOB = {
    "title": "Fictional Data Engineer",
    "excerpt": "Short.",
    "companyName": "Fictional Remote Ltd",
    "companySlug": "fictional-remote",
    "employmentType": "Full Time",
    "minSalary": 90000,
    "maxSalary": 120000,
    "salaryPeriod": "annual",
    "seniority": ["Senior"],
    "currency": "USD",
    "locationRestrictions": ["Canada"],
    "timezoneRestrictions": [-5],
    "categories": ["Data-Engineer"],
    "parentCategories": ["Data"],
    "description": "<p>Pipelines.</p>",
    "pubDate": 1793289726,
    "expiryDate": 1798473725,
    "applicationLink": "https://himalayas.app/companies/fictional-remote/jobs/data-engineer?utm_source=api",
    "guid": "https://himalayas.app/companies/fictional-remote/jobs/data-engineer",
}


def hima_page(n: int, start: int) -> list[dict]:
    return [
        HIMA_JOB | {"guid": f"https://himalayas.app/companies/fictional-remote/jobs/job-{i}"}
        for i in range(start, start + n)
    ]


def test_himalayas_cursor_paging_and_mapping():
    seen = []

    def handler(request):
        seen.append(dict(request.url.params))
        cur = request.url.params.get("cursor")
        if cur is None:
            return httpx.Response(200, json={"jobs": hima_page(20, 0), "nextCursor": "c1", "totalCount": 50})
        if cur == "c1":
            return httpx.Response(200, json={"jobs": hima_page(20, 20), "nextCursor": "c2"})
        return httpx.Response(200, json={"jobs": hima_page(5, 40), "nextCursor": None})

    res = get_connector("himalayas").fetch(mk_client(handler), "")
    assert len(res.jobs) == 45 and res.complete is False
    assert [s.get("cursor") for s in seen] == [None, "c1", "c2"] and seen[0]["limit"] == "20"
    j = res.jobs[0]
    assert j.external_id == "companies/fictional-remote/jobs/job-0"
    assert j.source_url == "https://himalayas.app/companies/fictional-remote/jobs/job-0"
    assert j.workplace_raw == "remote" and j.country == "Canada"
    assert (j.salary_min, j.salary_max, j.salary_currency, j.salary_period) == (
        90000.0,
        120000.0,
        "USD",
        "year",
    )
    assert j.seniority_raw == "Senior" and j.posted_at == 1793289726


def test_himalayas_respects_cap(monkeypatch):
    monkeypatch.setenv("JOBLENS_FEED_MAX_PAGES", "2")
    calls = []
    client = mk_client(
        lambda r: httpx.Response(200, json={"jobs": hima_page(20, 0), "nextCursor": "x"}), calls
    )
    res = get_connector("himalayas").fetch(client, "")
    assert len(calls) == 2 and res.complete is False


def test_himalayas_search():
    def handler(request):
        assert request.url.path == "/jobs/api/search"
        assert request.url.params["q"] == "python" and request.url.params["country"] == "India"
        return httpx.Response(200, json={"jobs": hima_page(3, 0)})

    out = get_connector("himalayas").search(mk_client(handler), "python", "India")
    assert len(out) == 3 and out[0].source_id == "himalayas"


# --------------------------------------------------------------------------------------------------- The Muse

MUSE_JOB = {
    "contents": "<p>Write code.</p>",
    "name": "Fictional Software Engineer II",
    "publication_date": "2026-10-22T02:42:41Z",
    "id": 1,
    "locations": [{"name": "San Francisco, CA"}, {"name": "Sunnyvale, CA"}],
    "categories": [{"name": "Software Engineering"}],
    "levels": [{"name": "Mid Level", "short_name": "mid"}],
    "refs": {"landing_page": "https://www.themuse.com/jobs/fictional/software-engineer-ii"},
    "company": {"id": 9, "short_name": "fictional", "name": "Fictional Rides"},
}


def test_themuse_pages_and_mapping():
    calls = []

    def handler(request):
        page = int(request.url.params["page"])
        assert request.url.params["descending"] == "true"
        results = [MUSE_JOB | {"id": page * 100 + i + 1} for i in range(20)] if page < 3 else []
        return httpx.Response(200, json={"page": page, "page_count": 3, "total": 60, "results": results})

    res = get_connector("themuse").fetch(mk_client(handler, calls), "")
    assert len(calls) == 3 and len(res.jobs) == 60 and res.complete is False
    j = res.jobs[0]
    assert j.external_id == "1" and j.company_name == "Fictional Rides"
    assert j.location_raw == "San Francisco, CA; Sunnyvale, CA" and j.seniority_raw == "Mid Level"
    assert j.source_url == "https://www.themuse.com/jobs/fictional/software-engineer-ii"
    assert get_connector("themuse").client_options["min_interval"] >= 7.2  # 500 requests/hour


def test_themuse_search_maps_category():
    def handler(request):
        assert request.url.params["category"] == "Software Engineering"
        assert request.url.params["location"] == "New York, NY"
        return httpx.Response(200, json={"results": [MUSE_JOB]})

    out = get_connector("themuse").search(mk_client(handler), "software engineer", "New York, NY")
    assert len(out) == 1


# --------------------------------------------------------------------------------------------------- Arbeitnow

AN_JOB = {
    "slug": "fictional-backend-developer-berlin-1",
    "company_name": "Fiktiv GmbH",
    "title": "Backend Developer (m/w/d)",
    "description": "<p>Go und Python.</p>",
    "remote": True,
    "url": "https://www.arbeitnow.com/jobs/companies/fiktiv-gmbh/fictional-backend-developer-berlin-1",
    "tags": ["Software Development"],
    "job_types": ["Vollzeit", "berufserfahren"],
    "location": "Berlin",
    "created_at": 1793293252,
}


def an_handler(pages: int):
    def handler(request):
        page = int(request.url.params["page"])
        data = [AN_JOB | {"slug": f"job-{page}-{i}"} for i in range(3)] if page <= pages else []
        nxt = f"https://www.arbeitnow.com/api/job-board-api?page={page + 1}" if page < pages else None
        return httpx.Response(200, json={"data": data, "links": {"next": nxt}, "meta": {}})

    return handler


def test_arbeitnow_reads_to_end_is_complete():
    res = get_connector("arbeitnow").fetch(mk_client(an_handler(2)), "")
    assert len(res.jobs) == 6 and res.complete is True
    j = res.jobs[0]
    assert j.workplace_raw == "remote" and j.employment_type_raw == "full time" and j.seniority_raw == "mid"
    assert j.source_url.startswith("https://www.arbeitnow.com/jobs/") and j.posted_at == 1793293252


def test_arbeitnow_capped_is_incomplete(monkeypatch):
    monkeypatch.setenv("JOBLENS_FEED_MAX_PAGES", "2")
    res = get_connector("arbeitnow").fetch(mk_client(an_handler(5)), "")
    assert len(res.jobs) == 6 and res.complete is False


def test_arbeitnow_empty_feed_never_complete():
    res = get_connector("arbeitnow").fetch(mk_client(an_handler(0)), "")
    assert res.jobs == [] and res.complete is False


# --------------------------------------------------------------------------------------------------- Jobicy


def test_jobicy_mapping():
    payload = {
        "jobCount": 2,
        "jobs": [
            {
                "id": 7,
                "url": "https://jobicy.com/jobs/7-fictional-writer",
                "jobTitle": "Senior Technical Writer",
                "companyName": "Fictional Kong",
                "jobIndustry": ["Content & Editorial"],
                "jobType": ["Full-Time"],
                "jobGeo": "Poland",
                "jobLevel": "Senior",
                "jobDescription": "<p>Docs.</p>",
                "pubDate": "2026-10-29T11:58:25+00:00",
                "salaryMin": 270895,
                "salaryMax": 366505,
                "salaryCurrency": "PLN",
                "salaryPeriod": "yearly",
            },
            {
                "id": 8,
                "url": "https://jobicy.com/jobs/8-x",
                "jobTitle": "Support Agent",
                "companyName": "Fictional Help",
                "jobType": ["Contract"],
                "jobGeo": "Germany,  Ireland,  UK",
                "jobLevel": "Any",
                "pubDate": "2026-10-29T11:00:00+00:00",
            },
        ],
    }

    def handler(request):
        assert request.url.params["count"] == "100"
        return httpx.Response(200, json=payload)

    res = get_connector("jobicy").fetch(mk_client(handler), "")
    assert res.complete is False and len(res.jobs) == 2
    a, b = res.jobs
    assert a.country == "Poland" and a.workplace_raw == "remote" and a.employment_type_raw == "Full-Time"
    assert (a.salary_min, a.salary_max, a.salary_currency, a.salary_period) == (
        270895.0,
        366505.0,
        "PLN",
        "year",
    )
    assert a.source_url == "https://jobicy.com/jobs/7-fictional-writer"
    assert b.country is None and b.location_raw == "Germany,  Ireland,  UK" and b.seniority_raw is None
    assert b.salary_min is None and b.salary_currency is None


# --------------------------------------------------------------------------------------------------- RemoteOK


def test_remoteok_skips_legal_notice_and_junk():
    payload = [
        {"last_updated": 1, "legal": "API Terms of Service: link back to Remote OK."},
        {
            "slug": "remote-fictional-account-executive-1",
            "id": "1",
            "date": "2026-10-26T08:00:12+00:00",
            "company": "Fictional Huzzle",
            "position": "Account Executive",
            "tags": ["sales"],
            "description": "<p>Sell.</p>",
            "location": "",
            "apply_url": "https://remoteOK.com/remote-jobs/remote-fictional-account-executive-1",
            "salary_min": 0,
            "salary_max": 0,
            "url": "https://remoteOK.com/remote-jobs/remote-fictional-account-executive-1",
        },
        {
            "id": "2",
            "position": "Dev",
            "company": "F",
            "url": "https://remoteOK.com/2",
            "salary_min": 80000,
            "salary_max": 100000,
            "location": "Worldwide",
            "date": "2026-10-27T00:00:00+00:00",
        },  # fmt: skip
        {"id": "3", "position": "z", "location": "r", "url": "https://remoteOK.com/3"},
    ]
    res = get_connector("remoteok").fetch(mk_client(lambda r: httpx.Response(200, json=payload)), "")
    assert [j.external_id for j in res.jobs] == ["1", "2"] and res.complete is False
    a, b = res.jobs
    assert a.workplace_raw == "remote" and a.salary_min is None and a.location_raw == "Remote"
    assert a.source_url == "https://remoteOK.com/remote-jobs/remote-fictional-account-executive-1"
    assert a.extra["attribution"] == "Remote OK"
    assert (b.salary_min, b.salary_max, b.salary_currency) == (80000.0, 100000.0, "USD")


def test_feed_run_never_closes_unseen(tmp_path):
    """complete=False feeds (latest-N windows) must not mark older postings gone."""
    conn = connect(tmp_path / "j.db")
    migrate(conn)
    p1 = [
        {"id": str(i), "position": f"Fictional Role {i}", "company": "F", "url": f"https://remoteOK.com/{i}"}
        for i in range(1, 4)
    ]
    out = run_source(
        conn, "remoteok", client=mk_client(lambda r: httpx.Response(200, json=[{"legal": "x"}] + p1))
    )
    assert out["seen"] == 3
    out2 = run_source(conn, "remoteok", client=mk_client(lambda r: httpx.Response(200, json=[{}] + p1[:1])))
    assert out2["closed"] == 0


# --------------------------------------------------------------------------------------------------- keyed

ADZ = {
    "count": 2,
    "results": [
        {
            "id": "4001",
            "title": "Fictional Product Manager",
            "company": {"display_name": "Fictional Retail plc"},
            "location": {
                "display_name": "Shoreditch, London",
                "area": ["UK", "London", "East London", "Shoreditch"],
            },
            "description": "Own the roadmap...",
            "redirect_url": "https://www.adzuna.co.uk/jobs/land/ad/4001?se=x",
            "created": "2026-10-28T09:00:00Z",
            "salary_min": 60000,
            "salary_max": 75000,
            "salary_is_predicted": "0",
            "contract_time": "full_time",
            "contract_type": "permanent",
            "category": {"label": "IT Jobs"},
        },
        {
            "id": "4002",
            "title": "Fictional Analyst",
            "company": {"display_name": "Fictional Bank"},
            "location": {"display_name": "Leeds", "area": ["UK", "Yorkshire", "Leeds"]},
            "redirect_url": "https://www.adzuna.co.uk/jobs/land/ad/4002",
            "created": "2026-10-27T09:00:00Z",
            "salary_min": 40000,
            "salary_max": 40000,
            "salary_is_predicted": "1",
        },
    ],
}


def write_env(tmp_path, monkeypatch, text: str):
    p = tmp_path / ".env"
    p.write_text(text, encoding="utf-8")
    monkeypatch.setattr(_keys, "ENV_FILE", p)


def test_keyed_connectors_inert_without_keys():
    for sid in ("adzuna", "jooble", "usajobs"):
        assert list(get_connector(sid).targets()) == []
    assert get_connector("adzuna").search(mk_client(lambda r: httpx.Response(500)), "pm", "London") == []
    assert get_connector("jooble").search(mk_client(lambda r: httpx.Response(500)), "pm", "India") == []


def test_keys_loader_env_file(tmp_path, monkeypatch):
    write_env(
        tmp_path,
        monkeypatch,
        "# comment\nexport ADZUNA_APP_ID='fict-id'\nADZUNA_APP_KEY=\"fict-key\"\nJOOBLE_API_KEY=\nUSAJOBS_EMAIL=a@b.example\n",
    )
    assert _keys.get_key("ADZUNA_APP_ID") == "fict-id"
    assert _keys.get_keys("ADZUNA_APP_ID", "ADZUNA_APP_KEY") == {
        "ADZUNA_APP_ID": "fict-id",
        "ADZUNA_APP_KEY": "fict-key",
    }
    assert _keys.get_key("JOOBLE_API_KEY") is None
    assert _keys.get_keys("USAJOBS_API_KEY", "USAJOBS_EMAIL") is None
    assert "gb" in get_connector("adzuna").targets()
    assert get_connector("jooble").targets() == [] and get_connector("usajobs").targets() == []
    monkeypatch.setenv("ADZUNA_APP_ID", "from-env")
    assert _keys.get_key("ADZUNA_APP_ID") == "from-env"


def test_adzuna_fetch_and_search(monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "fict-id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "fict-key")
    reqs = []

    def handler(request):
        reqs.append(request)
        assert request.url.params["app_id"] == "fict-id" and request.url.params["results_per_page"] == "50"
        return httpx.Response(200, json=ADZ)

    res = get_connector("adzuna").fetch(mk_client(handler), "gb")
    assert reqs[0].url.path == "/v1/api/jobs/gb/search/1" and reqs[0].url.params["max_days_old"] == "30"
    assert len(reqs) == 1 and res.complete is False  # short page -> stop
    a, b = res.jobs
    assert (
        a.external_id == "gb:4001" and a.country == "GB" and a.city == "Shoreditch" and a.region == "London"
    )
    assert (a.salary_min, a.salary_max, a.salary_currency) == (60000.0, 75000.0, "GBP")
    assert a.employment_type_raw == "full time, permanent" and a.source_url.startswith(
        "https://www.adzuna.co.uk/"
    )
    assert b.salary_min is None and b.extra["salary_predicted"] is True
    out = get_connector("adzuna").search(mk_client(handler), "product manager", "us")
    assert (
        reqs[-1].url.path == "/v1/api/jobs/us/search/1" and reqs[-1].url.params["what"] == "product manager"
    )
    assert len(out) == 2


def test_adzuna_error_never_leaks_key(monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "fict-id")
    monkeypatch.setenv("ADZUNA_APP_KEY", "super-secret-key")
    with pytest.raises(RuntimeError) as ei:
        get_connector("adzuna").fetch(mk_client(lambda r: httpx.Response(401)), "gb")
    assert "super-secret-key" not in str(ei.value) and "401" in str(ei.value)


def test_jooble_fetch(monkeypatch):
    monkeypatch.setenv("JOOBLE_API_KEY", "fict-jooble")
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        assert request.method == "POST" and request.url.path == "/api/fict-jooble"
        return httpx.Response(
            200,
            json={
                "totalCount": 1,
                "jobs": [
                    {
                        "title": "Fictional Java Developer",
                        "location": "Pune, Maharashtra",
                        "snippet": "Spring Boot...",
                        "salary": "₹10,00,000 - ₹15,00,000 a year",
                        "source": "fictional-board.example",
                        "type": "Full-time",
                        "link": "https://jooble.org/desc/-123",
                        "company": "Fictional Tech",
                        "updated": "2026-10-28T00:00:00.0000000",
                        "id": -123,
                    }
                ],
            },
        )

    assert "India" in get_connector("jooble").targets()
    res = get_connector("jooble").fetch(mk_client(handler), "India")
    assert seen[0]["keywords"] == "" and seen[0]["location"] == "India"
    j = res.jobs[0]
    assert j.external_id == "India:-123" and j.posted_at == "2026-10-28T00:00:00" and j.country == "India"
    assert j.salary_raw.startswith("₹") and res.complete is False
    with pytest.raises(RuntimeError) as ei:
        get_connector("jooble").fetch(mk_client(lambda r: httpx.Response(403)), "India")
    assert "fict-jooble" not in str(ei.value)


def usa_item(i: int) -> dict:
    return {
        "MatchedObjectId": str(9000 + i),
        "MatchedObjectDescriptor": {
            "PositionID": f"FICT-{i}",
            "PositionTitle": "Fictional IT Specialist",
            "PositionURI": f"https://www.usajobs.gov/job/{9000 + i}",
            "ApplyURI": [f"https://www.usajobs.gov:443/GetJob/ViewDetails/{9000 + i}"],
            "PositionLocationDisplay": "Denver, Colorado",
            "PositionLocation": [
                {"LocationName": "Denver, Colorado", "CityName": "Denver", "CountryCode": "US"}
            ],
            "OrganizationName": "Fictional Agency",
            "DepartmentName": "Department of Fiction",
            "PositionSchedule": [{"Name": "Full-time", "Code": "1"}],
            "PositionOfferingType": [{"Name": "Permanent", "Code": "15317"}],
            "PositionRemuneration": [
                {"MinimumRange": "80000", "MaximumRange": "104000", "RateIntervalCode": "PA"}
            ],
            "PublicationStartDate": "2026-10-20T00:00:00.0000",
            "ApplicationCloseDate": "2026-11-20T23:59:59.9970",
            "UserArea": {"Details": {"JobSummary": "Keep systems running.", "TeleworkEligible": True}},
        },
    }


def test_usajobs_fetch_complete(monkeypatch):
    monkeypatch.setenv("USAJOBS_API_KEY", "fict-usa")
    monkeypatch.setenv("USAJOBS_EMAIL", "fict@example.org")
    pages = []

    def handler(request):
        assert request.headers["Authorization-Key"] == "fict-usa"
        assert request.headers["User-Agent"] == "fict@example.org"
        assert request.headers["Host"] == "data.usajobs.gov"
        page = int(request.url.params["Page"])
        pages.append(page)
        items = [usa_item(i) for i in range(2)] if page == 1 else [usa_item(2)]
        return httpx.Response(
            200, json={"SearchResult": {"SearchResultCountAll": 1001, "SearchResultItems": items}}
        )

    assert get_connector("usajobs").targets() == [""]
    res = get_connector("usajobs").fetch(mk_client(handler), "")
    assert pages == [1, 2, 3] and len(res.jobs) == 3 and res.complete is True
    j = res.jobs[0]
    assert (
        j.external_id == "9000" and j.city == "Denver" and j.country == "US" and j.workplace_raw == "hybrid"
    )
    assert (j.salary_min, j.salary_max, j.salary_currency, j.salary_period) == (
        80000.0,
        104000.0,
        "USD",
        "year",
    )
    assert (
        j.source_url == "https://www.usajobs.gov/job/9000" and j.employment_type_raw == "Full-time, Permanent"
    )


def test_usajobs_auth_error_is_reported(monkeypatch):
    monkeypatch.setenv("USAJOBS_API_KEY", "fict-usa")
    monkeypatch.setenv("USAJOBS_EMAIL", "fict@example.org")
    res = get_connector("usajobs").fetch(mk_client(lambda r: httpx.Response(401, json={})), "")
    assert res.jobs == [] and res.complete is False and res.error == "HTTP 401"
