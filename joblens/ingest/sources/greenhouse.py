"""Greenhouse public Job Board API (no auth): boards-api.greenhouse.io/v1/boards/<slug>/jobs?content=true."""

from __future__ import annotations

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.seeds import company_name, load_seeds


@register
class Greenhouse:
    source_id = "greenhouse"
    kind = "ats"
    rate_limit_per_min = 120.0
    daily_cap = None
    # retry_429: a 429 pauses the host with back-off before the source is paused.
    client_options = {"min_interval": 0.5, "retry_429": 3}
    max_workers = 2  # one host: more workers would only hold fetched boards in memory

    def targets(self):
        return load_seeds("greenhouse")

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        url = f"https://boards-api.greenhouse.io/v1/boards/{target}/jobs?content=true"
        r = client.get(url)
        if r.status_code == 404:
            return FetchResult(jobs=[], complete=False, error="board not found (404)")
        r.raise_for_status()
        data = r.json()
        del r  # the body (40+ MB on big boards) is not needed once parsed
        company = None
        jobs = []
        for j in data.get("jobs", []):
            company = company or j.get("company_name") or company_name("greenhouse", target)
            loc = (j.get("location") or {}).get("name")
            offices = j.get("offices") or []
            office_loc = offices[0].get("location") if offices else None
            meta = {m.get("name", "").lower(): m.get("value") for m in j.get("metadata") or [] if m}
            emp = next((str(v) for k, v in meta.items() if "employment" in k or "job type" in k), None)
            jobs.append(
                RawJob(
                    source_id=self.source_id,
                    external_id=f"{target}:{j['id']}",
                    title=j.get("title") or "",
                    company_name=j.get("company_name") or company,
                    location_raw=loc or office_loc,
                    description_html=j.get("content"),
                    apply_url=j.get("absolute_url"),
                    source_url=j.get("absolute_url"),
                    # updated_at changes on any edit, so it is not a posting date (docs/sources.md).
                    posted_at=j.get("first_published"),
                    employment_type_raw=emp,
                    department=((j.get("departments") or [{}])[0] or {}).get("name"),
                    company_ats="greenhouse",
                    company_ats_slug=target,
                    extra={"requisition_id": str(j["requisition_id"])} if j.get("requisition_id") else {},
                )
            )
        return FetchResult(jobs=jobs, complete=True)
