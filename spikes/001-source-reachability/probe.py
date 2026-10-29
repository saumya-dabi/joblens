#!/usr/bin/env python3
"""Spike S1 — source reachability probe for the JobLens global job index.

Fetches ONE real sample from every candidate job source and records whether it
works, auth needs, jobs/request, field coverage (date/location/salary/desc),
rate-limit notes and ToS/robots notes. Also runs the Common Crawl ATS seeding test.

Usage:
  python probe.py sources [--only NAME ...]   # probe sources  -> results.json, samples/*.json
  python probe.py seed [--pages N]            # Common Crawl seeding -> seeds/*.txt, seeding.json
  python probe.py all                          # both
Throwaway spike code: polite (>=1 s between requests per host, 20 s timeouts),
hard per-host request caps for scraped sites (LinkedIn: 3 total incl. robots.txt).
"""
import argparse, json, os, random, re, sys, threading, time, html as htmlmod
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from urllib.robotparser import RobotFileParser

import httpx

HERE = Path(__file__).resolve().parent
BOT_UA = "JobLensBot/0.1 (+https://getjoblens.vercel.app)"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")
TIMEOUT = 20.0

# ---------------------------------------------------------------- politeness
_host_lock = defaultdict(threading.Lock)
_host_last = {}
_host_count = Counter()
HOST_GAP = {"www.linkedin.com": 4.5, "data.commoncrawl.org": 0.3}
HOST_CAP = {"www.linkedin.com": 3, "www.naukri.com": 3, "wellfound.com": 2,
            "www.instahyre.com": 3, "cutshort.io": 3, "www.iimjobs.com": 3,
            "www.hirist.tech": 3, "in.indeed.com": 3}  # caps include robots.txt (1)
STOP_HOSTS = set()  # hosts that returned 429/999 -> no further requests

client = httpx.Client(timeout=TIMEOUT, follow_redirects=True)


class Capped(Exception):
    pass


def req(method, url, ua=BOT_UA, headers=None, **kw):
    host = urlparse(url).netloc
    if host in STOP_HOSTS:
        raise Capped(f"{host} stopped after 429/999")
    with _host_lock[host]:
        if host in HOST_CAP and _host_count[host] >= HOST_CAP[host]:
            raise Capped(f"request cap {HOST_CAP[host]} reached for {host}")
        gap = HOST_GAP.get(host, 1.05)
        wait = _host_last.get(host, 0) + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        h = {"User-Agent": ua, "Accept": "application/json, text/html;q=0.9, */*;q=0.8"}
        h.update(headers or {})
        _host_count[host] += 1
        t0 = time.time()
        try:
            r = client.request(method, url, headers=h, **kw)
        finally:
            _host_last[host] = time.time()
        if r.status_code in (429, 999):
            STOP_HOSTS.add(host)
        return r


def get(url, **kw):
    return req("GET", url, **kw)


ROBOTS_CACHE = {}  # filled from previous results.json when --reuse-robots (saves capped requests)


def robots(base, path, ua=BOT_UA):
    """Fetch robots.txt and test the job path for '*' and our bot (Python robotparser = first-match semantics)."""
    if base in ROBOTS_CACHE:
        return dict(ROBOTS_CACHE[base], cached=True)
    try:
        r = get(base.rstrip("/") + "/robots.txt", ua=BROWSER_UA)
    except Exception as e:
        return {"robots_status": None, "error": str(e)[:120]}
    out = {"robots_status": r.status_code, "path": path}
    if r.status_code == 200:
        rp = RobotFileParser()
        rp.parse(r.text.splitlines())
        out["allowed_for_*"] = rp.can_fetch("*", base + path)
        out["allowed_for_JobLensBot"] = rp.can_fetch("JobLensBot", base + path)
        out["allowed_for_Googlebot"] = rp.can_fetch("Googlebot", base + path)
        dis = [l.strip() for l in r.text.splitlines() if l.lower().startswith("disallow")]
        out["n_disallow_rules"] = len(dis)
        out["mentions_ai_or_bots"] = bool(re.search(r"GPTBot|CCBot|ClaudeBot|anthropic|ai-crawler", r.text, re.I))
    return out


# ---------------------------------------------------------------- helpers
def strip_html(s):
    s = htmlmod.unescape(s or "")  # Greenhouse 'content' is entity-escaped HTML
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


SAL_RE = re.compile(r"(?:[$€£₹]|USD|EUR|GBP|INR)\s?\d[\d,.]*\s?[kKmM]?\s?(?:-|–|—|to)\s?(?:[$€£₹]|USD|EUR|GBP|INR)?\s?\d")


def norm(title, date, loc, salary, desc, extra=None):
    full = strip_html(desc) if desc else ""
    d = {"title": title, "date": date, "location": loc, "salary": salary, "desc": full[:240] or None,
         "salary_in_desc": bool(SAL_RE.search(full))}
    if extra:
        d.update(extra)
    return d


def coverage(jobs):
    if not jobs:
        return {}
    cov = {}
    for f in ("date", "location", "salary", "desc", "salary_in_desc"):
        n = sum(1 for j in jobs if j.get(f) not in (None, "", [], {}, 0))
        cov[f] = f"{n}/{len(jobs)}"
    return cov


def yn(cov_val):
    if not cov_val:
        return "?"
    n, d = map(int, cov_val.split("/"))
    return "Y" if n == d else ("N" if n == 0 else f"partial({n}/{d})")


def env_keys(names):
    """Presence-only check of keys in ~/.hermes/.env and os.environ. Never returns values."""
    found = {n: bool(os.environ.get(n)) for n in names}
    p = Path.home() / ".hermes" / ".env"
    if p.exists():
        for line in p.read_text(errors="ignore").splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Z0-9_]+)\s*=\s*(.*)$", line)
            if m and m.group(1) in found and m.group(2).strip().strip('"\''):
                found[m.group(1)] = True
    return found


def headers_rl(r):
    return {k: v for k, v in r.headers.items()
            if re.search(r"rate|limit|retry-after|x-ratelimit|cf-ray|server|x-datadome", k, re.I)}


# ---------------------------------------------------------------- source probes
# Each returns dict(status, jobs(list of normalized), total(optional), notes, url)

