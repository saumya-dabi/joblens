"""Ashby public Job Posting API (no auth): api.ashbyhq.com/posting-api/job-board/<slug>?includeCompensation=true.

The response carries no company name, so it comes from data/seeds/company_names.tsv (built from the
hosted board pages by scripts/build_company_names.py), falling back to the prettified slug. Unlisted postings
are skipped.
"""

from __future__ import annotations

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.seeds import company_name, load_seeds

_INTERVALS = {"YEAR": "year", "MONTH": "month", "WEEK": "week", "DAY": "day", "HOUR": "hour"}


def company_from_slug(slug: str) -> str:
    return company_name("ashby", slug)


def _salary(comp: dict) -> tuple[float | None, float | None, str | None, str | None]:
    comps = list(comp.get("summaryComponents") or [])
    for tier in comp.get("compensationTiers") or []:
        comps.extend(tier.get("components") or [])
    for c in comps:
        if (c or {}).get("compensationType") != "Salary":
            continue
        lo, hi = c.get("minValue"), c.get("maxValue")
        if lo is None and hi is None:
            continue
        interval = str(c.get("interval") or "").upper()
        period = next((v for k, v in _INTERVALS.items() if k in interval), None)
        return (
            float(lo) if lo is not None else None,
            float(hi) if hi is not None else None,
            c.get("currencyCode"),
            period,
        )
    return None, None, None, None


@register
class Ashby:
    source_id = "ashby"
    kind = "ats"
    rate_limit_per_min = 120.0
    daily_cap = None
    # retry_429: a 429 pauses the host with back-off before the source is paused.
    client_options = {"min_interval": 0.5, "retry_429": 3}
    max_workers = 2  # one host: more workers would only hold fetched boards in memory

    def targets(self):
        return load_seeds("ashby")

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{target}?includeCompensation=true"
        r = client.get(url)
        if r.status_code == 404:
            return FetchResult(jobs=[], complete=False, error="board not found (404)")
        r.raise_for_status()
        data = r.json()
        del r  # the body (40+ MB on big boards) is not needed once parsed
        company = company_from_slug(target)
        jobs = []
        for j in data.get("jobs") or []:
            if j.get("isListed") is False:
                continue
            addr = (j.get("address") or {}).get("postalAddress") or {}
            comp = j.get("compensation") or {}
            smin, smax, scur, sper = _salary(comp)
            salary_raw = None
            if smin is None and smax is None:
                salary_raw = comp.get("scrapeableCompensationSalarySummary") or comp.get(
                    "compensationTierSummary"
                )
            wp = j.get("workplaceType") or ("remote" if j.get("isRemote") else None)
            secondary = [
                s.get("location") for s in j.get("secondaryLocations") or [] if s and s.get("location")
            ]
            jobs.append(
                RawJob(
                    source_id=self.source_id,
                    external_id=f"{target}:{j['id']}",
                    title=j.get("title") or "",
                    company_name=company,
                    location_raw=j.get("location"),
                    description_html=j.get("descriptionHtml") or j.get("descriptionPlain"),
                    apply_url=j.get("applyUrl") or j.get("jobUrl"),
                    source_url=j.get("jobUrl"),
                    posted_at=j.get("publishedAt"),
                    employment_type_raw=j.get("employmentType"),
                    workplace_raw=wp,
                    city=addr.get("addressLocality"),
                    region=addr.get("addressRegion"),
                    country=addr.get("addressCountry"),
                    salary_min=smin,
                    salary_max=smax,
                    salary_currency=scur,
                    salary_period=sper,
                    salary_raw=salary_raw,
                    department=j.get("department") or j.get("team"),
                    company_ats="ashby",
                    company_ats_slug=target,
                    extra={"secondary_locations": secondary} if secondary else {},
                )
            )
        return FetchResult(jobs=jobs, complete=True)
