"""The Muse public API v2 (no key; 500 requests/hour unauthenticated; attribution + link to The Muse).

https://www.themuse.com/api/public/jobs?page=N&descending=true, 20 per page, ~400k jobs reported. The API has
no date sort (descending=true only reverses its default order), so a run reads a bounded MAX_PAGES window and is
never `complete`. Search uses the API's filters (category, location, level); there is no free-text parameter.
"""

from __future__ import annotations

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient, SourceBlocked
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.sources._keys import feed_max_pages

API = "https://www.themuse.com/api/public/jobs"
MAX_PAGES = 100
# Query words -> The Muse category names (a small map; unmapped queries filter titles client-side).
CATEGORIES = {
    "software": "Software Engineering",
    "engineer": "Software Engineering",
    "developer": "Software Engineering",
    "data": "Data and Analytics",
    "analyst": "Data and Analytics",
    "product": "Product Management",
    "project": "Project Management",
    "design": "Design and UX",
    "ux": "Design and UX",
    "marketing": "Marketing",
    "sales": "Sales",
    "account": "Sales",
    "finance": "Accounting and Finance",
    "accounting": "Accounting and Finance",
    "hr": "Human Resources and Recruitment",
    "recruit": "Human Resources and Recruitment",
    "it": "IT",
    "devops": "Software Engineering",
    "security": "IT",
    "customer": "Customer Service",
    "support": "Customer Service",
    "operations": "Management",
    "legal": "Legal Services",
    "science": "Science and Engineering",
    "nurse": "Healthcare",
    "health": "Healthcare",
    "teacher": "Education",
    "writer": "Writing and Editing",
}


def to_raw(j: dict, source_id: str = "themuse") -> RawJob | None:
    if not j.get("id") or not j.get("name"):
        return None
    locs = [loc.get("name") for loc in j.get("locations") or [] if loc and loc.get("name")]
    levels = [lv.get("name") for lv in j.get("levels") or [] if lv and lv.get("name")]
    cats = [c.get("name") for c in j.get("categories") or [] if c and c.get("name")]
    url = (j.get("refs") or {}).get("landing_page")
    remote = any("remote" in loc.lower() for loc in locs)
    return RawJob(
        source_id=source_id,
        external_id=str(j["id"]),
        title=j["name"],
        company_name=(j.get("company") or {}).get("name") or "",
        location_raw="; ".join(locs) if locs else None,
        description_html=j.get("contents"),
        apply_url=url,
        source_url=url,
        posted_at=j.get("publication_date"),
        workplace_raw="remote" if remote and len(locs) == 1 else None,
        seniority_raw=", ".join(levels) or None,
        department=cats[0] if cats else None,
        extra={"locations": locs, "categories": cats, "levels": levels, "attribution": "The Muse"},
    )


@register
class TheMuse:
    source_id = "themuse"
    kind = "aggregator"
    rate_limit_per_min = 8.0
    daily_cap = None
    client_options = {"min_interval": 7.5}  # 500 requests/hour unauthenticated

    def targets(self):
        return [""]

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        jobs: list[RawJob] = []
        seen: set[str] = set()
        error = None
        page_count = None
        for page in range(feed_max_pages(MAX_PAGES)):
            try:
                data = client.get_json(API, params={"page": page, "descending": "true"})
            except SourceBlocked as exc:
                if not jobs:
                    raise
                error = f"blocked after {page} pages: {exc}"
                break
            page_count = data.get("page_count", page_count)
            batch = data.get("results") or []
            for j in batch:
                raw = to_raw(j, self.source_id)
                if raw and raw.external_id not in seen:
                    seen.add(raw.external_id)
                    jobs.append(raw)
            if not batch or (page_count is not None and page + 1 >= page_count):
                break
        return FetchResult(jobs=jobs, complete=False, error=error)

    def search(self, client: PoliteClient, query: str, location: str | None = None) -> list[RawJob]:
        words = [w for w in query.lower().split() if w]
        category = next((CATEGORIES[w] for w in words if w in CATEGORIES), None)
        params: dict = {"page": 0, "descending": "true"}
        if category:
            params["category"] = category
        if location:
            params["location"] = location
        data = client.get_json(API, params=params)
        out = [r for r in (to_raw(j, self.source_id) for j in data.get("results") or []) if r]
        if not category and words:  # no category filter: keep titles that mention a query word
            out = [r for r in out if any(w in r.title.lower() for w in words)]
        return out