def p_greenhouse():
    out = {}
    for slug in ("stripe", "airbnb", "groww"):
        url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true&pay_transparency=true"
        r = get(url)
        out = {"url": url, "status": r.status_code, "rl_headers": headers_rl(r)}
        if r.status_code == 200 and r.json().get("jobs"):
            js = r.json()["jobs"]
            out["jobs"] = [norm(j["title"], j.get("first_published") or j.get("updated_at"),
                                (j.get("location") or {}).get("name"),
                                j.get("pay_input_ranges") or None, j.get("content"),
                                {"offices": [o.get("name") for o in j.get("offices", [])][:3]}) for j in js]
            out["total"] = r.json().get("meta", {}).get("total", len(js))
            out["slug"] = slug
            out["raw_keys"] = sorted(js[0].keys())
            return out
    return out


def p_lever():
    out = {}
    for slug in ("spotify", "palantir", "meesho"):
        url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
        r = get(url)
        out = {"url": url, "status": r.status_code, "rl_headers": headers_rl(r)}
        if r.status_code == 200 and isinstance(r.json(), list) and r.json():
            js = r.json()
            out["jobs"] = [norm(j["text"], j.get("createdAt"), (j.get("categories") or {}).get("location"),
                                j.get("salaryRange"), j.get("descriptionPlain") or j.get("description"),
                                {"country": j.get("country")}) for j in js]
            out["total"] = len(js)
            out["slug"] = slug
            out["raw_keys"] = sorted(js[0].keys())
            return out
    return out


