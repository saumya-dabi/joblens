"""Workday career sites via the public cxs JSON behind every myworkdayjobs.com site (DR-010: lazy descriptions).

Target = '<tenant>.wd<N>/<site>' from data/seeds/workday.txt (deduped case-insensitively by tenant+site).
List: POST https://<tenant>.wd<N>.myworkdayjobs.com/wday/cxs/<tenant>/<site>/jobs, 20 per page.
The list has no description, an absolute date only as 'Posted 3 Days Ago', and often 'N Locations' instead of a
place, so the location falls back to the externalPath's location segment. One detail call per site gives the
hiring organisation's display name.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from joblens.ingest.base import register
from joblens.ingest.http import PoliteClient, SourceBlocked
from joblens.ingest.models import FetchResult, RawJob
from joblens.ingest.seeds import company_name, load_seeds
from joblens.ingest.sources._keys import feed_max_pages

PAGE_SIZE = 20
MAX_JOBS_PER_SITE = 1000  # DR-010 allows 2,000; v1 stays at 1,000 for politeness
_TARGET = re.compile(r"^(?P<tenant>[A-Za-z0-9_-]+)\.(?P<wd>wd\d+)/(?P<site>[A-Za-z0-9_-]+)$")
_DAYS = re.compile(r"(\d+)\+?\s*days?\s+ago", re.I)
_N_LOCATIONS = re.compile(r"^\d+\s+locations?$", re.I)
_HEADERS = {"Accept": "application/json", "Content-Type": "application/json"}


def parse_target(target: str) -> tuple[str, str, str] | None:
    m = _TARGET.match(target.strip())
    return (m["tenant"], m["wd"], m["site"]) if m else None


def workday_targets(lines: list[str]) -> list[str]:
    """Valid 'tenant.wdN/site' entries, deduped by lower(tenant)+lower(site), first spelling wins."""
    out, seen = [], set()
    for line in lines:
        p = parse_target(line)
        if not p:
            continue
        key = (p[0].lower(), p[2].lower())
        if key not in seen:
            seen.add(key)
            out.append(line.strip())
    return out


def posted_on_to_iso(text: str | None, now: datetime | None = None) -> tuple[str | None, bool]:
    """'Posted Today' / 'Posted Yesterday' / 'Posted 3 Days Ago' / 'Posted 30+ Days Ago' -> (ISO date, approx)."""
    if not text:
        return None, False
    now = now or datetime.now(UTC)
    t = text.strip().lower()
    if "today" in t or "just posted" in t:
        days, approx = 0, False
    elif "yesterday" in t:
        days, approx = 1, False
    elif m := _DAYS.search(t):
        days, approx = int(m.group(1)), "+" in t
    else:
        return None, False
    d = (now - timedelta(days=days)).date()
    return f"{d.isoformat()}T00:00:00Z", approx


def location_from_path(path: str | None) -> str | None:
    """'/job/California---San-Francisco/Title_JR1' -> 'California, San Francisco'."""
    if not path:
        return None
    parts = path.strip("/").split("/")
    if len(parts) < 3 or parts[0] != "job":
        return None
    seg = parts[1].replace("---", ", ").replace("-", " ").strip()
    return seg or None


def _is_code_for(token: str, rest: str) -> bool:
    """'FGCU' + 'Florida Gulf Coast University' (acronym) or 'INABB' + 'ABB India' (code containing the name)."""
    words = [w for w in re.findall(r"[A-Za-z]+", rest) if w.lower() not in ("of", "and", "the", "for")]
    if not words:
        return False
    initials = "".join(w[0] for w in words[: len(token)]).upper()
    return initials == token or (
        len(words[0]) >= 2 and words[0].upper() in token and words[0].upper() != token
    )


def clean_company(name: str | None, tenant: str = "") -> str | None:
    """Workday hiring organisations carry entity codes: '100 Salesforce, Inc.', 'Acme Corp - 1000',
    'USA - 3310 Takeda ...', 'United Kingdom  Avis Budget UK Limited', 'FGCU Florida Gulf Coast University'.
    A leading number that is part of the tenant ('2020 Companies' for tenant '2020companies') is kept."""
    if not name:
        return None
    n = name.strip().lstrip("-–_ ").strip()
    n = re.sub(r"^[A-Za-z .]{2,30}\s+-\s+\d+\s+", "", n)  # 'USA - 3310 '
    n = re.sub(r"^[A-Z][A-Za-z .]{1,30}?\s{2,}", "", n)  # 'United Kingdom  '
    m = re.match(r"^(\d+)[\s_-]+", n)
    if m and not tenant.lower().startswith(m.group(1)):
        n = n[m.end() :]
    m = re.match(r"^([A-Z0-9]{3,})\s+(.+)$", n)
    if m and _is_code_for(m.group(1), m.group(2)):
        n = m.group(2)
    n = re.sub(r"\s*[-_]\s*\d+\s*$", "", n).strip()
    return n or None


@register
class Workday:
    source_id = "workday"
    kind = "ats"
    per_host_block = True
    rate_limit_per_min = 60.0
    daily_cap = None
    # 1 s per tenant host, plus one shared 0.5 s schedule per data centre (wdN.myworkdayjobs.com, http.DOMAIN_RULES).
    client_options = {"min_interval": 1.0, "retry_429": 3}

    def targets(self):
        return workday_targets(load_seeds("workday"))

    def target_host(self, target: str) -> str:
        p = parse_target(target)
        return f"{p[0]}.{p[1]}.myworkdayjobs.com" if p else target

    def _company(self, client: PoliteClient, base: str, external_path: str, tenant: str) -> str:
        try:
            r = client.get(f"{base}{external_path}", headers={"Accept": "application/json"})
            if r.status_code == 200:
                name = clean_company(((r.json() or {}).get("hiringOrganization") or {}).get("name"), tenant)
                if name:
                    return name
        except SourceBlocked:
            raise
        except Exception:  # the name is a nicety; never fail the site for it
            pass
        return company_name("workday", tenant, tenant.replace("_", " ").replace("-", " ").title())

    def fetch(self, client: PoliteClient, target: str) -> FetchResult:
        p = parse_target(target)
        if not p:
            return FetchResult(jobs=[], complete=False, error="bad workday target")
        tenant, wd, site = p
        host = f"https://{tenant}.{wd}.myworkdayjobs.com"
        base = f"{host}/wday/cxs/{tenant}/{site}"
        max_pages = feed_max_pages(MAX_JOBS_PER_SITE // PAGE_SIZE)
        now = datetime.now(UTC)
        jobs: list[RawJob] = []
        seen: set[str] = set()
        total: int | None = None
        company: str | None = None
        complete = False
        error = None
        for page in range(max_pages):
            body = {"appliedFacets": {}, "limit": PAGE_SIZE, "offset": page * PAGE_SIZE, "searchText": ""}
            try:
                r = client.post(f"{base}/jobs", json=body, headers=_HEADERS)
            except SourceBlocked as exc:
                if not jobs:
                    raise
                error = f"blocked after {page} pages: {exc}"
                break
            if r.status_code in (404, 410, 422) or (r.status_code == 400 and page == 0):
                return FetchResult(jobs=[], complete=False, error=f"site not found ({r.status_code})")
            r.raise_for_status()
            data = r.json() or {}
            if total is None:  # Workday reports total on the first page only (later pages say 0)
                total = int(data.get("total") or 0)
            postings = data.get("jobPostings") or []
            if company is None and postings and postings[0].get("externalPath"):
                company = self._company(client, base, postings[0]["externalPath"], tenant)
            for j in postings:
                path = j.get("externalPath")
                if not path or path in seen:
                    continue
                seen.add(path)
                posted, approx = posted_on_to_iso(j.get("postedOn"), now)
                loc_text = (j.get("locationsText") or "").strip()
                multi = bool(_N_LOCATIONS.match(loc_text))
                extra = {"posted_on": j.get("postedOn"), "tenant": tenant, "site": site}
                if approx:
                    extra["posted_approx"] = True
                if multi:
                    extra["locations_text"] = loc_text
                bullets = j.get("bulletFields") or []
                if bullets:
                    extra["req_id"] = bullets[0]
                url = f"{host}/{site}{path}"
                jobs.append(
                    RawJob(
                        source_id=self.source_id,
                        external_id=f"{target}:{path}",
                        title=j.get("title") or "",
                        company_name=company or tenant.title(),
                        location_raw=(location_from_path(path) if multi or not loc_text else loc_text),
                        description_html=None,  # fetched lazily from {base}{path} (jobPostingInfo.jobDescription)
                        apply_url=url,
                        source_url=url,
                        posted_at=posted,
                        company_ats="workday",
                        company_ats_slug=target,
                        extra=extra,
                    )
                )
            offset_next = (page + 1) * PAGE_SIZE
            if offset_next >= total:
                complete = True
                break
            if len(postings) < PAGE_SIZE:  # ended before `total`: trust it only if we saw (almost) all of it
                complete = len(seen) >= total * 0.95
                break
        # Capped (more pages than max_pages) or blocked mid-way -> never close postings we did not page through.
        return FetchResult(jobs=jobs, complete=complete and error is None, error=error)
