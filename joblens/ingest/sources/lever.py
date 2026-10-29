"""Lever public Postings API (no auth): api.lever.co/v0/postings/<slug>?mode=json.

EU-hosted boards live on api.eu.lever.co and 404 on the global host, so a 404 retries the EU host once.
The response carries no company name, so it comes from data/seeds/company_names.tsv (built from the
hosted board pages by scripts/build_company_names.py), falling back to the prettified slug.
"""

from __future__ import annotations

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.seeds import company_name, load_seeds

HOSTS = ("https://api.lever.co", "https://api.eu.lever.co")

_INTERVALS = {
    "year": "year",
    "annual": "year",
    "month": "month",
    "week": "week",
    "day": "day",
    "hour": "hour",
}


def company_from_slug(slug: str) -> str:
    return company_name("lever", slug)


def salary_period(interval: str | None) -> str | None:
    s = (interval or "").lower()
    return next((v for k, v in _INTERVALS.items() if k in s), None)


def _description(j: dict) -> str | None:
    parts = [j.get("description") or j.get("descriptionBody") or ""]
    for lst in j.get("lists") or []:
        if not isinstance(lst, dict):
            continue
        parts.append(f"<h3>{lst.get('text') or ''}</h3><ul>{lst.get('content') or ''}</ul>")
    parts.append(j.get("additional") or "")
    html = "\n".join(p for p in parts if p)
    return html or j.get("descriptionPlain")


def _num(v) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


@register
class Lever:
    source_id = "lever"
    kind = "ats"
    rate_limit_per_min = 120.0
    daily_cap = None
    # retry_429: a 429 pauses the host with back-off before the source is paused.
    client_options = {"min_interval": 0.5, "retry_429": 3}
    max_workers = 3  # two hosts (US, EU): more workers would only hold fetched boards in memory

    def targets(self):
        return load_seeds("lever")

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        data = None
        for host in HOSTS:
            r = client.get(f"{host}/v0/postings/{target}?mode=json")
            if r.status_code == 404:
                continue
            r.raise_for_status()
            data = r.json()
            break
        if data is None:
            return FetchResult(jobs=[], complete=False, error="board not found (404)")
        if not isinstance(data, list):
            return FetchResult(jobs=[], complete=False, error="unexpected response shape")
        company = company_from_slug(target)
        jobs = []
        for j in data:
            cats = j.get("categories") or {}
            sr = j.get("salaryRange") or {}
            all_locs = [x for x in cats.get("allLocations") or [] if x]
            wp = j.get("workplaceType")
            jobs.append(
                RawJob(
                    source_id=self.source_id,
                    external_id=f"{target}:{j['id']}",
                    title=j.get("text") or "",
                    company_name=company,
                    location_raw=cats.get("location") or (" / ".join(all_locs) or None),
                    description_html=_description(j),
                    apply_url=j.get("applyUrl") or j.get("hostedUrl"),
                    source_url=j.get("hostedUrl"),
                    posted_at=j.get("createdAt"),
                    employment_type_raw=cats.get("commitment"),
                    workplace_raw=wp if wp and wp != "unspecified" else None,
                    country=j.get("country"),
                    salary_min=_num(sr.get("min")),
                    salary_max=_num(sr.get("max")),
                    salary_currency=sr.get("currency") if sr else None,
                    salary_period=salary_period(sr.get("interval")) if sr else None,
                    salary_raw=j.get("salaryDescriptionPlain"),
                    department=cats.get("department") or cats.get("team"),
                    company_ats="lever",
                    company_ats_slug=target,
                    extra={"all_locations": all_locs} if len(all_locs) > 1 else {},
                )
            )
        return FetchResult(jobs=jobs, complete=True)
