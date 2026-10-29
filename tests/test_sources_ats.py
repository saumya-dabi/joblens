"""Mocked tests for the Lever, Ashby, Workable, Recruitee and SmartRecruiters connectors.

All payloads are fictional and only shaped like the real APIs (spike S1 samples).
"""

import httpx

from joblens.ingest.base import get_connector
from joblens.ingest.http import PoliteClient
from joblens.ingest.normalize import iso_utc


def client_for(routes: dict, seen: list | None = None) -> PoliteClient:
    """routes maps (host, path) -> payload (or a callable(request) -> payload); anything else is a 404.
    Requests made are appended to `seen`."""
    seen = seen if seen is not None else []

    def handler(request: httpx.Request):
        seen.append(request)
        key = (request.url.host, request.url.path)
        if key not in routes:
            return httpx.Response(404, json={"ok": False, "error": "Document not found"})
        payload = routes[key]
        if callable(payload):
            payload = payload(request)
        return httpx.Response(200, json=payload)

    return PoliteClient(min_interval=0, transport=httpx.MockTransport(handler), sleep=lambda s: None)


def by_id(jobs):
    return {j.external_id: j for j in jobs}


# --- Lever ---------------------------------------------------------------------------------------------------

LEVER = [
    {
        "id": "aaaa-1111",
        "text": "Senior Data Engineer",
        "categories": {
            "commitment": "Full-time",
            "department": "Engineering",
            "location": "Berlin",
            "team": "Data",
            "allLocations": ["Berlin", "Munich"],
        },
        "country": "DE",
        "createdAt": 1792767640768,
        "description": "<div><p>Fictional role.</p></div>",
        "lists": [{"text": "What you'll do", "content": "<li>Build pipelines</li>"}],
        "additional": "<div>Benefits</div>",
        "workplaceType": "hybrid",
        "hostedUrl": "https://jobs.lever.co/fictional/aaaa-1111",
        "applyUrl": "https://jobs.lever.co/fictional/aaaa-1111/apply",
        "salaryRange": {"currency": "EUR", "interval": "per-year-salary", "min": 70000, "max": 90000},
    },
    {
        "id": "bbbb-2222",
        "text": "Support Agent",
        "categories": {"location": "Remote"},
        "createdAt": 1792767640768,
        "workplaceType": "unspecified",
        "hostedUrl": "https://jobs.lever.co/fictional/bbbb-2222",
        "applyUrl": "https://jobs.lever.co/fictional/bbbb-2222/apply",
    },
]


def test_lever_mapping():
    client = client_for({("api.lever.co", "/v0/postings/fictional-co"): LEVER})
    res = get_connector("lever").fetch(client, "fictional-co")
    assert res.complete and res.error is None and len(res.jobs) == 2
    j = by_id(res.jobs)["fictional-co:aaaa-1111"]
    assert j.title == "Senior Data Engineer" and j.company_name == "Fictional Co"
    assert j.location_raw == "Berlin" and j.country == "DE" and j.workplace_raw == "hybrid"
    assert iso_utc(j.posted_at) == "2026-10-23T15:00:40Z"
    assert (
        j.apply_url.endswith("/aaaa-1111/apply")
        and j.source_url == "https://jobs.lever.co/fictional/aaaa-1111"
    )
    assert (j.salary_min, j.salary_max, j.salary_currency, j.salary_period) == (
        70000.0,
        90000.0,
        "EUR",
        "year",
    )
    assert "Build pipelines" in j.description_html and "Benefits" in j.description_html
    assert (
        j.employment_type_raw == "Full-time"
        and j.company_ats == "lever"
        and j.company_ats_slug == "fictional-co"
    )
    other = by_id(res.jobs)["fictional-co:bbbb-2222"]
    assert other.workplace_raw is None and other.salary_min is None


def test_lever_eu_fallback_and_404():
    seen = []
    client = client_for({("api.eu.lever.co", "/v0/postings/eufict"): LEVER[:1]}, seen)
    res = get_connector("lever").fetch(client, "eufict")
    assert res.complete and [j.external_id for j in res.jobs] == ["eufict:aaaa-1111"]
    assert [r.url.host for r in seen] == ["api.lever.co", "api.eu.lever.co"]
    missing = get_connector("lever").fetch(client_for({}), "nope")
    assert missing.jobs == [] and missing.complete is False and missing.error == "board not found (404)"


