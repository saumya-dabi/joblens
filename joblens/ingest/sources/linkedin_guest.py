"""LinkedIn public guest job search (HTML fragment), on demand only (DR-006).

Owner-required source with hard politeness limits: at most 1 request per 4 s and 400 requests per UTC day across
all processes, a 6-hour pause on any 429/999, never a bulk crawl, and only card fields are stored (title, company,
location, date, link); users apply on LinkedIn. Kill switch: SOURCE_LINKEDIN_GUEST=0.
"""

from __future__ import annotations

import html
import re
from urllib.parse import urlencode

from joblens.ingest.base import register
from joblens.ingest.http import BROWSER_UA, PoliteClient
from joblens.ingest.models import FetchResult, RawJob

SEARCH = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
HOST = "www.linkedin.com"


def _txt(s: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def parse_cards(page: str) -> list[dict]:
    out = []
    for card in re.findall(r"(?s)<li>(.*?)</li>", page):
        jid = re.search(r"jobPosting:(\d+)", card)
        if not jid:
            continue

        def g(pattern: str, c: str = card) -> str:
            m = re.search(pattern, c, re.S)
            return _txt(m.group(1)) if m else ""

        tm = re.search(r'<time[^>]*datetime="([^"]+)"', card)
        out.append(
            {
                "id": jid.group(1),
                "title": g(r'base-search-card__title">(.*?)</h3>'),
                "company": g(r'base-search-card__subtitle">(.*?)</h4>'),
                "location": g(r'job-search-card__location">(.*?)</span>'),
                "posted": tm.group(1) if tm else None,
                "benefits": g(r'job-posting-benefits__text">(.*?)</span>'),
            }
        )
    return out


@register
class LinkedInGuest:
    source_id = "linkedin_guest"
    kind = "search"
    rate_limit_per_min = 15.0
    daily_cap = 400
    min_interval = 4.0
    client_options = {"host_intervals": {HOST: 4.0}}

    def targets(self):
        return []  # on demand only: never part of scheduled ingestion

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:  # pragma: no cover - not scheduled
        return FetchResult(jobs=[], complete=False)

    def search(self, client: PoliteClient, query: str, location: str, start: int = 0) -> list[RawJob]:
        params = {"keywords": query, "location": location, "f_TPR": "r2592000", "start": start}
        r = client.get(f"{SEARCH}?{urlencode(params)}", headers={"User-Agent": BROWSER_UA})
        if r.status_code == 400 or r.status_code == 404:
            return []
        r.raise_for_status()
        jobs = []
        for c in parse_cards(r.text):
            if not c["title"] or not c["company"]:
                continue
            url = f"https://www.linkedin.com/jobs/view/{c['id']}"
            jobs.append(
                RawJob(
                    source_id=self.source_id,
                    external_id=f"li:{c['id']}",
                    title=c["title"],
                    company_name=c["company"],
                    location_raw=c["location"] or None,
                    apply_url=url,
                    source_url=url,
                    posted_at=c["posted"],
                    extra={"card_only": True},
                )
            )
        return jobs
