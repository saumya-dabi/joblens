"""Turn a RawJob into a normalized Job. Deterministic, no network."""

from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from joblens.ingest.geo import parse_location
from joblens.ingest.models import Job, RawJob

_TAG = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"</?(p|div|br|li|ul|ol|h[1-6]|tr|section)[^>]*>", re.I)
_WS = re.compile(r"[ \t\r\f\v]+")
_TRACKING = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "gh_src",
    "source",
    "ref",
    "lever-source",
}


def clean_text(s: str | None) -> str:
    if not s:
        return ""
    s = html.unescape(html.unescape(s)) if "&lt;" in s else html.unescape(s)
    s = _BLOCK.sub("\n", s)
    s = _TAG.sub(" ", s)
    s = unicodedata.normalize("NFKC", s)
    lines = [_WS.sub(" ", ln).strip() for ln in s.split("\n")]
    out, blank = [], False
    for ln in lines:
        if not ln:
            if not blank and out:
                out.append("")
            blank = True
            continue
        out.append(ln)
        blank = False
    return "\n".join(out).strip()


def canonical_url(url: str | None) -> str | None:
    if not url:
        return None
    p = urlparse(url.strip())
    if not p.scheme or not p.netloc:
        return None
    q = [(k, v) for k, v in parse_qsl(p.query) if k.lower() not in _TRACKING]
    path = p.path.rstrip("/") or "/"
    return urlunparse(("https", p.netloc.lower().removeprefix("www."), path, "", urlencode(q), ""))


