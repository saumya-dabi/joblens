"""Turn a pasted job URL into a RawJob (P6): ATS public APIs first, then schema.org JSON-LD, then OpenGraph.

Routes (`classify`):
- Platforms that block server fetches (DR-010) are refused with `unsupported_url` and a hint: LinkedIn (no
  single-job path exists behind the LinkedIn guest connector's shared budget, so none is attempted), Naukri, Indeed,
  Glassdoor, Wellfound, Instahyre, foundit, iimjobs, hirist and Cutshort.
- ATS job URLs use the vendor's public JSON API, mapped by the ingest connector's own code (the response is fed to
  the connector through a canned client, so field mapping stays identical to ingest): Greenhouse, Lever, Ashby,
  Workable, SmartRecruiters, Recruitee; Workday uses the cxs job endpoint.
- Anything else is fetched as a page: a schema.org JobPosting in JSON-LD (handles @graph, arrays, nested
  mainEntity, HTML descriptions, jobLocation / applicantLocationRequirements, baseSalary, datePosted,
  hiringOrganization), else an OpenGraph/<title> fallback only when the page clearly is a single job page.
"""

from __future__ import annotations

import html as html_mod
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from joblens.alerts.parse import platform_for_host
from joblens.ingest.models import RawJob
from joblens.paste.fetch import PasteError, SafeFetcher

EXTENSION_HINT = "use the browser extension or import the alert email"
LINKEDIN_HINT = "LinkedIn job pages are not fetched from our server; use the browser extension or import the LinkedIn alert email"


@dataclass
class Route:
    kind: str  # greenhouse | lever | ashby | workable | smartrecruiters | recruitee | workday | page
    slug: str = ""
    job_id: str = ""
    host: str = ""
    extra: str = ""


_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def classify(url: str) -> Route:
    """Which fetch route a URL takes; raises PasteError(unsupported_url) for platforms we must not fetch."""
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    path = unquote(p.path)
    q = dict(parse_qsl(p.query))
    plat = platform_for_host(host)
    if plat == "linkedin":
        raise PasteError("unsupported_url", LINKEDIN_HINT)
    if plat is not None:
        raise PasteError("unsupported_url", EXTENSION_HINT)
    if host in (
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "boards.eu.greenhouse.io",
        "job-boards.eu.greenhouse.io",
    ):
        if m := re.match(r"^/([A-Za-z0-9_.-]+)/jobs/(\d+)", path):
            return Route("greenhouse", m.group(1), m.group(2), host)
        if path.startswith("/embed/job_app") and q.get("for") and (q.get("token") or "").isdigit():
            return Route("greenhouse", q["for"], q["token"], host)
    if host in ("jobs.lever.co", "jobs.eu.lever.co") and (
        m := re.match(rf"^/([A-Za-z0-9_.-]+)/({_UUID})", path, re.I)
    ):
        return Route("lever", m.group(1), m.group(2).lower(), host)
    if host == "jobs.ashbyhq.com" and (m := re.match(rf"^/([^/]+)/({_UUID})", path, re.I)):
        return Route("ashby", m.group(1), m.group(2).lower(), host)
    if host == "apply.workable.com" and (m := re.match(r"^/([A-Za-z0-9_-]+)/j/([A-Za-z0-9]+)", path)):
        return Route("workable", m.group(1), m.group(2).upper(), host)
    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com") and (
        m := re.match(r"^/([A-Za-z0-9_-]+)/(\d{6,})", path)
    ):
        return Route("smartrecruiters", m.group(1), m.group(2), host)
    if host.endswith(".recruitee.com") and (m := re.match(r"^/o/([A-Za-z0-9_-]+)", path)):
        return Route("recruitee", host.split(".", 1)[0], m.group(1), host)
    if host.endswith(".myworkdayjobs.com") and (
        m := re.match(r"^/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)/(job/.+)$", path)
    ):
        return Route("workday", host.split(".", 1)[0], m.group(2), host, m.group(1))
    return Route("page")


# ---------------------------------------------------------------------------------------------------------------
# ATS routes (reuse the ingest connectors' mapping through a canned client)
# ---------------------------------------------------------------------------------------------------------------