# --- Ashby ---------------------------------------------------------------------------------------------------

ASHBY = {
    "apiVersion": "1",
    "jobs": [
        {
            "id": "11111111-aaaa",
            "title": "Staff Product Engineer",
            "department": "Product",
            "team": "Engineering",
            "employmentType": "FullTime",
            "location": "New York, NY",
            "secondaryLocations": [{"location": "Remote (US)"}],
            "publishedAt": "2026-10-01T12:00:00.000+00:00",
            "isListed": True,
            "isRemote": True,
            "workplaceType": "Hybrid",
            "address": {
                "postalAddress": {
                    "addressLocality": "New York",
                    "addressRegion": "NY",
                    "addressCountry": "USA",
                }
            },
            "jobUrl": "https://jobs.ashbyhq.com/fictional/11111111-aaaa",
            "applyUrl": "https://jobs.ashbyhq.com/fictional/11111111-aaaa/application",
            "descriptionHtml": "<p>Fictional.</p>",
            "compensation": {
                "compensationTierSummary": "$200K – $250K • Offers Equity",
                "summaryComponents": [
                    {
                        "compensationType": "EquityPercentage",
                        "interval": "NONE",
                        "minValue": None,
                        "maxValue": None,
                    },
                    {
                        "compensationType": "Salary",
                        "interval": "1 YEAR",
                        "currencyCode": "USD",
                        "minValue": 200000,
                        "maxValue": 250000,
                    },
                ],
            },
        },
        {
            "id": "22222222-bbbb",
            "title": "Contract Designer",
            "employmentType": "Contract",
            "location": "Europe",
            "publishedAt": "2026-10-02T00:00:00.000+00:00",
            "isListed": True,
            "isRemote": True,
            "workplaceType": None,
            "jobUrl": "https://jobs.ashbyhq.com/fictional/22222222-bbbb",
            "compensation": {"compensationTierSummary": "€50 – €70 per hour", "summaryComponents": []},
        },
        {"id": "33333333-cccc", "title": "Hidden", "isListed": False},
    ],
}


def test_ashby_mapping():
    seen = []
    client = client_for({("api.ashbyhq.com", "/posting-api/job-board/fictional"): ASHBY}, seen)
    res = get_connector("ashby").fetch(client, "fictional")
    assert "includeCompensation=true" in str(seen[0].url)
    assert res.complete and len(res.jobs) == 2  # unlisted skipped
    j = by_id(res.jobs)["fictional:11111111-aaaa"]
    assert j.title == "Staff Product Engineer" and j.company_name == "Fictional"
    assert (j.location_raw, j.city, j.region, j.country) == ("New York, NY", "New York", "NY", "USA")
    assert j.workplace_raw == "Hybrid" and j.employment_type_raw == "FullTime"
    assert iso_utc(j.posted_at) == "2026-10-01T12:00:00Z"
    assert j.apply_url.endswith("/application") and j.source_url.endswith("/11111111-aaaa")
    assert (j.salary_min, j.salary_max, j.salary_currency, j.salary_period) == (
        200000.0,
        250000.0,
        "USD",
        "year",
    )
    assert j.extra["secondary_locations"] == ["Remote (US)"]
    k = by_id(res.jobs)["fictional:22222222-bbbb"]
    assert k.workplace_raw == "remote" and k.salary_min is None and k.salary_raw == "€50 – €70 per hour"
    assert k.apply_url == k.source_url


def test_ashby_404():
    res = get_connector("ashby").fetch(client_for({}), "nope")
    assert res.jobs == [] and res.complete is False and res.error == "board not found (404)"


# --- Workable ------------------------------------------------------------------------------------------------

