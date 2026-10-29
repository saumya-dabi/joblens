"""Recruitee public careers API (no auth): <slug>.recruitee.com/api/offers/.

Each board is its own host, but Recruitee rate-limits the whole recruitee.com domain (429 at ~5.6 req/s spread over
subdomains, 2026-10-29), so every board shares one 1 req/s schedule (http.DOMAIN_RULES). A 429 pauses the domain
with back-off; after 4 in a row the domain is skipped for the rest of the run and the source pauses 6 h.
"""

from __future__ import annotations

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.seeds import company_name, load_seeds

# experience_code -> hints the seniority classifier understands ("experienced"/"manager" are left to the title).
_EXPERIENCE = {
    "student_college": "intern",
    "student_high_school": "intern",
    "entry_level": "entry level",
    "executive": "vp",
}
_PERIODS = {"year": "year", "annual": "year", "month": "month", "week": "week", "day": "day", "hour": "hour"}


def _iso(value: str | None) -> str | None:
    """Recruitee timestamps look like '2026-10-28 13:21:58 UTC'."""
    if not value:
        return None
    s = str(value).strip()
    if s.endswith(" UTC"):
        s = s[:-4].replace(" ", "T") + "Z"
    return s


def _num(v) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _workplace(o: dict) -> str | None:
    if o.get("remote"):
        return "remote"
    if o.get("hybrid"):
        return "hybrid"
    if o.get("on_site"):
        return "on-site"
    return None


@register
class Recruitee:
    source_id = "recruitee"
    kind = "ats"
    per_host_block = True
    rate_limit_per_min = 60.0
    daily_cap = None
    client_options = {"min_interval": 1.0, "retry_429": 4}  # + the shared recruitee.com schedule (1 req/s)
    max_workers = 4  # 1 req/s for the whole recruitee.com domain

    def targets(self):
        return load_seeds("recruitee")

    def target_host(self, target: str) -> str:
        return f"{target}.recruitee.com"

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        r = client.get(f"https://{target}.recruitee.com/api/offers/")
        if r.status_code == 404:
            return FetchResult(jobs=[], complete=False, error="board not found (404)")
        r.raise_for_status()
        data = r.json()
        del r  # the body (40+ MB on big boards) is not needed once parsed
        jobs = []
        for o in data.get("offers") or []:
            if o.get("status") not in (None, "published"):
                continue
            sal = o.get("salary") or {}
            smin, smax = _num(sal.get("min")), _num(sal.get("max"))
            period = str(sal.get("period") or "").lower()
            desc = "\n".join(x for x in (o.get("description"), o.get("requirements")) if x) or None
            loc_raw = (
                o.get("location") or ", ".join(x for x in (o.get("city"), o.get("country")) if x) or None
            )
            jobs.append(
                RawJob(
                    source_id=self.source_id,
                    external_id=f"{target}:{o['id']}",
                    title=o.get("title") or "",
                    company_name=o.get("company_name") or company_name("recruitee", target),
                    location_raw=loc_raw,
                    description_html=desc,
                    apply_url=o.get("careers_apply_url") or o.get("careers_url"),
                    source_url=o.get("careers_url"),
                    posted_at=_iso(o.get("published_at") or o.get("created_at")),
                    employment_type_raw=o.get("employment_type_code"),
                    workplace_raw=_workplace(o),
                    city=o.get("city") or None,
                    region=o.get("state_name") or None,
                    country=o.get("country_code") or o.get("country") or None,
                    salary_min=smin,
                    salary_max=smax,
                    salary_currency=(sal.get("currency") or None) if (smin or smax) else None,
                    salary_period=next((v for k, v in _PERIODS.items() if k in period), None)
                    if (smin or smax)
                    else None,
                    seniority_raw=_EXPERIENCE.get(o.get("experience_code") or ""),
                    department=o.get("department") or None,
                    company_ats="recruitee",
                    company_ats_slug=target,
                )
            )
        return FetchResult(jobs=jobs, complete=True)
