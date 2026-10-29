"""Jobicy remote jobs API v2 (no key; docs ask to poll about hourly; credit Jobicy and send applies to `url`).

One call: https://jobicy.com/api/v2/remote-jobs?count=100 (the latest 100), so never `complete`.
"""

from __future__ import annotations

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import FetchResult, RawJob

API = "https://jobicy.com/api/v2/remote-jobs"
COUNT = 100
_PERIOD = {"yearly": "year", "annual": "year", "monthly": "month", "weekly": "week", "daily": "day",
           "hourly": "hour"}  # fmt: skip


def _num(v) -> float | None:
    try:
        return float(v) if v not in (None, "", 0) else None
    except (TypeError, ValueError):
        return None


def _as_text(v) -> str | None:
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v if x)
    if v is None:
        return None
    return str(v).strip() or None


def to_raw(j: dict, source_id: str = "jobicy") -> RawJob | None:
    if not j.get("id") or not j.get("jobTitle"):
        return None
    geo = _as_text(j.get("jobGeo"))
    parts = [p.strip() for p in (geo or "").split(",") if p.strip()]
    smin, smax = (
        _num(j.get("salaryMin") or j.get("annualSalaryMin")),
        _num(j.get("salaryMax") or j.get("annualSalaryMax")),
    )
    has_sal = smin is not None or smax is not None
    period = _PERIOD.get(str(j.get("salaryPeriod") or "").lower())
    if has_sal and period is None and (j.get("annualSalaryMin") or j.get("annualSalaryMax")):
        period = "year"
    level = _as_text(j.get("jobLevel"))
    industry = j.get("jobIndustry") or []
    return RawJob(
        source_id=source_id,
        external_id=str(j["id"]),
        title=j["jobTitle"],
        company_name=j.get("companyName") or "",
        location_raw=geo,
        description_html=j.get("jobDescription") or j.get("jobExcerpt"),
        apply_url=j.get("url"),
        source_url=j.get("url"),
        posted_at=j.get("pubDate"),
        employment_type_raw=_as_text(j.get("jobType")),
        workplace_raw="remote",
        country=parts[0] if len(parts) == 1 else None,
        salary_min=smin,
        salary_max=smax,
        salary_currency=j.get("salaryCurrency") if has_sal else None,
        salary_period=period if has_sal else None,
        seniority_raw=None if (level or "").lower() == "any" else level,
        department=(industry[0] if isinstance(industry, list) and industry else _as_text(industry)),
        extra={"job_geo": geo, "industry": industry, "attribution": "Jobicy"},
    )


@register
class Jobicy:
    source_id = "jobicy"
    kind = "aggregator"
    rate_limit_per_min = 1.0
    daily_cap = 48
    client_options = {"min_interval": 2.0}

    def targets(self):
        return [""]

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        data = client.get_json(API, params={"count": COUNT})
        jobs = [r for r in (to_raw(j, self.source_id) for j in data.get("jobs") or []) if r]
        return FetchResult(jobs=jobs, complete=False)