def norm_key(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(inc|llc|ltd|limited|gmbh|pvt|private|corp|corporation|co|plc|sa|ag|bv)\b\.?", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def fingerprint(company: str, title: str, city: str | None, country: str | None, workplace: str) -> str:
    loc = "remote" if workplace == "remote" else f"{norm_key(city)}|{(country or '').lower()}"
    key = f"{norm_key(company)}|{norm_key(title)}|{loc}"
    return hashlib.sha1(key.encode(), usedforsecurity=False).hexdigest()  # a dedupe key, not a security hash


_EMP = [
    ("internship", re.compile(r"intern|trainee|apprentice|praktikum|werkstudent", re.I)),
    (
        "contract",
        re.compile(r"contract|freelance|contractor|consultant \(contract\)|fixed[- ]term|temporary", re.I),
    ),
    ("part_time", re.compile(r"part[- ]?time|teilzeit", re.I)),
    ("full_time", re.compile(r"full[- ]?time|permanent|vollzeit|regular|cdi", re.I)),
]


def employment_type(raw: str | None, title: str) -> str:
    for value, rx in _EMP:
        if raw and rx.search(raw):
            return value
    if re.search(r"\bintern(ship)?\b|praktikant|werkstudent", title, re.I):
        return "internship"
    if re.search(r"\bcontract(or)?\b|\bfreelance", title, re.I):
        return "contract"
    if re.search(r"\bpart[- ]?time\b", title, re.I):
        return "part_time"
    return "full_time" if raw is None else "unknown"


_SEN = [
    ("intern", re.compile(r"\bintern(ship)?\b|\btrainee\b|\bapprentice", re.I)),
    (
        "executive",
        re.compile(r"\b(chief|c[etofp]o|vp|vice president|svp|evp|head of|director|general manager)\b", re.I),
    ),
    ("lead", re.compile(r"\b(lead|principal|staff|architect|manager,? (engineering|product))\b", re.I)),
    ("senior", re.compile(r"\b(senior|sr\.?|snr|iii|iv)\b", re.I)),
    ("junior", re.compile(r"\b(junior|jr\.?|entry[- ]level|graduate|associate|new grad|i)\b", re.I)),
]


def seniority(title: str, raw: str | None = None) -> str:
    text = f"{raw or ''} {title}"
    for value, rx in _SEN:
        if rx.search(text):
            return value
    return "mid"


_WORKPLACE = [
    ("hybrid", re.compile(r"hybrid", re.I)),
    ("remote", re.compile(r"remote|anywhere|work from home|wfh|telecommute|distributed", re.I)),
    ("onsite", re.compile(r"on[- ]?site|in[- ]office|office[- ]based", re.I)),
]


def workplace(raw: str | None, location: str | None, title: str) -> str:
    for text in (raw, location, title):
        if not text:
            continue
        for value, rx in _WORKPLACE:
            if rx.search(text):
                return value
    return "onsite" if location else "unknown"


_SAL = re.compile(
    r"(?P<cur>[$€£₹]|usd|eur|gbp|inr|cad|aud)?\s?(?P<a>\d[\d,.]*)\s?(?P<ak>k)?\s*(?:-|–|to)\s*"
    r"(?P<cur2>[$€£₹]|usd|eur|gbp|inr|cad|aud)?\s?(?P<b>\d[\d,.]*)\s?(?P<bk>k)?",
    re.I,
)
_CUR = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR"}


def parse_salary(text: str | None) -> tuple[float | None, float | None, str | None, str | None]:
    if not text:
        return None, None, None, None
    m = _SAL.search(text)
    if not m or not (m.group("cur") or m.group("cur2")):
        return None, None, None, None

    def num(v: str, k: str | None) -> float:
        v = v.replace(",", "")
        f = float(v) if v.count(".") <= 1 else float(v.replace(".", ""))
        return f * 1000 if k else f

    lo, hi = num(m.group("a"), m.group("ak")), num(m.group("b"), m.group("bk") or m.group("ak"))
    cur_raw = (m.group("cur") or m.group("cur2")).lower()
    cur = _CUR.get(cur_raw, cur_raw.upper())
    tail = text[m.end() : m.end() + 30].lower()
    period = "hour" if re.search(r"hour|/hr|/h\b", tail) else "month" if "month" in tail else "year"
    if hi < lo:
        lo, hi = hi, lo
    return lo, hi, cur, period


def iso_utc(value) -> str | None:
    """Accept ISO strings, epoch seconds or milliseconds; return 'YYYY-MM-DDTHH:MM:SSZ'."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, int | float) or (isinstance(value, str) and value.isdigit()):
            v = float(value)
            if v > 1e11:
                v /= 1000.0
            dt = datetime.fromtimestamp(v, tz=UTC)
        else:
            s = str(value).strip().replace("Z", "+00:00")
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OSError, OverflowError):
        return None


def normalize(raw: RawJob) -> Job:
    title = clean_text(raw.title).replace("\n", " ")
    company = clean_text(raw.company_name).replace("\n", " ")
    loc = parse_location(raw.location_raw, city=raw.city, region=raw.region, country=raw.country)
    wp = workplace(raw.workplace_raw, raw.location_raw, title)
    if loc.remote and wp in ("unknown", "onsite"):
        wp = "remote"
    desc = clean_text(raw.description_html)
    smin, smax, scur, sper = raw.salary_min, raw.salary_max, raw.salary_currency, raw.salary_period
    if smin is None and smax is None:
        smin, smax, scur, sper = parse_salary(raw.salary_raw)
    apply_url = raw.apply_url or raw.source_url
    return Job(
        source_id=raw.source_id,
        external_id=str(raw.external_id),
        title=title,
        company_name=company,
        location_raw=raw.location_raw,
        city=loc.city,
        region=loc.region,
        country_code=loc.country_code,
        workplace=wp,
        employment_type=employment_type(raw.employment_type_raw, title),
        seniority=seniority(title, raw.seniority_raw),
        salary_min=smin,
        salary_max=smax,
        salary_currency=(scur or None) and scur.upper(),
        salary_period=sper,
        description_text=desc,
        apply_url=apply_url,
        source_url=raw.source_url,
        canonical_url=canonical_url(raw.source_url or raw.apply_url),
        posted_at=iso_utc(raw.posted_at),
        applicant_count=raw.applicant_count,
        company_ats=raw.company_ats,
        company_ats_slug=raw.company_ats_slug,
        raw=raw.extra,
    )
