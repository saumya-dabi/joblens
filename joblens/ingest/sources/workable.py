"""Workable public widget API (no auth): apply.workable.com/api/v1/widget/accounts/<slug>?details=true.

One host for every board and it answers 429 to bursts, so requests are spaced 1.5 s apart. Live-but-empty boards
are common and are a normal, complete result.
"""

from __future__ import annotations

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.seeds import company_name, load_seeds

# Workable experience labels -> hints the seniority classifier understands ("Mid-Senior level" is left to the title).
_EXPERIENCE = {
    "internship": "intern",
    "entry level": "entry level",
    "associate": "junior",
    "director": "director",
    "executive": "vp",
}


@register
class Workable:
    source_id = "workable"
    kind = "ats"
    rate_limit_per_min = 40.0
    daily_cap = None
    # retry_429: a 429 pauses the host with back-off before the source is paused.
    client_options = {"min_interval": 1.5, "retry_429": 3}
    max_workers = 2  # one host: more workers would only hold fetched boards in memory

    def targets(self):
        return load_seeds("workable")

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        url = f"https://apply.workable.com/api/v1/widget/accounts/{target}?details=true"
        r = client.get(url)
        if r.status_code == 404:
            return FetchResult(jobs=[], complete=False, error="board not found (404)")
        r.raise_for_status()
        data = r.json()
        del r  # the body (40+ MB on big boards) is not needed once parsed
        company = data.get("name") or company_name("workable", target)
        jobs = []
        for j in data.get("jobs") or []:
            locs = [x for x in j.get("locations") or [] if x and not x.get("hidden")]
            first = locs[0] if locs else {}
            city = j.get("city") or first.get("city")
            region = j.get("state") or first.get("region")
            country_name = j.get("country") or first.get("country")
            loc_raw = ", ".join(x for x in (city, region, country_name) if x) or None
            exp = (j.get("experience") or "").strip().lower()
            jobs.append(
                RawJob(
                    source_id=self.source_id,
                    external_id=f"{target}:{j['shortcode']}",
                    title=j.get("title") or "",
                    company_name=company,
                    location_raw=loc_raw,
                    description_html=j.get("description"),
                    apply_url=j.get("application_url") or j.get("url"),
                    source_url=j.get("url") or j.get("shortlink"),
                    posted_at=j.get("published_on") or j.get("created_at"),
                    employment_type_raw=j.get("employment_type") or None,
                    workplace_raw="remote" if j.get("telecommuting") else None,
                    city=city or None,
                    region=region or None,
                    country=first.get("countryCode") or country_name or None,
                    seniority_raw=_EXPERIENCE.get(exp),
                    department=j.get("department") or None,
                    company_ats="workable",
                    company_ats_slug=target,
                    extra={"locations": len(locs)} if len(locs) > 1 else {},
                )
            )
        return FetchResult(jobs=jobs, complete=True)
