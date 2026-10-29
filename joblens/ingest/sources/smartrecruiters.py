"""SmartRecruiters public Posting API (no auth): api.smartrecruiters.com/v1/companies/<company>/postings.

The list endpoint pages 100 at a time and has no descriptions; descriptions need one detail call per posting, which
is too many calls for whole boards, so only list fields are stored. An unknown company answers 200 with zero
postings rather than 404. Boards are capped at MAX_POSTINGS; a capped board is reported incomplete so nothing is
closed on a partial read.
"""

from __future__ import annotations

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.seeds import company_name, load_seeds

PAGE = 100
MAX_POSTINGS = 2000

# experienceLevel.id -> hints the seniority classifier understands ("mid_senior_level" is left to the title).
_EXPERIENCE = {
    "internship": "intern",
    "entry_level": "entry level",
    "associate": "junior",
    "director": "director",
    "executive": "vp",
}


def _label(v) -> str | None:
    return (v or {}).get("label") if isinstance(v, dict) else None


def _city(c: str | None) -> str | None:
    return c.title() if c and c.islower() else c


@register
class SmartRecruiters:
    source_id = "smartrecruiters"
    kind = "ats"
    rate_limit_per_min = 120.0
    daily_cap = None
    # retry_429: a 429 pauses the host with back-off before the source is paused.
    client_options = {"min_interval": 0.5, "retry_429": 3}
    max_workers = 2  # one host: more workers would only hold fetched boards in memory

    def targets(self):
        return load_seeds("smartrecruiters")

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        base = f"https://api.smartrecruiters.com/v1/companies/{target}/postings"
        rows: list[dict] = []
        total = None
        offset = 0
        while offset < MAX_POSTINGS:
            r = client.get(base, params={"limit": PAGE, "offset": offset})
            if r.status_code == 404:
                return FetchResult(jobs=[], complete=False, error="board not found (404)")
            r.raise_for_status()
            data = r.json()
            total = data.get("totalFound") if total is None else total
            page = data.get("content") or []
            rows.extend(page)
            offset += PAGE
            if len(page) < PAGE or (total is not None and offset >= total):
                break
        complete = total is not None and len(rows) >= total
        jobs = []
        seen = set()
        for p in rows[:MAX_POSTINGS]:
            pid = str(p.get("id") or "")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            loc = p.get("location") or {}
            url = f"https://jobs.smartrecruiters.com/{target}/{pid}"
            city, region, country = _city(loc.get("city")), loc.get("region"), loc.get("country")
            loc_raw = loc.get("fullLocation") or ", ".join(x for x in (city, region, country) if x) or None
            raw_city = loc.get("city")
            if loc_raw and city and raw_city and loc_raw.startswith(raw_city):
                loc_raw = city + loc_raw[len(raw_city) :]
            if loc.get("remote"):
                wp = "remote"
            elif loc.get("hybrid"):
                wp = "hybrid"
            else:
                wp = None
            exp = (p.get("experienceLevel") or {}).get("id")
            jobs.append(
                RawJob(
                    source_id=self.source_id,
                    external_id=f"{target}:{pid}",
                    title=p.get("name") or "",
                    company_name=(p.get("company") or {}).get("name")
                    or company_name("smartrecruiters", target),
                    location_raw=loc_raw,
                    description_html=None,
                    apply_url=url,
                    source_url=url,
                    posted_at=p.get("releasedDate"),
                    employment_type_raw=_label(p.get("typeOfEmployment")),
                    workplace_raw=wp,
                    city=city or None,
                    region=region or None,
                    country=country.upper() if country else None,
                    seniority_raw=_EXPERIENCE.get(exp or ""),
                    department=_label(p.get("department")) or _label(p.get("function")),
                    company_ats="smartrecruiters",
                    company_ats_slug=target,
                    extra={"ref_number": p["refNumber"]} if p.get("refNumber") else {},
                )
            )
        return FetchResult(jobs=jobs, complete=complete)
