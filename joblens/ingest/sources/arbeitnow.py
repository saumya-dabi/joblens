"""Arbeitnow free job board API (EU/Germany-heavy; "please link back"; x-ratelimit-limit 50/min).

https://www.arbeitnow.com/api/job-board-api?page=N, ~300 per page, ordered by created_at (newest first). We page
until an empty page / no `links.next`, or MAX_PAGES. Only a run that reached the end is `complete`.
"""

from __future__ import annotations

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient, SourceBlocked
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.sources._keys import feed_max_pages

API = "https://www.arbeitnow.com/api/job-board-api"
MAX_PAGES = 30
# German job_types -> words normalize() understands.
_EMP = {
    "vollzeit": "full time",
    "teilzeit": "part time",
    "unbefristeter arbeitsvertrag": "permanent",
    "befristeter arbeitsvertrag": "temporary",
    "praktikum": "internship",
    "werkstudent": "internship",
    "ausbildung": "internship",
    "freelance": "contract",
    "freiberuflich": "contract",
    "minijob": "part time",
}
_SEN = {
    "berufseinsteiger": "junior",
    "berufserfahren": "mid",
    "berufserfahrung": "mid",
    "führungskraft": "lead",
    "fuhrungskraft": "lead",
    "senior": "senior",
}


def to_raw(j: dict, source_id: str = "arbeitnow") -> RawJob | None:
    if not j.get("slug") or not j.get("title"):
        return None
    types = [str(t) for t in j.get("job_types") or []]
    emp = [_EMP.get(t.lower(), t) for t in types if t.lower() not in _SEN]
    sen = next((_SEN[t.lower()] for t in types if t.lower() in _SEN), None)
    tags = j.get("tags") or []
    remote = j.get("remote")
    return RawJob(
        source_id=source_id,
        external_id=j["slug"],
        title=j["title"],
        company_name=j.get("company_name") or "",
        location_raw=j.get("location") or None,
        description_html=j.get("description"),
        apply_url=j.get("url"),
        source_url=j.get("url"),
        posted_at=j.get("created_at"),
        employment_type_raw=", ".join(emp) or None,
        workplace_raw="remote" if remote is True else None,
        seniority_raw=sen,
        department=tags[0] if tags else None,
        extra={"tags": tags, "job_types": types, "remote": remote, "attribution": "Arbeitnow"},
    )


@register
class Arbeitnow:
    source_id = "arbeitnow"
    kind = "aggregator"
    rate_limit_per_min = 20.0
    daily_cap = None
    client_options = {"min_interval": 3.0}  # 1.5 s drew a 429 after 18 pages (S1 header: 50/min)

    def targets(self):
        return [""]

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        jobs: list[RawJob] = []
        seen: set[str] = set()
        reached_end = False
        error = None
        for page in range(1, feed_max_pages(MAX_PAGES) + 1):
            try:
                data = client.get_json(API, params={"page": page})
            except SourceBlocked as exc:
                if not jobs:
                    raise
                error = f"blocked after {page - 1} pages: {exc}"
                break
            batch = data.get("data") or []
            for j in batch:
                raw = to_raw(j, self.source_id)
                if raw and raw.external_id not in seen:
                    seen.add(raw.external_id)
                    jobs.append(raw)
            if not batch or not (data.get("links") or {}).get("next"):
                reached_end = True
                break
        # An empty feed is more likely an API hiccup than zero jobs: never close everything on it.
        return FetchResult(jobs=jobs, complete=reached_end and error is None and bool(jobs), error=error)
