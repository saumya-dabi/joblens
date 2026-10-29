"""Adzuna search API (free key: ADZUNA_APP_ID + ADZUNA_APP_KEY; 25 requests/min, 250/day, 2,500/month).

Inert (no targets) without keys. Target = country code; each run reads the newest PAGES_PER_COUNTRY pages of
jobs posted in the last 30 days, so it is never `complete`. Terms: show "Jobs by Adzuna" and send users through
`redirect_url` (kept as source_url and apply_url).
"""

from __future__ import annotations

import httpx

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient, SourceBlocked
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.sources._keys import feed_max_pages, get_keys

API = "https://api.adzuna.com/v1/api/jobs"
KEYS = ("ADZUNA_APP_ID", "ADZUNA_APP_KEY")
RESULTS_PER_PAGE = 50
PAGES_PER_COUNTRY = 5  # 19 countries x 5 = 95 requests per full run, inside the 250/day budget
# Countries Adzuna serves, with their salary currency.
COUNTRIES = {
    "gb": "GBP", "us": "USD", "in": "INR", "de": "EUR", "fr": "EUR", "ca": "CAD", "au": "AUD", "nl": "EUR",
    "sg": "SGD", "at": "EUR", "be": "EUR", "br": "BRL", "ch": "CHF", "es": "EUR", "it": "EUR", "mx": "MXN",
    "nz": "NZD", "pl": "PLN", "za": "ZAR",
}  # fmt: skip
_CONTRACT = {
    "full_time": "full time",
    "part_time": "part time",
    "permanent": "permanent",
    "contract": "contract",
}


def to_raw(j: dict, cc: str, source_id: str = "adzuna") -> RawJob | None:
    if not j.get("id") or not j.get("title"):
        return None
    loc = j.get("location") or {}
    area = [a for a in loc.get("area") or [] if a]  # [country, region, ..., city]
    predicted = str(j.get("salary_is_predicted") or "0") == "1"
    smin = None if predicted else j.get("salary_min")
    smax = None if predicted else j.get("salary_max")
    emp = [_CONTRACT.get(str(j[k]), str(j[k])) for k in ("contract_time", "contract_type") if j.get(k)]
    url = j.get("redirect_url")
    return RawJob(
        source_id=source_id,
        external_id=f"{cc}:{j['id']}",
        title=j["title"],
        company_name=(j.get("company") or {}).get("display_name") or "",
        location_raw=loc.get("display_name"),
        description_html=j.get("description"),  # a snippet; the full text is behind redirect_url
        apply_url=url,
        source_url=url,
        posted_at=j.get("created"),
        employment_type_raw=", ".join(emp) or None,
        city=area[-1] if len(area) >= 3 else None,
        region=area[1] if len(area) >= 2 else None,
        country=cc.upper(),
        salary_min=float(smin) if smin else None,
        salary_max=float(smax) if smax else None,
        salary_currency=COUNTRIES.get(cc) if (smin or smax) else None,
        salary_period="year" if (smin or smax) else None,
        department=(j.get("category") or {}).get("label"),
        extra={
            "salary_predicted": predicted,
            "predicted_salary": [j.get("salary_min"), j.get("salary_max")] if predicted else None,
            "attribution": "Jobs by Adzuna",
        },
    )


def _country_for(location: str | None) -> tuple[str, str | None]:
    """Map a free-text location to (adzuna country code, `where` text or None)."""
    if not location:
        return "gb", None
    loc = location.strip()
    if loc.lower() in COUNTRIES:
        return loc.lower(), None
    try:
        from joblens.ingest.geo import country_code, parse_location

        cc = (country_code(loc) or "").lower()
        if cc in COUNTRIES:
            return cc, None
        cc = (parse_location(loc).country_code or "").lower()
        if cc in COUNTRIES:
            return cc, loc
    except Exception:
        pass
    return "gb", loc


@register
class Adzuna:
    source_id = "adzuna"
    kind = "aggregator"
    rate_limit_per_min = 24.0
    daily_cap = 250
    client_options = {"min_interval": 2.5, "host_caps": {"api.adzuna.com": 250}}

    def _keys(self):
        return get_keys(*KEYS)

    def targets(self):
        return list(COUNTRIES) if self._keys() else []

    def _page(self, client: PoliteClient, cc: str, page: int, keys: dict, **params) -> dict:
        q = {
            "app_id": keys["ADZUNA_APP_ID"],
            "app_key": keys["ADZUNA_APP_KEY"],
            "results_per_page": RESULTS_PER_PAGE,
            "content-type": "application/json",
        } | params
        # The keys ride in the query string: never let httpx put the URL into an error message (it is logged and
        # stored in source_runs.error).
        try:
            r = client.get(f"{API}/{cc}/search/{page}", params=q)
        except httpx.HTTPError as exc:
            raise RuntimeError(f"adzuna {cc} page {page}: {type(exc).__name__}") from None
        if r.status_code >= 400:
            raise RuntimeError(f"adzuna {cc} page {page}: HTTP {r.status_code}")
        return r.json()

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        keys = self._keys()
        if not keys:
            return FetchResult(jobs=[], complete=False, error="adzuna keys missing")
        cc = target.lower()
        jobs: list[RawJob] = []
        error = None
        for page in range(1, feed_max_pages(PAGES_PER_COUNTRY) + 1):
            try:
                data = self._page(client, cc, page, keys, max_days_old=30, sort_by="date")
            except SourceBlocked as exc:
                if not jobs:
                    raise
                error = f"blocked after {page - 1} pages: {exc}"
                break
            except RuntimeError as exc:  # keep what we already have
                if not jobs:
                    raise
                error = str(exc)
                break
            batch = data.get("results") or []
            jobs += [r for r in (to_raw(j, cc, self.source_id) for j in batch) if r]
            if len(batch) < RESULTS_PER_PAGE:
                break
        return FetchResult(jobs=jobs, complete=False, error=error)

    def search(self, client: PoliteClient, query: str, location: str | None = None) -> list[RawJob]:
        keys = self._keys()
        if not keys:
            return []
        cc, where = _country_for(location)
        params = {"what": query, "max_days_old": 30}
        if where:
            params["where"] = where
        data = self._page(client, cc, 1, keys, **params)
        return [r for r in (to_raw(j, cc, self.source_id) for j in data.get("results") or []) if r]
