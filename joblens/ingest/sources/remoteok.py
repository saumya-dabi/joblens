"""Remote OK API (no key). Terms: link back (followed link) to the job's Remote OK URL and name "Remote OK" as the
source, else access is suspended; don't use their logo. So source_url is always the Remote OK `url`.

https://remoteok.com/api returns a legal notice as element 0, then the latest ~100 jobs: never `complete`.
"""

from __future__ import annotations

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient
from joblens.ingest.models import FetchResult, RawJob

API = "https://remoteok.com/api"


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def to_raw(j: dict, source_id: str = "remoteok") -> RawJob | None:
    title = (j.get("position") or "").strip()
    # Element 0 is the legal notice; the feed also carries 1-letter placeholder/spam posts ("z").
    if not j.get("id") or len(title) < 2 or not j.get("url"):
        return None
    smin, smax = _num(j.get("salary_min")), _num(j.get("salary_max"))
    url = j["url"]
    return RawJob(
        source_id=source_id,
        external_id=str(j["id"]),
        title=title,
        company_name=(j.get("company") or "").strip(),
        location_raw=(j.get("location") or "").strip() or "Remote",
        description_html=j.get("description"),
        apply_url=j.get("apply_url") or url,
        source_url=url,
        posted_at=j.get("date") or j.get("epoch"),
        workplace_raw="remote",
        salary_min=smin,
        salary_max=smax,
        salary_currency="USD" if (smin or smax) else None,
        salary_period="year" if (smin or smax) else None,
        extra={"tags": j.get("tags") or [], "attribution": "Remote OK", "attribution_url": url},
    )


@register
class RemoteOK:
    source_id = "remoteok"
    kind = "aggregator"
    rate_limit_per_min = 1.0
    daily_cap = 48
    client_options = {"min_interval": 2.0}

    def targets(self):
        return [""]

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        data = client.get_json(API, headers={"Accept": "application/json"})
        items = data if isinstance(data, list) else []
        jobs = [r for r in (to_raw(j, self.source_id) for j in items if isinstance(j, dict)) if r]
        return FetchResult(jobs=jobs, complete=False)
