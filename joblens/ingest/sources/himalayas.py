"""Himalayas public jobs API (remote-only, ~127k jobs; attribution + link back to the posting page).

Browse feed: https://himalayas.app/jobs/api?limit=20[&cursor=...] newest first, 20 per request, cursor paging
(offset is deprecated). We ingest a bounded window of the newest MAX_JOBS per run, so the result is never
`complete` (older postings must not be closed because we did not page to them).
Search (on-demand fan-out): https://himalayas.app/jobs/api/search?q=...&country=...&page=N.
"""

from __future__ import annotations

from urllib.parse import urlparse

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient, SourceBlocked
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.sources._keys import feed_max_pages

API = "https://himalayas.app/jobs/api"
PAGE_SIZE = 20
MAX_JOBS = 5000
_PERIOD = {"annual": "year", "yearly": "year", "year": "year", "monthly": "month", "month": "month",
           "weekly": "week", "daily": "day", "hourly": "hour", "hour": "hour"}  # fmt: skip


def _num(v) -> float | None:
    try:
        return float(v) if v not in (None, "", 0) else None
    except (TypeError, ValueError):
        return None


def to_raw(j: dict, source_id: str = "himalayas") -> RawJob | None:
    guid = j.get("guid") or j.get("applicationLink")
    if not guid or not j.get("title"):
        return None
    countries = [c for c in (j.get("locationRestrictions") or []) if c]
    seniority = j.get("seniority") or []
    cats = j.get("parentCategories") or j.get("categories") or []
    path = urlparse(guid).path.strip("/") or guid
    return RawJob(
        source_id=source_id,
        external_id=path,
        title=j["title"],
        company_name=j.get("companyName") or j.get("companySlug") or "",
        location_raw=", ".join(countries) if countries else "Remote",
        description_html=j.get("description") or j.get("excerpt"),
        apply_url=j.get("applicationLink") or guid,
        source_url=guid,
        posted_at=j.get("pubDate"),
        employment_type_raw=j.get("employmentType"),
        workplace_raw="remote",
        country=countries[0] if len(countries) == 1 else None,
        salary_min=_num(j.get("minSalary")),
        salary_max=_num(j.get("maxSalary")),
        salary_currency=j.get("currency") if (j.get("minSalary") or j.get("maxSalary")) else None,
        salary_period=_PERIOD.get(str(j.get("salaryPeriod") or "").lower())
        if (j.get("minSalary") or j.get("maxSalary"))
        else None,
        seniority_raw=", ".join(seniority) if isinstance(seniority, list) else str(seniority),
        department=cats[0] if cats else None,
        extra={
            "countries": countries,
            "categories": j.get("categories") or [],
            "timezones": j.get("timezoneRestrictions") or [],
            "expires_at": j.get("expiryDate"),
            "company_slug": j.get("companySlug"),
            "attribution": "Himalayas",
        },
    )


@register
class Himalayas:
    source_id = "himalayas"
    kind = "aggregator"
    rate_limit_per_min = 60.0
    daily_cap = None
    client_options = {"min_interval": 1.0}

    def targets(self):
        return [""]

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        jobs: list[RawJob] = []
        seen: set[str] = set()
        cursor = None
        error = None
        for page in range(feed_max_pages(MAX_JOBS // PAGE_SIZE)):
            params = {"limit": PAGE_SIZE}
            if cursor:
                params["cursor"] = cursor
            elif page:
                params["offset"] = page * PAGE_SIZE  # fallback if the API ever stops returning a cursor
            try:
                data = client.get_json(API, params=params)
            except SourceBlocked as exc:
                if not jobs:
                    raise
                error = f"blocked after {page} pages: {exc}"
                break
            batch = data.get("jobs") or []
            for j in batch:
                raw = to_raw(j, self.source_id)
                if raw and raw.external_id not in seen:
                    seen.add(raw.external_id)
                    jobs.append(raw)
            cursor = data.get("nextCursor")
            if len(batch) < PAGE_SIZE:
                break
        return FetchResult(jobs=jobs, complete=False, error=error)

    def search(
        self, client: PoliteClient, query: str, location: str | None = None, pages: int = 1
    ) -> list[RawJob]:
        out: list[RawJob] = []
        for page in range(1, pages + 1):
            params: dict = {"q": query, "page": page}
            if location:
                params["country"] = location
            data = client.get_json(f"{API}/search", params=params)
            batch = data.get("jobs") or []
            out += [r for r in (to_raw(j, self.source_id) for j in batch) if r]
            if len(batch) < PAGE_SIZE:
                break
        return out