WORKABLE = {
    "name": "Fictional Robotics",
    "description": "A fictional company.",
    "jobs": [
        {
            "title": "Machine Learning Engineer - EMEA Remote",
            "shortcode": "ABC123DEF0",
            "employment_type": "Full-time",
            "telecommuting": True,
            "department": "Research",
            "url": "https://apply.workable.com/j/ABC123DEF0",
            "shortlink": "https://apply.workable.com/j/ABC123DEF0",
            "application_url": "https://apply.workable.com/j/ABC123DEF0/apply",
            "published_on": "2026-10-15",
            "created_at": "2026-10-14",
            "country": "France",
            "city": "Paris",
            "state": "Île-de-France",
            "experience": "Entry level",
            "locations": [
                {"country": "France", "countryCode": "FR", "city": "Paris", "region": "Île-de-France"}
            ],
            "description": "<p>Fictional.</p>",
        }
    ],
}


def test_workable_mapping_and_empty_board():
    seen = []
    client = client_for(
        {
            ("apply.workable.com", "/api/v1/widget/accounts/fictional"): WORKABLE,
            ("apply.workable.com", "/api/v1/widget/accounts/empty"): {"name": "Empty Co", "jobs": []},
        },
        seen,
    )
    res = get_connector("workable").fetch(client, "fictional")
    assert "details=true" in str(seen[0].url)
    (j,) = res.jobs
    assert res.complete and j.external_id == "fictional:ABC123DEF0"
    assert j.company_name == "Fictional Robotics" and j.title.startswith("Machine Learning")
    assert j.location_raw == "Paris, Île-de-France, France" and j.country == "FR" and j.city == "Paris"
    assert j.workplace_raw == "remote" and j.seniority_raw == "entry level"
    assert iso_utc(j.posted_at) == "2026-10-15T00:00:00Z"
    assert j.apply_url.endswith("/apply") and j.source_url == "https://apply.workable.com/j/ABC123DEF0"
    empty = get_connector("workable").fetch(client, "empty")
    assert empty.jobs == [] and empty.complete is True and empty.error is None
    missing = get_connector("workable").fetch(client, "nope")
    assert missing.complete is False and missing.error == "board not found (404)"


def test_workable_spacing_is_polite():
    assert get_connector("workable").client_options["min_interval"] >= 1.5


# --- Recruitee -----------------------------------------------------------------------------------------------

RECRUITEE = {
    "offers": [
        {
            "id": 900001,
            "title": "Backend Developer",
            "company_name": "Fictional BV",
            "status": "published",
            "location": "Amsterdam, Noord-Holland, Netherlands",
            "city": "Amsterdam",
            "state_name": "Noord-Holland",
            "country": "Netherlands",
            "country_code": "NL",
            "remote": False,
            "hybrid": True,
            "on_site": False,
            "employment_type_code": "fulltime_permanent",
            "experience_code": "entry_level",
            "department": "Tech",
            "published_at": "2026-10-28 13:21:58 UTC",
            "created_at": "2026-10-28 12:08:13 UTC",
            "careers_url": "https://fictional.recruitee.com/o/backend-developer",
            "careers_apply_url": "https://fictional.recruitee.com/o/backend-developer/c/new",
            "description": "<p>Fictional.</p>",
            "requirements": "<ul><li>Elixir</li></ul>",
            "salary": {"min": "4000", "max": "5700", "period": "month", "currency": "EUR"},
        },
        {
            "id": 900002,
            "title": "Office Manager",
            "company_name": "Fictional BV",
            "status": "published",
            "city": "Utrecht",
            "country": "Netherlands",
            "country_code": "NL",
            "remote": False,
            "hybrid": False,
            "on_site": True,
            "published_at": "2026-10-20 08:00:00 UTC",
            "careers_url": "https://fictional.recruitee.com/o/office-manager",
            "salary": {"min": None, "max": None, "period": None, "currency": None},
        },
    ]
}


