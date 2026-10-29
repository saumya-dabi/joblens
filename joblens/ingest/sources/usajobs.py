"""USAJobs search API (free key: USAJOBS_API_KEY + USAJOBS_EMAIL; US federal jobs only; open data).

Inert without both. GET https://data.usajobs.gov/api/search?ResultsPerPage=500&Page=N with the documented headers
Host, User-Agent=<registered email>, Authorization-Key=<key>. One feed target (''); `complete` only when every page
up to SearchResultCountAll was read.
"""

from __future__ import annotations

import math

import httpx

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient, SourceBlocked
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.sources._keys import feed_max_pages, get_keys

API = "https://data.usajobs.gov/api/search"
KEYS = ("USAJOBS_API_KEY", "USAJOBS_EMAIL")
RESULTS_PER_PAGE = 500
MAX_PAGES = 40  # 20k jobs; the whole federal listing is usually below this
_PERIOD = {"PA": "year", "PH": "hour", "PD": "day", "PW": "week", "BW": "week", "PM": "month"}


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def to_raw(item: dict, source_id: str = "usajobs") -> RawJob | None:
    d = item.get("MatchedObjectDescriptor") or {}
    pid = item.get("MatchedObjectId") or d.get("PositionID")
    if not pid or not d.get("PositionTitle"):
        return None
    locs = d.get("PositionLocation") or []
    first = locs[0] if locs else {}
    pay = (d.get("PositionRemuneration") or [{}])[0] or {}
    smin, smax = _num(pay.get("MinimumRange")), _num(pay.get("MaximumRange"))
    details = (d.get("UserArea") or {}).get("Details") or {}
    desc = details.get("JobSummary") or d.get("QualificationSummary")
    schedule = ", ".join(s.get("Name", "") for s in d.get("PositionSchedule") or [] if s)
    offering = ", ".join(s.get("Name", "") for s in d.get("PositionOfferingType") or [] if s)
    remote = str(details.get("RemoteIndicator", "")).lower() == "true"
    telework = str(details.get("TeleworkEligible", "")).lower() == "true"
    apply = (d.get("ApplyURI") or [None])[0]
    grades = (details.get("LowGrade"), details.get("HighGrade"))
    return RawJob(
        source_id=source_id,
        external_id=str(pid),
        title=d["PositionTitle"],
        company_name=d.get("OrganizationName") or d.get("DepartmentName") or "US Federal Government",
        location_raw=d.get("PositionLocationDisplay") or first.get("LocationName"),
        description_html=desc,
        apply_url=apply or d.get("PositionURI"),
        source_url=d.get("PositionURI"),
        posted_at=d.get("PublicationStartDate"),
        employment_type_raw=", ".join(x for x in (schedule, offering) if x) or None,
        workplace_raw="remote" if remote else ("hybrid" if telework else None),
        city=first.get("CityName") if len(locs) == 1 else None,
        country="US" if len(locs) <= 1 else None,
        salary_min=smin,
        salary_max=smax,
        salary_currency="USD" if (smin or smax) else None,
        salary_period=_PERIOD.get(str(pay.get("RateIntervalCode") or "").upper()) if (smin or smax) else None,
        department=d.get("DepartmentName"),
        extra={
            "closes_at": d.get("ApplicationCloseDate"),
            "grades": grades if any(grades) else None,
            "locations": [x.get("LocationName") for x in locs],
            "attribution": "USAJOBS",
        },
    )


@register
class USAJobs:
    source_id = "usajobs"
    kind = "aggregator"
    rate_limit_per_min = 30.0
    daily_cap = 200
    client_options = {"min_interval": 2.0}

    def _keys(self):
        return get_keys(*KEYS)

    def targets(self):
        return [""] if self._keys() else []

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        keys = self._keys()
        if not keys:
            return FetchResult(jobs=[], complete=False, error="usajobs keys missing")
        headers = {
            "Host": "data.usajobs.gov",
            "User-Agent": keys["USAJOBS_EMAIL"],
            "Authorization-Key": keys["USAJOBS_API_KEY"],
            "Accept": "application/json",
        }
        jobs: list[RawJob] = []
        seen: set[str] = set()
        error = None
        complete = False
        pages_needed = None
        for page in range(1, feed_max_pages(MAX_PAGES) + 1):
            try:
                r = client.get(
                    API, params={"ResultsPerPage": RESULTS_PER_PAGE, "Page": page}, headers=headers
                )
            except SourceBlocked:
                if not jobs:
                    raise
                error = f"blocked after {page - 1} pages"
                break
            except httpx.HTTPError as exc:
                if not jobs:
                    raise
                error = f"{type(exc).__name__} on page {page}"
                break
            if r.status_code >= 400:
                if not jobs:
                    return FetchResult(jobs=[], complete=False, error=f"HTTP {r.status_code}")
                error = f"HTTP {r.status_code} on page {page}"
                break
            sr = (r.json() or {}).get("SearchResult") or {}
            items = sr.get("SearchResultItems") or []
            for it in items:
                raw = to_raw(it, self.source_id)
                if raw and raw.external_id not in seen:
                    seen.add(raw.external_id)
                    jobs.append(raw)
            if pages_needed is None:
                total = int(sr.get("SearchResultCountAll") or 0)
                pages_needed = max(1, math.ceil(total / RESULTS_PER_PAGE))
            if page >= pages_needed or not items:
                complete = page >= pages_needed and bool(jobs)
                break
        return FetchResult(jobs=jobs, complete=complete and error is None, error=error)
