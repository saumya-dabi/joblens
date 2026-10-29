"""Jooble partner REST API (free key: JOOBLE_API_KEY; ~500 requests per key by default; link to Jooble URLs).

Inert without the key. POST https://jooble.org/api/<key> {"keywords": "", "location": "<country>", "page": N}.
Target = country name; each run reads PAGES_PER_TARGET pages, so it is never `complete`. The key is part of the
URL, so HTTP errors are re-raised without it.
"""

from __future__ import annotations

import httpx

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient, SourceBlocked
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.sources._keys import feed_max_pages, get_key

API = "https://jooble.org/api/"
RESULTS_PER_PAGE = 50
PAGES_PER_TARGET = 2
COUNTRIES = [
    "India", "United States", "United Kingdom", "Germany", "Canada", "Australia", "France", "Netherlands",
    "Singapore", "Spain", "Poland", "Brazil", "United Arab Emirates", "Ireland",
]  # fmt: skip


def to_raw(j: dict, target: str, source_id: str = "jooble") -> RawJob | None:
    if not j.get("id") or not j.get("title"):
        return None
    updated = j.get("updated")
    if isinstance(updated, str) and "." in updated:  # '2026-10-28T00:00:00.0000000'
        updated = updated.split(".", 1)[0]
    return RawJob(
        source_id=source_id,
        external_id=f"{target}:{j['id']}",
        title=j["title"],
        company_name=j.get("company") or "",
        location_raw=j.get("location") or None,
        description_html=j.get("snippet"),
        apply_url=j.get("link"),
        source_url=j.get("link"),
        posted_at=updated,
        employment_type_raw=j.get("type") or None,
        country=target or None,
        salary_raw=j.get("salary") or None,
        extra={"via": j.get("source"), "attribution": "Jooble"},
    )


@register
class Jooble:
    source_id = "jooble"
    kind = "aggregator"
    rate_limit_per_min = 30.0
    daily_cap = 100
    client_options = {"min_interval": 2.0, "host_caps": {"jooble.org": 100}}

    def targets(self):
        return list(COUNTRIES) if get_key("JOOBLE_API_KEY") else []

    def _post(self, client: PoliteClient, key: str, body: dict) -> dict:
        try:
            r = client.post(API + key, json=body, headers={"Accept": "application/json"})
        except httpx.HTTPError as exc:
            raise RuntimeError(f"jooble: {type(exc).__name__}") from None
        if r.status_code >= 400:
            raise RuntimeError(f"jooble: HTTP {r.status_code}")
        return r.json()

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        key = get_key("JOOBLE_API_KEY")
        if not key:
            return FetchResult(jobs=[], complete=False, error="jooble key missing")
        jobs: list[RawJob] = []
        error = None
        for page in range(1, feed_max_pages(PAGES_PER_TARGET) + 1):
            body = {
                "keywords": "",
                "location": target,
                "page": str(page),
                "ResultOnPage": str(RESULTS_PER_PAGE),
            }
            try:
                data = self._post(client, key, body)
            except (SourceBlocked, RuntimeError) as exc:
                if not jobs:
                    raise
                error = str(exc)
                break
            batch = data.get("jobs") or []
            jobs += [r for r in (to_raw(j, target, self.source_id) for j in batch) if r]
            if len(batch) < RESULTS_PER_PAGE:
                break
        return FetchResult(jobs=jobs, complete=False, error=error)

    def search(self, client: PoliteClient, query: str, location: str | None = None) -> list[RawJob]:
        key = get_key("JOOBLE_API_KEY")
        if not key:
            return []
        data = self._post(client, key, {"keywords": query, "location": location or "", "page": "1"})
        return [r for r in (to_raw(j, location or "", self.source_id) for j in data.get("jobs") or []) if r]