def p_ashby():
    out = {}
    for slug in ("openai", "linear", "ramp"):
        url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
        r = get(url)
        out = {"url": url, "status": r.status_code, "rl_headers": headers_rl(r)}
        if r.status_code == 200 and r.json().get("jobs"):
            js = r.json()["jobs"]
            out["jobs"] = [norm(j["title"], j.get("publishedAt"), j.get("location"),
                                (j.get("compensation") or {}).get("compensationTierSummary"),
                                j.get("descriptionPlain") or j.get("descriptionHtml"),
                                {"country": ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry")})
                           for j in js]
            out["total"] = len(js)
            out["slug"] = slug
            out["raw_keys"] = sorted(js[0].keys())
            return out
    return out


def p_workable():
    out = {}
    tried = []
    for slug in ("huggingface", "workable", "careers-page", "hotjar", "toggl"):
        url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true"
        r = get(url)
        tried.append((slug, r.status_code))
        out = {"url": url, "status": r.status_code, "rl_headers": headers_rl(r), "tried": tried}
        if r.status_code == 200 and r.json().get("jobs"):
            js = r.json()["jobs"]
            out["jobs"] = [norm(j["title"], j.get("published_on") or j.get("created_at"),
                                ", ".join(x for x in [j.get("city"), j.get("state"), j.get("country")] if x),
                                None, j.get("description"), {"country": j.get("country")}) for j in js]
            out["total"] = len(js)
            out["slug"] = slug
            out["raw_keys"] = sorted(js[0].keys())
            # v3 endpoint shape check (1 request)
            try:
                r3 = req("POST", f"https://apply.workable.com/api/v3/accounts/{slug}/jobs",
                         json={"query": "", "location": [], "department": [], "worktype": [], "remote": []})
                out["v3_status"] = r3.status_code
                if r3.status_code == 200:
                    out["v3_total"] = r3.json().get("total")
                    out["v3_keys"] = sorted((r3.json().get("results") or [{}])[0].keys())
            except Exception as e:
                out["v3_error"] = str(e)[:120]
            return out
    return out


def p_smartrecruiters():
    out = {}
    for slug in ("Visa", "BoschGroup", "ServiceNow"):
        url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100"
        r = get(url)
        out = {"url": url, "status": r.status_code, "rl_headers": headers_rl(r)}
        if r.status_code == 200 and r.json().get("content"):
            js = r.json()["content"]
            out["jobs"] = [norm(j["name"], j.get("releasedDate"), (j.get("location") or {}).get("fullLocation")
                                or (j.get("location") or {}).get("city"), None, None,
                                {"country": (j.get("location") or {}).get("country")}) for j in js]
            out["total"] = r.json().get("totalFound")
            out["slug"] = slug
            out["raw_keys"] = sorted(js[0].keys())
            # description needs a per-posting detail call
            d = get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{js[0]['id']}")
            if d.status_code == 200:
                sec = (d.json().get("jobAd") or {}).get("sections") or {}
                out["jobs"][0]["desc"] = strip_html((sec.get("jobDescription") or {}).get("text"))[:240]
                out["detail_call_needed_for_desc"] = True
            return out
    return out


def p_recruitee():
    out, tried = {}, []
    for slug in ("bunq", "channable", "mollie", "recruitee", "picnic"):
        url = f"https://{slug}.recruitee.com/api/offers/"
        try:
            r = get(url)
        except Exception as e:
            tried.append((slug, str(e)[:60])); continue
        tried.append((slug, r.status_code))
        out = {"url": url, "status": r.status_code, "tried": tried, "rl_headers": headers_rl(r)}
        if r.status_code == 200 and r.json().get("offers"):
            js = r.json()["offers"]
            def sal(j):
                s = j.get("salary") or {}
                return s if (s.get("min") or s.get("max")) else None
            out["jobs"] = [norm(j["title"], j.get("published_at") or j.get("created_at"),
                                j.get("location") or ", ".join(x for x in [j.get("city"), j.get("country")] if x),
                                sal(j), j.get("description"), {"country": j.get("country_code")}) for j in js]
            out["total"] = len(js)
            out["slug"] = slug
            out["raw_keys"] = sorted(js[0].keys())
            return out
    return out


WORKDAY_TENANTS = [("nvidia", 5, "NVIDIAExternalCareerSite"), ("salesforce", 12, "External_Career_Site"),
                   ("adobe", 5, "external_experienced")]


def workday_list(tenant, n, site, limit=20, offset=0):
    url = f"https://{tenant}.wd{n}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
    return url, req("POST", url, json={"appliedFacets": {}, "limit": limit, "offset": offset, "searchText": ""},
                    headers={"Content-Type": "application/json", "Accept": "application/json"})


def p_workday():
    tenants = []
    first = None
    for tenant, n, site in WORKDAY_TENANTS:
        try:
            url, r = workday_list(tenant, n, site)
        except Exception as e:
            tenants.append({"tenant": tenant, "error": str(e)[:100]}); continue
        t = {"tenant": f"{tenant}.wd{n}/{site}", "status": r.status_code}
        if r.status_code == 200:
            d = r.json()
            t["total"] = d.get("total")
            t["returned"] = len(d.get("jobPostings", []))
            if first is None and d.get("jobPostings"):
                js = d["jobPostings"]
                first = {"url": url, "status": 200, "rl_headers": headers_rl(r), "raw_keys": sorted(js[0].keys()),
                         "jobs": [norm(j.get("title"), j.get("postedOn"), j.get("locationsText"), None, None) for j in js],
                         "total": d.get("total")}
                det = get(f"https://{tenant}.wd{n}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{js[0]['externalPath']}")
                if det.status_code == 200:
                    info = det.json().get("jobPostingInfo", {})
                    first["jobs"][0]["desc"] = strip_html(info.get("jobDescription"))[:240]
                    first["jobs"][0]["date"] = info.get("startDate") or first["jobs"][0]["date"]
                    first["detail_keys"] = sorted(info.keys())
                    first["detail_call_needed_for_desc"] = True
        tenants.append(t)
    out = first or {"status": tenants[0].get("status") if tenants else None}
    out["tenants"] = tenants
    return out


def p_adzuna():
    keys = env_keys(["ADZUNA_APP_ID", "ADZUNA_APP_KEY"])
    url = "https://api.adzuna.com/v1/api/jobs/gb/search/1?results_per_page=20&what=product%20manager"
    r = get(url)
    return {"url": url, "status": r.status_code, "keys_present": keys, "body_head": r.text[:160],
            "rl_headers": headers_rl(r)}


def p_jooble():
    keys = env_keys(["JOOBLE_API_KEY"])
    url = "https://jooble.org/api/"
    r = req("POST", url, json={"keywords": "product manager", "location": "India"})
    return {"url": url, "status": r.status_code, "keys_present": keys, "body_head": r.text[:160]}


def p_remotive():
    url = "https://remotive.com/api/remote-jobs?limit=50"
    r = get(url)
    out = {"url": url, "status": r.status_code, "rl_headers": headers_rl(r)}
    if r.status_code == 200:
        d = r.json(); js = d.get("jobs", [])
        out["jobs"] = [norm(j["title"], j.get("publication_date"), j.get("candidate_required_location"),
                            j.get("salary"), j.get("description")) for j in js]
        out["total"] = d.get("total-job-count") or d.get("job-count")
        out["legal_notice"] = (d.get("0-legal-notice") or d.get("00-warning") or "")[:300]
        out["raw_keys"] = sorted(js[0].keys()) if js else []
    return out


def p_arbeitnow():
    url = "https://www.arbeitnow.com/api/job-board-api"
    r = get(url)
    out = {"url": url, "status": r.status_code, "rl_headers": headers_rl(r)}
    if r.status_code == 200:
        d = r.json(); js = d.get("data", [])
        out["jobs"] = [norm(j["title"], j.get("created_at"), j.get("location"), None, j.get("description"),
                            {"remote": j.get("remote")}) for j in js]
        out["meta"] = d.get("meta")
        out["links"] = d.get("links")
        out["raw_keys"] = sorted(js[0].keys()) if js else []
    return out


def p_remoteok():
    url = "https://remoteok.com/api"
    r = get(url)
    out = {"url": url, "status": r.status_code, "rl_headers": headers_rl(r)}
    if r.status_code == 200:
        d = r.json()
        out["legal_notice"] = (d[0].get("legal") if d and isinstance(d[0], dict) else "")[:400]
        js = [x for x in d[1:] if isinstance(x, dict)]
        out["jobs"] = [norm(j.get("position"), j.get("date"), j.get("location"),
                            (j.get("salary_min"), j.get("salary_max")) if j.get("salary_max") else None,
                            j.get("description")) for j in js]
        out["total"] = len(js)
        out["raw_keys"] = sorted(js[0].keys()) if js else []
    return out


def p_himalayas():
    url = "https://himalayas.app/jobs/api?limit=20&offset=0"
    r = get(url)
    out = {"url": url, "status": r.status_code, "rl_headers": headers_rl(r)}
    if r.status_code == 200:
        d = r.json(); js = d.get("jobs", [])
        out["jobs"] = [norm(j.get("title"), j.get("pubDate"), j.get("locationRestrictions"),
                            (j.get("minSalary"), j.get("maxSalary"), j.get("currency")) if j.get("maxSalary") or j.get("minSalary") else None,
                            j.get("description") or j.get("excerpt")) for j in js]
        out["total"] = d.get("totalCount")
        out["limit_echo"] = d.get("limit")
        out["raw_keys"] = sorted(js[0].keys()) if js else []
    return out


def p_muse():
    url = "https://www.themuse.com/api/public/jobs?page=1"
    r = get(url)
    out = {"url": url, "status": r.status_code, "rl_headers": headers_rl(r)}
    if r.status_code == 200:
        d = r.json(); js = d.get("results", [])
        out["jobs"] = [norm(j.get("name"), j.get("publication_date"), [l.get("name") for l in j.get("locations", [])],
                            None, j.get("contents")) for j in js]
        out["total"] = d.get("total")
        out["page_count"] = d.get("page_count")
        out["raw_keys"] = sorted(js[0].keys()) if js else []
    return out


def p_jobicy():
    url = "https://jobicy.com/api/v2/remote-jobs?count=50"
    r = get(url)
    out = {"url": url, "status": r.status_code, "rl_headers": headers_rl(r)}
    if r.status_code == 200:
        d = r.json(); js = d.get("jobs", [])
        out["jobs"] = [norm(j.get("jobTitle"), j.get("pubDate"), j.get("jobGeo"),
                            (j.get("salaryMin"), j.get("salaryMax"), j.get("salaryCurrency")) if (j.get("salaryMax") or j.get("salaryMin")) else None,
                            j.get("jobDescription")) for j in js]
        out["total"] = d.get("jobCount")
        out["api_notes"] = {k: d.get(k) for k in ("friendlyNotice", "apiVersion", "documentationUrl") if k in d}
        out["raw_keys"] = sorted(js[0].keys()) if js else []
    return out


def p_usajobs():
    keys = env_keys(["USAJOBS_API_KEY", "USAJOBS_EMAIL"])
    url = "https://data.usajobs.gov/api/search?Keyword=product%20manager&ResultsPerPage=25"
    r = get(url, headers={"Host": "data.usajobs.gov"})
    return {"url": url, "status": r.status_code, "keys_present": keys, "body_head": r.text[:160]}


def p_linkedin():
    out = {"robots": robots("https://www.linkedin.com", "/jobs-guest/jobs/api/seeMoreJobPostings/search")}
    url = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
           "?keywords=product%20manager&location=India&start=0")
    r = get(url, ua=BROWSER_UA, headers={"Accept": "text/html"})
    out.update({"url": url, "status": r.status_code, "ua": "browser", "rl_headers": headers_rl(r)})
    if r.status_code == 200:
        cards = []
        for c in re.findall(r"(?s)<li>(.*?)</li>", r.text):
            if not re.search(r"jobPosting:(\d+)", c):
                continue
            g = lambda p: (lambda m: strip_html(m.group(1)) if m else "")(re.search(p, c, re.S))
            tm = re.search(r'<time[^>]*datetime="([^"]+)"', c)
            sal = g(r'job-search-card__salary-info[^>]*>(.*?)</span>')
            cards.append(norm(g(r'base-search-card__title">(.*?)</h3>'), tm.group(1) if tm else None,
                              g(r'job-search-card__location">(.*?)</span>'), sal or None, None,
                              {"company": g(r'base-search-card__subtitle">(.*?)</h4>')}))
        out["jobs"] = cards
        out["note"] = "desc requires a per-job /jobs-guest/jobs/api/jobPosting/<id> call (not made: request cap)"
    return out


def p_naukri():
    out = {"robots": robots("https://www.naukri.com", "/jobapi/v3/search")}
    url = ("https://www.naukri.com/jobapi/v3/search?noOfResults=20&urlType=search_by_keyword&searchType=adv"
           "&keyword=product%20manager&pageNo=1&k=product%20manager&seoKey=product-manager-jobs&src=jobsearchDesk")
    r = get(url, ua=BROWSER_UA, headers={"appid": "109", "systemid": "Naukri", "Accept": "application/json",
                                          "clientid": "d3skt0p", "gid": "LOCATION,INDUSTRY,EDUCATION,FAREA_ROLE"})
    out.update({"url": url, "status": r.status_code, "ua": "browser+appid", "rl_headers": headers_rl(r),
                "body_head": r.text[:200] if r.status_code != 200 else None})
    if r.status_code == 200:
        try:
            d = r.json(); js = d.get("jobDetails", [])
            def ph(j, t):
                return next((p.get("label") for p in j.get("placeholders", []) if p.get("type") == t), None)
            out["jobs"] = [norm(j.get("title"), j.get("createdDate") or j.get("footerPlaceholderLabel"),
                                ph(j, "location"), ph(j, "salary"), j.get("jobDescription")) for j in js]
            out["total"] = d.get("noOfJobs")
        except Exception as e:
            out["parse_error"] = str(e)[:120]
    return out


TITLE_KEYS = ("title", "jobTitle", "job_title", "designation", "name")
DATE_KEYS = ("createdAt", "postedAt", "created", "createdDate", "publishedOn", "liveStartAt", "postedOn", "publishedAt",
             "datePosted", "updatedAt", "firstActivatedAt", "postedDate", "addedOn", "created_at", "publishDate")
LOC_KEYS = ("location", "locations", "locationNames", "city", "cities", "locationName", "jobLocation", "locationsList", "loc")
SAL_KEYS = ("salary", "compensation", "salaryRange", "minSalary", "maxSalary", "ctc", "minCtc", "salaryMin", "salaryText")
DESC_KEYS = ("description", "jobDescription", "descriptionSnippet", "jd", "summary", "highlights", "requirements")


def nextdata_jobs(page):
    """Find the largest list of job-like dicts in __NEXT_DATA__ (or Apollo state) and report field coverage."""
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    if not m:
        return None
    try:
        root = json.loads(m.group(1))
    except Exception:
        return {"error": "unparseable __NEXT_DATA__"}
    best, typed = [], defaultdict(list)
    def walk(o, depth=0):
        nonlocal best
        if depth > 25:
            return
        if isinstance(o, dict):
            t = o.get("__typename")
            if t and any(k in o for k in TITLE_KEYS) and re.search(r"job|listing|opening|posting", t, re.I):
                typed[t].append(o)
            for v in o.values():
                walk(v, depth + 1)
        elif isinstance(o, list):
            ds = [x for x in o if isinstance(x, dict)]
            if len(ds) >= 3 and sum(1 for x in ds if any(k in x for k in TITLE_KEYS)) >= 0.8 * len(ds) \
                    and sum(1 for x in ds if any(k in x for k in DATE_KEYS + LOC_KEYS)) >= 0.5 * len(ds):
                if len(ds) > len(best):
                    best = ds
            for v in o:
                walk(v, depth + 1)
    walk(root)
    if typed:
        t, lst = max(typed.items(), key=lambda kv: len(kv[1]))
        if len(lst) > len(best):
            best = lst
    if not best:
        return {"job_like_objects": 0}
    pick = lambda d, ks: next((d[k] for k in ks if d.get(k) not in (None, "", [], {})), None)
    jobs = [norm(pick(j, TITLE_KEYS), pick(j, DATE_KEYS), pick(j, LOC_KEYS), pick(j, SAL_KEYS),
                 str(pick(j, DESC_KEYS) or "") or None) for j in best]
    return {"job_like_objects": len(best), "keys": sorted(best[0].keys())[:60], "jobs": jobs}


def html_probe(base, path, robots_path=None, job_link_re=None, uas=("browser",)):
    out = {"robots": robots(base, robots_path or path)}
    attempts = []
    for which in uas:
        ua = BROWSER_UA if which == "browser" else BOT_UA
        url = base + path
        try:
            r = get(url, ua=ua, headers={"Accept": "text/html,application/xhtml+xml"})
        except Capped as e:
            attempts.append({"ua": which, "error": str(e)}); break
        a = {"ua": which, "status": r.status_code, "bytes": len(r.content), "final_url": str(r.url)[:120],
             "server": r.headers.get("server"), "challenge": bool(re.search(
                 r"captcha|datadome|cf-chl|challenge-platform|Just a moment|Access Denied|px-captcha", r.text[:20000], re.I))}
        if r.status_code == 200:
            a["has_next_data"] = "__NEXT_DATA__" in r.text
            nd = nextdata_jobs(r.text)
            if nd:
                out["jobs"] = nd.pop("jobs", None) or out.get("jobs")
                a["next_data"] = nd
            a["has_jsonld_jobposting"] = '"JobPosting"' in r.text
            if job_link_re:
                a["job_links"] = len(set(re.findall(job_link_re, r.text)))
        attempts.append(a)
        if r.status_code == 200 and not a["challenge"]:
            break
    out.update({"url": base + path, "attempts": attempts, "status": attempts[-1].get("status") if attempts else None})
    return out


def p_wellfound():
    return html_probe("https://wellfound.com", "/jobs", job_link_re=r'/jobs/\d+-[a-z0-9-]+', uas=("browser",))


def p_instahyre():
    out = {"robots": robots("https://www.instahyre.com", "/api/v1/job_search")}
    url = "https://www.instahyre.com/api/v1/job_search?company_size=0&isLandingPage=true&job_type=0&limit=20&offset=0"
    r = get(url, ua=BROWSER_UA, headers={"Accept": "application/json"})
    out.update({"url": url, "status": r.status_code, "ua": "browser", "body_head": r.text[:160]})
    if r.status_code == 200:
        try:
            d = r.json(); js = d.get("objects", [])
            out["jobs"] = [norm(j.get("candidate_title") or j.get("title"), j.get("created") or j.get("updated"),
                                j.get("locations"), None, j.get("keywords") and " ".join(j.get("keywords"))) for j in js]
            out["total"] = (d.get("meta") or {}).get("total_count")
            out["raw_keys"] = sorted(js[0].keys()) if js else []
        except Exception as e:
            out["parse_error"] = str(e)[:120]
    return out


def p_cutshort():
    o = html_probe("https://cutshort.io", "/jobs/product-manager-jobs", job_link_re=r'/job/[A-Za-z0-9-]+',
                   uas=("bot", "browser"))
    return o


def p_iimjobs():
    return html_probe("https://www.iimjobs.com", "/c/product-management-jobs", job_link_re=r'/j/[a-z0-9-]+-\d+',
                      uas=("browser",))


def p_hirist():
    return html_probe("https://www.hirist.tech", "/c/product-management-jobs", job_link_re=r'/j/[a-z0-9-]+-\d+',
                      uas=("browser",))


def p_indeed():
    out = html_probe("https://in.indeed.com", "/jobs?q=product+manager", robots_path="/jobs?q=product+manager",
                     uas=("browser",))
    try:
        r = get("https://in.indeed.com/rss?q=product+manager", ua=BROWSER_UA)
        out["rss"] = {"status": r.status_code, "items": r.text.count("<item>")}
    except Exception as e:
        out["rss"] = {"error": str(e)[:100]}
    return out


# Static metadata: auth, documented rate limits, ToS notes (sources cited in README)
META = {
 "Greenhouse": dict(kind="ATS API", auth="none", fn=p_greenhouse, rl="none documented; observed no limit headers",
     tos="Public Job Board API (documented for embedding a company's own board); fine for per-board fetch, link to absolute_url"),
 "Lever": dict(kind="ATS API", auth="none", fn=p_lever, rl="documented: postings API is public; Lever asks to cache, no hard number",
     tos="Public Postings API (docs github.com/lever/postings-api); link back to hostedUrl"),
 "Ashby": dict(kind="ATS API", auth="none", fn=p_ashby, rl="none documented",
     tos="Public Job Postings API (developers.ashbyhq.com) meant for custom career pages"),
 "Workable": dict(kind="ATS API", auth="none (widget/v3 public)", fn=p_workable, rl="observed 429 on bursts (community reports); keep ~1 rps",
     tos="Widget API is undocumented-public (used by embed widget); official API needs account token"),
 "SmartRecruiters": dict(kind="ATS API", auth="none", fn=p_smartrecruiters, rl="Posting API public; desc needs 1 detail call/job",
     tos="Public Posting API (developers.smartrecruiters.com) intended for career sites"),
 "Recruitee": dict(kind="ATS API", auth="none", fn=p_recruitee, rl="none documented",
     tos="Public Careers Site API (docs.recruitee.com/reference/offers)"),
 "Workday (cxs)": dict(kind="ATS JSON (undocumented)", auth="none", fn=p_workday, rl="undocumented; 20/page max; desc = 1 call/job",
     tos="Undocumented internal JSON behind public career sites; robots on *.myworkdayjobs.com allows /; grey area, be gentle"),
 "Adzuna": dict(kind="aggregator API", auth="app_id+app_key (free signup developer.adzuna.com)", fn=p_adzuna,
     rl="free tier: 25 req/min, 250/day, 1,000/week, 2,500/month (developer.adzuna.com)",
     tos="API ToS: attribution 'Jobs by Adzuna' + link required; links must go via Adzuna redirect_url"),
 "Jooble": dict(kind="aggregator API", auth="API key (free signup jooble.org/api/about)", fn=p_jooble,
     rl="key-based, ~500 req/key by default (raise on request)", tos="Partner API; must link to Jooble job URLs"),
 "Remotive": dict(kind="job board API", auth="none", fn=p_remotive, rl="docs: max ~4 req/day recommended (2/min hard); data delayed 24h",
     tos="Public API; must credit Remotive + link back; no reposting to Jooble/Google Jobs-like aggregators"),
 "Arbeitnow": dict(kind="job board API", auth="none", fn=p_arbeitnow, rl="none documented; paginated 100/page",
     tos="Free public API (arbeitnow.com/blog/job-board-api); link to job url"),
 "RemoteOK": dict(kind="job board API", auth="none", fn=p_remoteok, rl="none documented; feed updates ~hourly",
     tos="API legal notice: must link back to the job URL on Remote OK and mention Remote OK as source (no noindex)"),
 "Himalayas": dict(kind="job board API", auth="none", fn=p_himalayas, rl="max 20 jobs/request (docs); 429 if abused",
     tos="Public API (himalayas.app/api); attribution + link back required, no resale"),
 "The Muse": dict(kind="job board API", auth="none (key optional)", fn=p_muse, rl="docs: 500 req/hr without key, 3,600/hr with key",
     tos="Public API v2; ToS requires attribution/linking to The Muse"),
 "Jobicy": dict(kind="job board API", auth="none", fn=p_jobicy, rl="docs: poll at most ~1/hour; max 100 jobs/req (count)",
     tos="Public API; must link back to Jobicy + credit; no redistribution to other boards"),
 "USAJobs": dict(kind="gov API", auth="API key + email User-Agent (free signup developer.usajobs.gov)", fn=p_usajobs,
     rl="documented: 10,000 rows/query max; reasonable use", tos="US federal open data; free with key; US-only jobs"),
 "LinkedIn (guest)": dict(kind="scrape (HTML fragment)", auth="none (guest)", fn=p_linkedin,
     rl="aggressive anti-bot: 429/999 after short bursts; shared VM IP -> keep at near-zero volume",
     tos="User Agreement §8.2 prohibits scraping/automated access; robots.txt disallows non-whitelisted bots"),
 "Naukri": dict(kind="internal JSON API", auth="appid/systemid headers (+ anti-bot)", fn=p_naukri,
     rl="undocumented; Akamai bot manager", tos="ToS prohibits automated access/scraping of Naukri content"),
 "Wellfound": dict(kind="scrape", auth="login for full data", fn=p_wellfound, rl="DataDome/Cloudflare bot protection",
     tos="ToS prohibits scraping; bot-walled"),
 "Instahyre": dict(kind="internal JSON API", auth="none for listing (observed)", fn=p_instahyre, rl="undocumented",
     tos="ToS prohibits automated scraping; internal API not offered for reuse"),
 "Cutshort": dict(kind="scrape", auth="none for listing pages", fn=p_cutshort, rl="undocumented",
     tos="ToS restricts automated access / content reuse"),
 "iimjobs": dict(kind="scrape", auth="none for listing pages", fn=p_iimjobs, rl="undocumented",
     tos="ToS prohibits copying/scraping content (Info Edge group)"),
 "hirist": dict(kind="scrape", auth="none for listing pages", fn=p_hirist, rl="undocumented",
     tos="ToS prohibits copying/scraping content (Info Edge group)"),
 "Indeed": dict(kind="scrape/RSS", auth="n/a (Publisher API closed)", fn=p_indeed, rl="Cloudflare bot management",
     tos="ToS prohibits scraping; RSS feeds discontinued; Publisher API closed to new partners"),
}


def run_sources(only=None):
    names = [n for n in META if not only or any(o.lower() in n.lower() for o in only)]
    samples = HERE / "samples"; samples.mkdir(exist_ok=True)
    results = {}

    def one(name):
        m = META[name]
        t0 = time.time()
        try:
            o = m["fn"]()
        except Exception as e:
            o = {"status": None, "error": f"{type(e).__name__}: {str(e)[:200]}"}
        o["seconds"] = round(time.time() - t0, 1)
        return name, o

    with ThreadPoolExecutor(8) as ex:
        for name, o in ex.map(one, names):
            m = META[name]
            jobs = o.pop("jobs", None) or []
            cov = coverage(jobs)
            st = o.get("status")
            if jobs and st == 200:
                works = "yes"
            elif st == 200:
                works = "partial"
            else:
                works = "no"
            if name in ("Workday (cxs)",) and jobs:
                works = "yes"
            rec = {"source": name, "kind": m["kind"], "works": works, "http_status": st, "auth": m["auth"],
                   "jobs_per_request": len(jobs) or None, "total_reported": o.get("total"),
                   "fields": {"date": yn(cov.get("date")), "location": yn(cov.get("location")),
                              "salary": yn(cov.get("salary")), "desc": yn(cov.get("desc")),
                              "salary_in_desc_text": yn(cov.get("salary_in_desc"))},
                   "coverage_raw": cov, "rate_limit": m["rl"], "tos": m["tos"], "probe": o}
            results[name] = rec
            (samples / (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") + ".json")).write_text(
                json.dumps({"source": name, "probe": o, "sample_jobs": jobs[:2], "n_jobs": len(jobs)},
                           indent=1, default=str))
            print(f"{name:18} {works:7} {st} n={len(jobs):4} cov={cov} {o.get('seconds')}s", flush=True)
    path = HERE / "results.json"
    old = json.loads(path.read_text()) if (only and path.exists()) else {}
    old_sources = old.get("sources", {}) if isinstance(old, dict) else {}
    old_sources.update(results)
    path.write_text(json.dumps({"generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                "user_agent": BOT_UA, "sources": {k: old_sources[k] for k in META if k in old_sources},
                                "request_counts_per_host": dict(_host_count)}, indent=1, default=str))
    print("wrote", path)


# ---------------------------------------------------------------- Common Crawl seeding
CC = "https://index.commoncrawl.org"
CC_QUERIES = {  # ats -> list of (query params)
    "greenhouse": [{"url": "boards.greenhouse.io/*"}, {"url": "job-boards.greenhouse.io/*"}],
    "lever": [{"url": "jobs.lever.co/*"}],
    "ashby": [{"url": "jobs.ashbyhq.com/*"}],
    "workable": [{"url": "apply.workable.com/*"}],
    "workday": [{"url": "myworkdayjobs.com", "matchType": "domain"}],
}
CC_SURT = {  # ats -> SURT prefixes used for the cluster.idx (bulk) path
    "greenhouse": ["io,greenhouse,boards)/", "io,greenhouse,job-boards)/"],
    "lever": ["co,lever,jobs)/"],
    "ashby": ["com,ashbyhq,jobs)/"],
    "workable": ["com,workable,apply)/"],
    "workday": ["com,myworkdayjobs,"],
}
BAD = {"embed", "v1", "api", "j", "jobs", "static", "assets", "favicon.ico", "robots.txt", "sitemap.xml", "careers",
       "_next", "search", "login", "users", "auth", "oauth", "public", "cdn-cgi", "en", "error", "www", "", "boards",
       "include", "js", "css", "images", "sitemap", "unsubscribe"}


def cc_get(url, tries=3):
    for i in range(tries):
        try:
            r = get(url, timeout=90)  # CC index pages are slow; 20 s often times out
            if r.status_code == 200:
                return r
            if r.status_code == 404:
                return r
        except Exception:
            pass
        time.sleep(3 * (2 ** i))
    return None


def cc_cluster_blocks(cid, max_blocks):
    """Stream cluster.idx (~100 MB, CloudFront) and find the cdx blocks covering each ATS SURT prefix.
    cluster.idx line = '<surt> <ts>\t<cdx-file>\t<offset>\t<length>\t<seq>' for the FIRST key of each block."""
    url = f"https://data.commoncrawl.org/cc-index/collections/{cid}/indexes/cluster.idx"
    hits = {a: [] for a in CC_SURT}
    started, prev = set(), None
    with client.stream("GET", url, headers={"User-Agent": BOT_UA}, timeout=120) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            parts = line.split("\t")
            if len(parts) < 4:
                continue
            key = parts[0]
            for ats, pres in CC_SURT.items():
                for pre in pres:
                    if pre not in started and key >= pre:
                        started.add(pre)  # block before the first key >= prefix holds the prefix's first records
                        if prev is not None:
                            hits[ats].append(prev)
                    if key.startswith(pre):
                        hits[ats].append(parts)
            prev = parts
    out = {}
    for ats, blocks in hits.items():
        uniq = list({(b[1], b[2]): b for b in blocks}.values())
        if len(uniq) > max_blocks:  # spread evenly across the (alphabetical) slug range
            uniq = [uniq[int(i * len(uniq) / max_blocks)] for i in range(max_blocks)]
        out[ats] = {"total_blocks": len({(b[1], b[2]) for b in blocks}), "blocks": uniq}
    return out


def cc_block_urls(cid, block, prefixes):
    import gzip
    fname, off, length = block[1], int(block[2]), int(block[3])
    url = f"https://data.commoncrawl.org/cc-index/collections/{cid}/indexes/{fname}"
    r = get(url, headers={"Range": f"bytes={off}-{off + length - 1}"}, timeout=60)
    if r.status_code not in (200, 206):
        return None
    urls = []
    for ln in gzip.decompress(r.content).decode("utf-8", "ignore").splitlines():
        if any(ln.startswith(p) for p in prefixes):
            try:
                urls.append(json.loads(ln.split(" ", 2)[2])["url"])
            except Exception:
                pass
    return urls


def slug_of(ats, u):
    u = u.strip()
    if not u.startswith("http"):
        u = "https://" + u
    p = urlparse(u)
    host = p.netloc.lower().split(":")[0]
    parts = [x for x in p.path.split("/") if x]
    if ats == "workday":
        m = re.match(r"^([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com$", host)
        if not m or not parts:
            return None
        if re.fullmatch(r"[a-z]{2}(-[A-Za-z]{2})?", parts[0]) and len(parts) > 1:
            parts = parts[1:]
        site = parts[0]
        if site.lower() in BAD or site.startswith("wday") or "." in site:
            return None
        return f"{m.group(1)}.{m.group(2)}/{site}"
    if ats == "greenhouse" and parts[:1] == ["embed"]:
        f = parse_qs(p.query).get("for")
        return f[0].lower() if f else None
    if not parts:
        return None
    s = parts[0].lower()
    if s in BAD or "." in s or len(s) > 60 or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", s):
        return None
    return s


def validate(ats, slug):
    try:
        if ats == "greenhouse":
            r = get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
            js = r.json().get("jobs", []) if r.status_code == 200 else []
            locs = [(j.get("location") or {}).get("name") for j in js]
        elif ats == "lever":
            r = get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
            js = r.json() if r.status_code == 200 and isinstance(r.json(), list) else []
            locs = [j.get("country") or (j.get("categories") or {}).get("location") for j in js]
        elif ats == "ashby":
            r = get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
            js = r.json().get("jobs", []) if r.status_code == 200 else []
            locs = [j.get("location") for j in js]
        elif ats == "workable":
            r = get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
            js = r.json().get("jobs", []) if r.status_code == 200 else []
            locs = [j.get("country") for j in js]
        elif ats == "workday":
            host, site = slug.split("/", 1)
            tenant, wd = host.split(".")
            url = f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
            r = req("POST", url, json={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""},
                    headers={"Content-Type": "application/json"})
            d = r.json() if r.status_code == 200 else {}
            n = d.get("total") or 0
            locs = [j.get("locationsText") for j in d.get("jobPostings", [])]
            return {"slug": slug, "status": r.status_code, "jobs": n, "locs": locs[:20]}
        return {"slug": slug, "status": r.status_code, "jobs": len(js), "locs": [l for l in locs if l][:50]}
    except Exception as e:
        return {"slug": slug, "status": None, "jobs": 0, "error": str(e)[:100]}


def run_seed(pages_per_query=4, sample_n=15, seed=42, max_blocks=30, skip_index_api=False, only_ats=None):
    seeds_dir = HERE / "seeds"; seeds_dir.mkdir(exist_ok=True)
    r = cc_get(f"{CC}/collinfo.json")
    colls = r.json()
    cid = colls[0]["id"]
    print("newest crawl:", cid, flush=True)
    report = {"crawl_id": cid, "crawls_available": len(colls), "ats": {}}
    rnd = random.Random(seed)
    cluster = None
    for ats, queries in CC_QUERIES.items():
        if only_ats and ats not in only_ats:
            continue
        slugs, qinfo = set(), []
        for q in queries:
            qs = "&".join(f"{k}={v}" for k, v in q.items())
            np_r = cc_get(f"{CC}/{cid}-index?{qs}&output=json&showNumPages=true")
            npages = None
            if np_r is not None and np_r.status_code == 200:
                try:
                    npages = json.loads(np_r.text.strip().splitlines()[0]).get("pages")
                except Exception:
                    pass
            info = {"query": qs, "num_pages": npages, "pages_fetched": [], "records": 0}
            # pages are sorted by SURT urlkey (= alphabetical slug) -> spread samples across range
            if npages:
                pick = sorted(set(int(i * npages / pages_per_query) for i in range(pages_per_query)))
            else:
                pick = [0]
            if skip_index_api:
                pick = []
            for pg in pick:
                rr = cc_get(f"{CC}/{cid}-index?{qs}&output=json&fl=url&page={pg}")
                if rr is None or rr.status_code != 200:
                    info["pages_fetched"].append({"page": pg, "status": rr.status_code if rr is not None else "fail"})
                    continue
                lines = rr.text.strip().splitlines()
                info["records"] += len(lines)
                before = len(slugs)
                for ln in lines:
                    try:
                        s = slug_of(ats, json.loads(ln)["url"])
                    except Exception:
                        continue
                    if s:
                        slugs.add(s)
                info["pages_fetched"].append({"page": pg, "lines": len(lines), "new_slugs": len(slugs) - before})
                print(f"  {ats} {qs} page {pg}/{npages}: {len(lines)} lines, slugs so far {len(slugs)}", flush=True)
            qinfo.append(info)
        if not slugs:  # index API down (504s observed) -> bulk cluster.idx path
            if cluster is None:
                print("index API gave nothing; streaming cluster.idx ...", flush=True)
                cluster = cc_cluster_blocks(cid, max_blocks)
            cb = cluster[ats]
            binfo = {"path": "cluster.idx + byte-range cdx blocks", "total_blocks": cb["total_blocks"],
                     "blocks_fetched": 0, "records": 0, "approx_total_records": cb["total_blocks"] * 3000}
            for b in cb["blocks"]:
                urls = cc_block_urls(cid, b, CC_SURT[ats])
                if urls is None:
                    continue
                binfo["blocks_fetched"] += 1
                binfo["records"] += len(urls)
                for u in urls:
                    sl = slug_of(ats, u)
                    if sl:
                        slugs.add(sl)
            print(f"  {ats} cluster path: {binfo}, slugs {len(slugs)}", flush=True)
            qinfo.append(binfo)
        (seeds_dir / f"{ats}.txt").write_text("\n".join(sorted(slugs)) + "\n")
        sample = rnd.sample(sorted(slugs), min(sample_n, len(slugs)))
        report["ats"][ats] = {"queries": qinfo, "unique_slugs": len(slugs), "sample": sample}
    # validate samples in parallel (one thread per ATS; per-host 1 rps limiter inside req)
    def val_ats(ats):
        return ats, [validate(ats, s) for s in report["ats"][ats]["sample"]]
    with ThreadPoolExecutor(5) as ex:
        for ats, res in ex.map(val_ats, list(report["ats"])):
            live = [x for x in res if x["status"] == 200 and x["jobs"] >= 1]
            a = report["ats"][ats]
            a["validation"] = [{k: v for k, v in x.items() if k != "locs"} for x in res]
            a["hit_rate"] = round(len(live) / len(res), 3) if res else None
            a["avg_jobs_per_live_board"] = round(sum(x["jobs"] for x in live) / len(live), 1) if live else 0
            a["median_jobs_per_live_board"] = sorted(x["jobs"] for x in live)[len(live) // 2] if live else 0
            a["est_open_jobs_from_seed_list"] = int(a["unique_slugs"] * a["hit_rate"] * a["avg_jobs_per_live_board"]) if res else 0
            a["sample_locations"] = [l for x in live for l in (x.get("locs") or [])][:300]
            print(f"{ats}: slugs={a['unique_slugs']} hit={a['hit_rate']} avg={a['avg_jobs_per_live_board']} "
                  f"est={a['est_open_jobs_from_seed_list']}", flush=True)
    if only_ats and (HERE / "seeding.json").exists():  # merge partial re-run
        prev_rep = json.loads((HERE / "seeding.json").read_text())
        prev_rep["ats"].update(report["ats"])
        report["ats"] = {a: prev_rep["ats"][a] for a in CC_QUERIES if a in prev_rep["ats"]}
    for a in report["ats"].values():
        if a.get("hit_rate") is not None:
            a["est_open_jobs_median_based"] = int(a["unique_slugs"] * a["hit_rate"] * a["median_jobs_per_live_board"])
    (HERE / "seeding.json").write_text(json.dumps(report, indent=1))
    # also fold summary into results.json
    p = HERE / "results.json"
    d = json.loads(p.read_text()) if p.exists() else {}
    d["common_crawl_seeding"] = {k: (v if k != "ats" else {a: {kk: vv for kk, vv in x.items()
                                 if kk not in ("validation", "sample_locations", "queries")} for a, x in v.items()})
                                 for k, v in report.items()}
    p.write_text(json.dumps(d, indent=1, default=str))
    print("wrote seeds/*.txt, seeding.json")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["sources", "seed", "all"])
    ap.add_argument("--only", nargs="*", help="substring filter on source names (sources cmd)")
    ap.add_argument("--pages", type=int, default=6, help="CC index pages per query, spread across slug range")
    ap.add_argument("--sample", type=int, default=15)
    ap.add_argument("--max-blocks", type=int, default=30, help="max cdx blocks (~3000 captures each) per ATS")
    ap.add_argument("--ats", nargs="*", help="seed only these ATS (merges into seeding.json)")
    ap.add_argument("--skip-index-api", action="store_true", help="only use showNumPages from the index API, then bulk path")
    ap.add_argument("--reuse-robots", action="store_true", help="reuse robots.txt verdicts from results.json")
    a = ap.parse_args()
    if a.reuse_robots and (HERE / "results.json").exists():
        for rec in json.loads((HERE / "results.json").read_text()).get("sources", {}).values():
            rb, url = rec["probe"].get("robots"), rec["probe"].get("url") or ""
            if rb and url:
                ROBOTS_CACHE[f"{urlparse(url).scheme}://{urlparse(url).netloc}"] = rb
    if a.cmd in ("sources", "all"):
        run_sources(a.only)
    if a.cmd in ("seed", "all"):
        run_seed(a.pages, a.sample, max_blocks=a.max_blocks, skip_index_api=a.skip_index_api, only_ats=a.ats)