def test_recruitee_mapping_and_404():
    client = client_for({("fictional.recruitee.com", "/api/offers/"): RECRUITEE})
    res = get_connector("recruitee").fetch(client, "fictional")
    assert res.complete and len(res.jobs) == 2
    j = by_id(res.jobs)["fictional:900001"]
    assert j.company_name == "Fictional BV" and j.title == "Backend Developer"
    assert (
        j.location_raw == "Amsterdam, Noord-Holland, Netherlands"
        and j.country == "NL"
        and j.city == "Amsterdam"
    )
    assert j.workplace_raw == "hybrid" and j.employment_type_raw == "fulltime_permanent"
    assert iso_utc(j.posted_at) == "2026-10-28T13:21:58Z"
    assert (
        j.apply_url.endswith("/c/new")
        and j.source_url == "https://fictional.recruitee.com/o/backend-developer"
    )
    assert (j.salary_min, j.salary_max, j.salary_currency, j.salary_period) == (
        4000.0,
        5700.0,
        "EUR",
        "month",
    )
    assert "Elixir" in j.description_html
    k = by_id(res.jobs)["fictional:900002"]
    assert k.location_raw == "Utrecht, Netherlands" and k.workplace_raw == "on-site"
    assert k.salary_min is None and k.salary_currency is None and k.apply_url == k.source_url
    missing = get_connector("recruitee").fetch(client, "nope")
    assert missing.complete is False and missing.error == "board not found (404)"


# --- SmartRecruiters -----------------------------------------------------------------------------------------


def sr_posting(i: int) -> dict:
    return {
        "id": str(744000000000000 + i),
        "name": f"Fictional Engineer {i}",
        "company": {"identifier": "FictionalGroup", "name": "Fictional Group"},
        "releasedDate": "2026-10-29T17:40:53.379Z",
        "location": {
            "city": "bengaluru",
            "region": "Karnataka",
            "country": "in",
            "remote": i % 2 == 0,
            "hybrid": False,
            "fullLocation": "bengaluru, Karnataka, India",
        },
        "typeOfEmployment": {"id": "permanent", "label": "Full-time"},
        "experienceLevel": {"id": "associate", "label": "Associate"},
        "function": {"id": "engineering", "label": "Engineering"},
        "department": {},
    }


def sr_pages(total: int):
    def handler(request: httpx.Request):
        off, lim = int(request.url.params["offset"]), int(request.url.params["limit"])
        return {
            "offset": off,
            "limit": lim,
            "totalFound": total,
            "content": [sr_posting(i) for i in range(off, min(off + lim, total))],
        }

    return handler


def test_smartrecruiters_pages_and_mapping():
    seen = []
    client = client_for(
        {("api.smartrecruiters.com", "/v1/companies/FictionalGroup/postings"): sr_pages(250)}, seen
    )
    res = get_connector("smartrecruiters").fetch(client, "FictionalGroup")
    assert len(seen) == 3 and res.complete is True and len(res.jobs) == 250
    j = by_id(res.jobs)["FictionalGroup:744000000000000"]
    assert j.title == "Fictional Engineer 0" and j.company_name == "Fictional Group"
    assert j.location_raw == "Bengaluru, Karnataka, India" and j.city == "Bengaluru" and j.country == "IN"
    assert (
        j.workplace_raw == "remote" and j.employment_type_raw == "Full-time" and j.seniority_raw == "junior"
    )
    assert iso_utc(j.posted_at) == "2026-10-29T17:40:53Z"
    assert j.source_url == j.apply_url == "https://jobs.smartrecruiters.com/FictionalGroup/744000000000000"
    assert j.description_html is None and j.department == "Engineering"


def test_smartrecruiters_cap_is_incomplete_and_empty_board():
    seen = []
    client = client_for({("api.smartrecruiters.com", "/v1/companies/Huge/postings"): sr_pages(5039)}, seen)
    res = get_connector("smartrecruiters").fetch(client, "Huge")
    assert len(seen) == 20 and len(res.jobs) == 2000 and res.complete is False
    empty = client_for(
        {("api.smartrecruiters.com", "/v1/companies/Nobody/postings"): sr_pages(0)}
    )  # unknown companies answer 200 with zero postings
    res2 = get_connector("smartrecruiters").fetch(empty, "Nobody")
    assert res2.jobs == [] and res2.complete is True
    missing = get_connector("smartrecruiters").fetch(client_for({}), "Gone")
    assert missing.complete is False and missing.error == "board not found (404)"