class _CannedResponse:
    status_code = 200

    def __init__(self, payload: Any):
        self._payload = payload

    def json(self) -> Any:
        return self._payload

    def raise_for_status(self) -> None:
        return None


class _CannedClient:
    """Stands in for PoliteClient: every get() returns the payload already fetched by the SafeFetcher."""

    def __init__(self, payload: Any):
        self.payload = payload

    def get(self, url: str, **kw) -> _CannedResponse:
        return _CannedResponse(self.payload)


def _json(fetcher: SafeFetcher, url: str, deadline: float | None) -> Any | None:
    r = fetcher.get(url, accept="application/json", deadline=deadline)
    if r.status in (404, 410):
        return None
    if r.status != 200:
        raise PasteError("fetch_failed", f"The job board answered HTTP {r.status}.")
    try:
        return r.json()
    except ValueError as exc:
        raise PasteError("fetch_failed", "The job board answered with something that is not JSON.") from exc


def _one(jobs: list[RawJob], external_id: str | None = None) -> RawJob | None:
    if external_id is not None:
        jobs = [j for j in jobs if j.external_id == external_id]
    return jobs[0] if jobs else None


def fetch_ats(route: Route, fetcher: SafeFetcher, deadline: float | None = None) -> RawJob | None:
    """The job via the vendor API, or None when the API does not know it (the caller falls back to the page)."""
    k, slug, jid = route.kind, route.slug, route.job_id
    if k == "greenhouse":
        from joblens.ingest.sources.greenhouse import Greenhouse

        data = _json(fetcher, f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{jid}", deadline)
        if not isinstance(data, dict) or not data.get("id"):
            return None
        return _one(Greenhouse().fetch(_CannedClient({"jobs": [data]}), slug).jobs)
    if k == "lever":
        from joblens.ingest.sources.lever import Lever

        api = "https://api.eu.lever.co" if ".eu." in route.host else "https://api.lever.co"
        data = _json(fetcher, f"{api}/v0/postings/{slug}/{jid}?mode=json", deadline)
        if not isinstance(data, dict) or not data.get("id"):
            return None
        return _one(Lever().fetch(_CannedClient([data]), slug).jobs)
    if k == "ashby":
        from joblens.ingest.sources.ashby import Ashby

        data = _json(
            fetcher,
            f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true",
            deadline,
        )
        if not isinstance(data, dict):
            return None
        return _one(Ashby().fetch(_CannedClient(data), slug).jobs, f"{slug}:{jid}")
    if k == "workable":
        from joblens.ingest.sources.workable import Workable

        data = _json(
            fetcher, f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true", deadline
        )
        if not isinstance(data, dict):
            return None
        jobs = Workable().fetch(_CannedClient(data), slug).jobs
        return _one([j for j in jobs if j.external_id.upper() == f"{slug}:{jid}".upper()])
    if k == "smartrecruiters":
        from joblens.ingest.sources.smartrecruiters import SmartRecruiters

        data = _json(fetcher, f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{jid}", deadline)
        if not isinstance(data, dict) or not data.get("id"):
            return None
        job = _one(SmartRecruiters().fetch(_CannedClient({"content": [data], "totalFound": 1}), slug).jobs)
        if job is not None:
            sections = ((data.get("jobAd") or {}).get("sections")) or {}
            parts = []
            for key in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
                sec = sections.get(key) or {}
                if sec.get("text"):
                    parts.append(f"<h3>{html_mod.escape(sec.get('title') or '')}</h3>{sec['text']}")
            job.description_html = "\n".join(parts) or None
        return job
    if k == "recruitee":
        from joblens.ingest.sources.recruitee import Recruitee

        data = _json(fetcher, f"https://{slug}.recruitee.com/api/offers/{jid}", deadline)
        offer = (data or {}).get("offer") if isinstance(data, dict) else None
        if not offer:
            return None
        return _one(Recruitee().fetch(_CannedClient({"offers": [offer]}), slug).jobs)
    if k == "workday":
        from joblens.ingest.sources.workday import clean_company, location_from_path, posted_on_to_iso

        tenant, site, path = slug, route.extra, jid
        data = _json(fetcher, f"https://{route.host}/wday/cxs/{tenant}/{site}/{path}", deadline)
        info = (data or {}).get("jobPostingInfo") if isinstance(data, dict) else None
        if not info or not info.get("title"):
            return None
        company = (
            clean_company(((data.get("hiringOrganization") or {}).get("name")), tenant) or tenant.title()
        )
        url = info.get("externalUrl") or f"https://{route.host}/{site}/{path}"
        posted, _ = posted_on_to_iso(info.get("postedOn"))
        return RawJob(
            source_id="paste",
            external_id=f"{tenant}:{info.get('jobReqId') or path}",
            title=info["title"],
            company_name=company,
            location_raw=info.get("location") or location_from_path("/" + path),
            description_html=info.get("jobDescription"),
            apply_url=url,
            source_url=url,
            posted_at=posted,
            employment_type_raw=info.get("timeType"),
            company_ats="workday",
            company_ats_slug=f"{tenant}/{site}",
        )
    return None


# ---------------------------------------------------------------------------------------------------------------
# Pages: JSON-LD JobPosting, then OpenGraph
# ---------------------------------------------------------------------------------------------------------------

_LD_RX = re.compile(
    r"<script[^>]*type\s*=\s*[\"']?application/ld\+json[\"']?[^>]*>(.*?)</script\s*>", re.I | re.S
)
_META_RX = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR_RX = re.compile(r"([a-zA-Z_:.-]+)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)")
_TITLE_RX = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def _load_ld(text: str) -> Any | None:
    s = text.strip()
    s = re.sub(r"^\s*(<!--|//\s*<!\[CDATA\[|<!\[CDATA\[)", "", s)
    s = re.sub(r"(-->|//\s*\]\]>|\]\]>)\s*$", "", s).strip()
    for candidate in (s, re.sub(r",\s*([}\]])", r"\1", s)):
        try:
            return json.loads(candidate, strict=False)
        except ValueError:
            continue
    return None


def _is_jobposting(obj: dict) -> bool:
    t = obj.get("@type")
    types = t if isinstance(t, list) else [t]
    return any(isinstance(x, str) and x.rsplit("/", 1)[-1].rsplit(":", 1)[-1] == "JobPosting" for x in types)


def find_jobpostings(doc: str) -> list[dict]:
    out: list[dict] = []

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 8:
            return
        if isinstance(node, list):
            for x in node:
                walk(x, depth + 1)
        elif isinstance(node, dict):
            if _is_jobposting(node):
                out.append(node)
                return
            for key in ("@graph", "mainEntity", "mainEntityOfPage", "itemListElement", "item", "hasPart"):
                if key in node:
                    walk(node[key], depth + 1)

    for m in _LD_RX.finditer(doc):
        data = _load_ld(html_mod.unescape(m.group(1)) if "&quot;" in m.group(1)[:200] else m.group(1))
        if data is not None:
            walk(data)
    return out


def _s(v: Any) -> str | None:
    if v is None:
        return None
    if isinstance(v, dict):
        v = v.get("name") or v.get("@value") or v.get("value")
    if isinstance(v, list):
        v = next((_s(x) for x in v if _s(x)), None)
    if v is None:
        return None
    s = html_mod.unescape(str(v)).strip()
    return s or None


def _num(v: Any) -> float | None:
    try:
        if isinstance(v, str):
            v = v.replace(",", "").strip()
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


_PERIODS = {"YEAR": "year", "MONTH": "month", "WEEK": "week", "DAY": "day", "HOUR": "hour"}


def _salary(jp: dict) -> tuple[float | None, float | None, str | None, str | None]:
    bs = jp.get("baseSalary") or jp.get("estimatedSalary")
    if isinstance(bs, list):
        bs = bs[0] if bs else None
    if not isinstance(bs, dict):
        n = _num(bs)
        return n, n, None, None
    cur = _s(bs.get("currency"))
    val = bs.get("value")
    if isinstance(val, list):
        val = val[0] if val else None
    unit = None
    if isinstance(val, dict):
        lo, hi = _num(val.get("minValue")), _num(val.get("maxValue"))
        single = _num(val.get("value"))
        if lo is None and hi is None and single is not None:
            lo = hi = single
        unit = _s(val.get("unitText"))
    else:
        lo = hi = _num(val)
    unit = unit or _s(bs.get("unitText"))
    period = _PERIODS.get((unit or "").upper().strip())
    return lo, hi, cur, period


def _place_parts(place: Any) -> tuple[str | None, str | None, str | None, str | None]:
    """(text, city, region, country) for one schema.org Place / PostalAddress / string."""
    if isinstance(place, str):
        return place.strip() or None, None, None, None
    if not isinstance(place, dict):
        return None, None, None, None
    addr = place.get("address", place)
    if isinstance(addr, list):
        addr = addr[0] if addr else {}
    if isinstance(addr, str):
        return addr.strip() or _s(place.get("name")), None, None, None
    if not isinstance(addr, dict):
        return _s(place.get("name")), None, None, None
    city, region, country = (
        _s(addr.get("addressLocality")),
        _s(addr.get("addressRegion")),
        _s(addr.get("addressCountry")),
    )
    parts = []
    for x in (city, region, country):
        if x and x not in parts:
            parts.append(x)
    text = ", ".join(parts) or _s(place.get("name")) or _s(addr.get("streetAddress"))
    return text, city, region, country


def _iso_date(v: Any) -> str | None:
    s = _s(v)
    if not s:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s + "T00:00:00Z"
    return s


def jobposting_to_raw(jp: dict, page_url: str, site_name: str | None = None) -> RawJob | None:
    title = _s(jp.get("title")) or _s(jp.get("name"))
    if not title:
        return None
    org = jp.get("hiringOrganization")
    company = _s(org) if org is not None else None
    company = company or site_name or company_from_host(page_url)
    locs = jp.get("jobLocation")
    locs = locs if isinstance(locs, list) else ([locs] if locs else [])
    parsed = [p for p in (_place_parts(x) for x in locs) if p[0]]
    loc_type = " ".join(
        str(x)
        for x in (
            jp.get("jobLocationType")
            if isinstance(jp.get("jobLocationType"), list)
            else [jp.get("jobLocationType")]
        )
        if x
    )
    remote = "TELECOMMUTE" in loc_type.upper()
    reqs = jp.get("applicantLocationRequirements")
    reqs = reqs if isinstance(reqs, list) else ([reqs] if reqs else [])
    req_names = [n for n in (_s(r) for r in reqs) if n]
    if parsed:
        location_raw = " / ".join(p[0] for p in parsed[:3])
        _, city, region, country = parsed[0]
    else:
        city = region = country = None
        location_raw = None
    if remote and not parsed:
        location_raw = "Remote" + (f" ({', '.join(req_names[:3])})" if req_names else "")
        country = req_names[0] if len(req_names) == 1 else None
    smin, smax, scur, sper = _salary(jp)
    emp = jp.get("employmentType")
    emp = ", ".join(str(x) for x in emp) if isinstance(emp, list) else (str(emp) if emp else None)
    ident = jp.get("identifier")
    ident = _s(ident) if not isinstance(ident, dict) else _s(ident.get("value") or ident.get("name"))
    url = _s(jp.get("url"))
    if not url or not url.lower().startswith(("http://", "https://")):
        url = page_url
    desc = jp.get("description")
    extra: dict[str, Any] = {}
    if ident:
        extra["identifier"] = ident
    if jp.get("validThrough"):
        extra["valid_through"] = _s(jp.get("validThrough"))
    if req_names and parsed:
        extra["applicant_locations"] = req_names[:5]
    return RawJob(
        source_id="paste",
        external_id=ident or url,
        title=title,
        company_name=company,
        location_raw=location_raw,
        description_html=html_mod.unescape(desc)
        if isinstance(desc, str) and "&lt;" in desc
        else (desc if isinstance(desc, str) else None),
        apply_url=url,
        source_url=page_url,
        posted_at=_iso_date(jp.get("datePosted")),
        employment_type_raw=emp,
        workplace_raw="remote" if remote else None,
        city=city,
        region=region,
        country=country,
        salary_min=smin,
        salary_max=smax,
        salary_currency=scur,
        salary_period=sper if (smin or smax) else None,
        extra=extra,
    )


def company_from_host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    labels = [x for x in host.split(".") if x not in ("careers", "jobs", "apply", "join", "work", "hire")]
    core = labels[-2] if len(labels) >= 2 else (labels[0] if labels else host)
    return core.replace("-", " ").title()


def _metas(doc: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for tag in _META_RX.findall(doc[:300_000]):
        attrs = {k.lower(): v.strip("\"'") for k, v in _ATTR_RX.findall(tag)}
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        if key and "content" in attrs and key not in out:
            out[key] = html_mod.unescape(attrs["content"]).strip()
    return out


_JOB_PATH = re.compile(
    r"/(jobs?|careers?|positions?|openings?|vacanc(y|ies)|roles?|opportunit(y|ies)|postings?|job-?details?|stellen|"
    r"vacatures?|empleo|offres?)(/|-|$)|[?&](gh_jid|jobid|job_id|jid|vacancyid|req(uisition)?id)=",
    re.I,
)
_APPLY = re.compile(
    r">\s*(apply|apply now|apply for (this|the) (job|role|position)|submit application)\s*<", re.I
)
_LISTING_TITLE = re.compile(
    r"\b(\d+\s+jobs|job search|search jobs|all jobs|open positions|careers at|join us)\b", re.I
)
_TITLE_SPLIT = re.compile(r"\s+(?:\||–|—|-|·|@|at)\s+")


def opengraph_to_raw(doc: str, page_url: str) -> RawJob | None:
    """Fallback for pages without JSON-LD: only when the URL and the page clearly describe one job."""
    m = _metas(doc)
    tm = _TITLE_RX.search(doc[:300_000])
    page_title = html_mod.unescape(re.sub(r"\s+", " ", tm.group(1))).strip() if tm else ""
    raw_title = m.get("og:title") or m.get("twitter:title") or page_title
    if not raw_title:
        return None
    path_ok = bool(_JOB_PATH.search(urlsplit(page_url).path + "?" + urlsplit(page_url).query))
    og_type = (m.get("og:type") or "").lower()
    if not (path_ok and (_APPLY.search(doc) or "job" in og_type)):
        return None
    if _LISTING_TITLE.search(raw_title):
        return None
    site = m.get("og:site_name")
    parts = [p.strip() for p in _TITLE_SPLIT.split(raw_title) if p.strip()]
    title = parts[0] if parts else raw_title
    company = site
    if not company and len(parts) > 1:
        company = re.sub(r"\b(careers?|jobs?)\b", "", parts[1], flags=re.I).strip(" -|") or None
    company = company or company_from_host(page_url)
    if len(title) < 3 or len(title) > 150:
        return None
    return RawJob(
        source_id="paste",
        external_id=page_url,
        title=title,
        company_name=company,
        description_html=m.get("og:description") or m.get("description"),
        apply_url=page_url,
        source_url=page_url,
    )


def from_page(fetched_url: str, doc: str, requested_url: str) -> tuple[RawJob | None, str]:
    """(RawJob, method) from an HTML page; method is jsonld | opengraph."""
    postings = find_jobpostings(doc)
    if postings:
        site = _metas(doc).get("og:site_name")

        def norm(u: str | None) -> str:
            return (u or "").split("?", 1)[0].split("#", 1)[0].rstrip("/").lower()

        targets = {norm(fetched_url), norm(requested_url)}
        best = next((jp for jp in postings if norm(_s(jp.get("url"))) in targets), None)
        if best is None and len(postings) > 1:
            return None, "jsonld"  # a listing page with many postings: not one job
        raw = jobposting_to_raw(best or postings[0], fetched_url, site)
        if raw is not None:
            return raw, "jsonld"
    return opengraph_to_raw(doc, fetched_url), "opengraph"
