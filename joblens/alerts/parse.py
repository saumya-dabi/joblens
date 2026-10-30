"""Job-alert email parser (P6, DR-001 B2). Deterministic: no LLM, no network.

    parse_alert_email(raw: bytes | str) -> AlertParse(platform: str | None, jobs: list[RawJob])

`raw` is a whole RFC 822 message (an .eml file or Gmail's `format=raw`), or pasted email text/HTML without
headers. MIME multipart, quoted-printable, base64 and charsets are decoded by the stdlib email package.

How it works
1. Platform: the From address domain, else the domain most job links point to (forwarded or pasted emails).
2. Every link is unwrapped (tracking redirects that carry the target in a query parameter: url=, u=, q=, dest=,
   ...; up to 4 levels; Proofpoint URL Defense v2/v3) and matched against the platform's job-URL pattern. Only
   links that match a pattern with a job id count as jobs, so unsubscribe / "see all jobs" / settings links can
   never become jobs.
3. HTML: links are grouped by job id; each job's card is the largest element around its links that holds no other
   job's link. The card's text lines are classified (salary, posted, experience, noise such as "Easy Apply" or
   ratings) and the rest are assigned in the sender's field order (title, company, location).
4. Text parts (used when there is no HTML or the HTML gave nothing): the lines before each job URL are the card;
   `>` quote markers of replies/inline forwards are dropped.

Each RawJob carries external_id "<platform>:<job id>", apply_url/source_url = the clean canonical job URL,
salary_raw and extra["posted_text"] when shown, and posted_at when the posted text is relative ("3 days ago") and
the email has a Date header. Jobs are de-duplicated by job id. A job with no company keeps company_name "".
"""

from __future__ import annotations

import base64
import email
import email.policy
import html as html_mod
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qsl, unquote, urlparse

from joblens.ingest.geo import parse_location
from joblens.ingest.models import RawJob

# ---------------------------------------------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class AlertParse:
    platform: str | None
    jobs: list[RawJob] = field(default_factory=list)


PLATFORMS = (
    "linkedin",
    "naukri",
    "indeed",
    "glassdoor",
    "wellfound",
    "instahyre",
    "foundit",
    "iimjobs",
    "hirist",
    "cutshort",
)

# sender / link domain -> platform
_DOMAINS: tuple[tuple[str, str], ...] = (
    ("linkedin.com", "linkedin"),
    ("naukri.com", "naukri"),
    ("naukrimail.com", "naukri"),
    ("indeed.com", "indeed"),
    ("indeedemail.com", "indeed"),
    ("indeed.co.in", "indeed"),
    ("indeed.co.uk", "indeed"),
    ("glassdoor.com", "glassdoor"),
    ("glassdoor.co.in", "glassdoor"),
    ("glassdoor.co.uk", "glassdoor"),
    ("wellfound.com", "wellfound"),
    ("angel.co", "wellfound"),
    ("angellist.com", "wellfound"),
    ("instahyre.com", "instahyre"),
    ("foundit.in", "foundit"),
    ("foundit.com", "foundit"),
    ("monsterindia.com", "foundit"),
    ("iimjobs.com", "iimjobs"),
    ("hirist.tech", "hirist"),
    ("hirist.com", "hirist"),
    ("cutshort.io", "cutshort"),
)


def platform_for_host(host: str | None) -> str | None:
    h = (host or "").lower().split(":", 1)[0].rstrip(".")
    for dom, plat in _DOMAINS:
        if h == dom or h.endswith("." + dom):
            return plat
    return None


# ---------------------------------------------------------------------------------------------------------------
# Job URLs: pattern -> (job id, canonical URL)
# ---------------------------------------------------------------------------------------------------------------

_ID_PARAMS = {
    "linkedin": ("currentJobId",),
    "indeed": ("jk", "vjk"),
    "glassdoor": ("jl", "jobListingId"),
    "foundit": ("jobId", "id"),
}


def _q(url: str) -> dict[str, str]:
    return {k: v for k, v in parse_qsl(urlparse(url).query, keep_blank_values=True)}


def job_ref(url: str, platform: str | None = None) -> tuple[str, str, str] | None:
    """(platform, job id, canonical URL) when `url` (already unwrapped) is a platform job page, else None."""
    try:
        p = urlparse(url)
    except ValueError:
        return None
    if p.scheme not in ("http", "https"):
        return None
    host = p.netloc.lower().split(":", 1)[0]
    plat = platform_for_host(host)
    if plat is None:
        return None
    path = unquote(p.path)
    q = _q(url)
    if plat == "linkedin":
        m = re.search(r"/jobs/view/(?:[^/]*?-)?(\d{6,})", path)
        jid = m.group(1) if m else q.get("currentJobId") if path.startswith("/jobs") else None
        if jid and jid.isdigit():
            return plat, jid, f"https://www.linkedin.com/jobs/view/{jid}/"
        return None
    if plat == "naukri":
        m = re.search(r"/job-listings-([a-z0-9-]+?)-(\d{9,})/?$", path, re.I)
        if m:
            return plat, m.group(2), f"https://www.naukri.com/job-listings-{m.group(1).lower()}-{m.group(2)}"
        return None
    if plat == "indeed":
        jk = q.get("jk") or q.get("vjk")
        if (
            jk
            and re.fullmatch(r"[0-9a-f]{12,20}", jk)
            and re.search(r"/(viewjob|rc/clk|pagead/clk|m/viewjob|job)", path + "/")
        ):
            base = (
                host
                if host.endswith("indeed.com") or ".indeed." in host or host.startswith("indeed.")
                else "www.indeed.com"
            )
            if base.startswith(("cts.", "engage.", "click.", "email.")):
                base = "www.indeed.com"
            return plat, jk, f"https://{base}/viewjob?jk={jk}"
        return None
    if plat == "glassdoor":
        jl = q.get("jl") or q.get("jobListingId")
        if not jl:
            m = re.search(r"_IL\.\d+,\d+_[A-Z]+\d+_KO\d+,\d+_KE\d+,\d+\.htm", path)
            m2 = re.search(r"-JV_.*?_KE\d+,\d+\.htm", path)
            jl = None if not (m or m2) else q.get("jl")
        if jl and jl.isdigit():
            base = host if host.startswith("www.glassdoor.") else "www.glassdoor.com"
            return plat, jl, f"https://{base}/job-listing/j?jl={jl}"
        return None
    if plat == "wellfound":
        m = re.search(r"/jobs/(\d{4,})(-[a-z0-9-]+)?", path, re.I)
        if m:
            return plat, m.group(1), f"https://wellfound.com/jobs/{m.group(1)}{(m.group(2) or '').lower()}"
        return None
    if plat == "instahyre":
        m = re.search(r"/job-(\d{3,})-([a-z0-9-]+?)/?$", path, re.I)
        if m:
            return plat, m.group(1), f"https://www.instahyre.com/job-{m.group(1)}-{m.group(2).lower()}/"
        return None
    if plat == "foundit":
        m = re.search(r"/job/([a-z0-9-]+?)-(\d{6,})/?$", path, re.I)
        if m:
            return plat, m.group(2), f"https://www.foundit.in/job/{m.group(1).lower()}-{m.group(2)}"
        jid = q.get("jobId") or (q.get("id") if "job-details" in path else None)
        if jid and jid.isdigit():
            return plat, jid, f"https://www.foundit.in/job/{jid}"
        return None
    if plat in ("iimjobs", "hirist"):
        m = re.search(r"/j/([a-z0-9-]+?)-(\d{5,})\.html", path, re.I)
        if m:
            host_c = "www.iimjobs.com" if plat == "iimjobs" else "www.hirist.tech"
            return plat, m.group(2), f"https://{host_c}/j/{m.group(1).lower()}-{m.group(2)}.html"
        return None
    if plat == "cutshort":
        m = re.search(r"^/job/([A-Za-z0-9-]+?)-([A-Za-z0-9]{6,})/?$", path)
        if m:
            return plat, m.group(2), f"https://cutshort.io/job/{m.group(1)}-{m.group(2)}"
        return None
    return None


_REDIRECT_PARAMS = (
    "url",
    "u",
    "q",
    "target",
    "dest",
    "destination",
    "redirect",
    "redirect_url",
    "redirectUrl",
    "rurl",
    "link",
    "r",
    "to",
    "goto",
    "next",
)


_URLDEFENSE_V3 = re.compile(r"^https?://urldefense(?:\.proofpoint)?\.com/v3/__(?P<u>.+?)__;", re.I)
_URLDEFENSE_V2 = re.compile(r"^https?://urldefense\.proofpoint\.com/v2/url\?", re.I)


def _unwrap_urldefense(url: str) -> str | None:
    """Proofpoint URL Defense rewrites links in corporate mail (no query-parameter target): v3 keeps the URL
    between `__` markers; v2 carries it in `u=` with `-XX` hex escapes and `_` for `/`."""
    m = _URLDEFENSE_V3.match(url)
    if m:
        return m.group("u")
    if _URLDEFENSE_V2.match(url):
        u = dict(parse_qsl(urlparse(url).query)).get("u")
        if u:
            u = u.replace("_", "/")
            return re.sub(r"-([0-9A-F]{2})", lambda x: chr(int(x.group(1), 16)), u)
    return None


_B64 = re.compile(r"[A-Za-z0-9+/_-]{16,}={0,2}")


def _param_url(v: str) -> str | None:
    """The absolute URL a query-parameter value carries: plain, (doubly) percent-encoded or base64 (standard or
    URL-safe alphabet, padding optional), else None."""
    v = (v or "").strip()
    for _ in range(2):  # doubly encoded targets
        if v.lower().startswith(("http%3a", "https%3a")):
            v = unquote(v)
    if v.lower().startswith(("http://", "https://")):
        return v
    b = v.replace(" ", "+")  # parse_qsl turns an unescaped base64 '+' into a space
    if _B64.fullmatch(b):
        b = b.rstrip("=").replace("-", "+").replace("_", "/")
        try:
            s = base64.b64decode(b + "=" * (-len(b) % 4), validate=True).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return None
        if s.lower().startswith(("http://", "https://")) and not re.search(r"[\s\x00-\x1f]", s):
            return s
    return None


def unwrap_url(url: str, depth: int = 4) -> str:
    """Follow tracking redirects that carry the target URL in a query parameter (no network).

    The usual parameter names (url=, u=, redirect=, ...) are tried first; failing those, any parameter whose value is
    an absolute URL (plain, percent-encoded or base64) is the target, unless the link already is a job page (job
    pages may carry unrelated URLs in tracking parameters)."""
    url = html_mod.unescape((url or "").strip())
    for _ in range(depth):
        pd = _unwrap_urldefense(url)
        if pd and pd.lower().startswith(("http://", "https://")):
            url = pd
            continue
        try:
            q = parse_qsl(urlparse(url).query, keep_blank_values=True)
        except ValueError:
            return url
        target = None
        params = dict(q)
        for name in _REDIRECT_PARAMS:
            target = _param_url(params.get(name) or "")
            if target:
                break
        if target is None and job_ref(url) is None:
            target = next((t for _, v in q if (t := _param_url(v))), None)
        if target is None or target == url:
            return url
        url = target
    return url


# ---------------------------------------------------------------------------------------------------------------
# A tiny HTML tree (stdlib only)
# ---------------------------------------------------------------------------------------------------------------

_VOID = {"br", "img", "hr", "meta", "link", "input", "area", "base", "col", "wbr", "source"}
_BLOCK = {
    "address",
    "article",
    "blockquote",
    "br",
    "center",
    "dd",
    "div",
    "dl",
    "dt",
    "footer",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "ol",
    "p",
    "section",
    "table",
    "tbody",
    "td",
    "th",
    "thead",
    "tr",
    "ul",
}
_SKIP = {"script", "style", "head", "title", "noscript"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent", "jobs")

    def __init__(self, tag: str, attrs: dict[str, str], parent: Node | None):
        self.tag = tag
        self.attrs = attrs
        self.children: list[Node | str] = []
        self.parent = parent
        self.jobs: set[str] = set()

    def lines(self) -> list[str]:
        out: list[str] = []
        buf: list[str] = []

        def flush() -> None:
            s = re.sub(r"\s+", " ", "".join(buf)).strip()
            if s:
                out.append(s)
            buf.clear()

        def walk(n: Node) -> None:
            if n.tag in _SKIP:
                return
            if self._hidden(n):
                return
            block = n.tag in _BLOCK
            if block:
                flush()
            for c in n.children:
                if isinstance(c, str):
                    buf.append(c)
                else:
                    walk(c)
            if block:
                flush()

        walk(self)
        flush()
        return out

    def text(self) -> str:
        return " ".join(self.lines())

    @staticmethod
    def _hidden(n: Node) -> bool:
        style = (n.attrs.get("style") or "").replace(" ", "").lower()
        return "display:none" in style or "max-height:0" in style and "overflow:hidden" in style

    def iter(self):
        stack: list[Node] = [self]
        while stack:
            n = stack.pop()
            yield n
            stack.extend(c for c in reversed(n.children) if isinstance(c, Node))


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {}, None)
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        node = Node(tag, {k.lower(): (v or "") for k, v in attrs}, self.cur)
        self.cur.children.append(node)
        if tag not in _VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        self.cur.children.append(Node(tag, {k.lower(): (v or "") for k, v in attrs}, self.cur))

    def handle_endtag(self, tag):
        tag = tag.lower()
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse_html(doc: str) -> Node:
    b = _TreeBuilder()
    try:
        b.feed(doc)
        b.close()
    except Exception:  # malformed markup: keep what was built
        pass
    return b.root


# ---------------------------------------------------------------------------------------------------------------
# Line classification
# ---------------------------------------------------------------------------------------------------------------

_BUTTON = re.compile(
    r"^(easy apply|easily apply|apply( now| on company site)?|quick apply|view( job| details| and apply)?|"
    r"see (job|details)|know more|more details|apply here|1-click apply|view job details|view & apply)\W*$",
    re.I,
)
_NAV = re.compile(
    r"unsubscribe|see all|view all|show all|more jobs|similar jobs|manage (alerts?|settings|preferences)|"
    r"settings|preferences|privacy|help cent|terms|search for more|jobs you may be interested|job alert|"
    r"recommended for you|download (the )?app|update your|edit alert|why am i seeing|stop receiving",
    re.I,
)
_SALARY = re.compile(
    r"(₹|\$|€|£|\bINR\b|\bUSD\b|\bEUR\b|\bGBP\b|\blpa\b|\blacs?\b|\blakhs?\b|\bcrores?\b|\bctc\b|"
    r"/\s*(yr|year|mo|month|hr|hour)\b|\bper (year|annum|month|hour)\b|\bp\.?a\.?\b|salary|est\.)",
    re.I,
)
_SALARY_NUM = re.compile(r"\d")
_POSTED = re.compile(
    r"(\bago\b|\bjust (posted|now)\b|\bposted\b|\btoday\b|\byesterday\b|^\d+\s*[hdwm]\+?$|^\d+d\+$|^new$|\bhours?\b|"
    r"\b(\d+|a|an|one)\s+(minute|hour|day|week|month)s?\b)",
    re.I,
)
_EXPERIENCE = re.compile(
    r"^\(?\d+\s*(-|–|to)\s*\d+\s*(yrs?|years?)\)?$|^\d+\+?\s*(yrs?|years?)( exp.*)?$", re.I
)
_NOISE = re.compile(
    r"^(promoted|actively recruiting|actively hiring|be an early applicant|early applicant|top applicant|"
    r"responsive employer|hiring multiple candidates|urgently hiring|new|featured|sponsored|verified|"
    r"\d+ (connections?|alumni|school alumni|company alumni)( work(s)? here)?|"
    r"\d+(\.\d)?\s*★?|★+|\d+(\.\d)?\s*★\s*(\|\s*)?[\d,]+\s*reviews?|[\d,]+\s*reviews?|\(\s*[\d,]+\s*reviews?\s*\)|"
    r"\d+ applicants?|over \d+ applicants|responds within .*|you('re| are) a top applicant.*|"
    r"(employer |recruiter )?active (today|just now|\d+\+? (hours?|days?|weeks?) ago)|"
    r"in your network|\d+ benefits?|logo|company logo|not disclosed|not specified|confidential|salary not disclosed|"
    r"•|·|\||-)$",
    re.I,
)
_RATING_SUFFIX = re.compile(r"\s+\d(\.\d)?\s*★?\s*$")
_RATED = re.compile(r"^(?P<name>.*?\S)\s+\d(\.\d)?\s*★\s*$")
# senders whose cards put the company line above the title (used when no link text gives the title)
_COMPANY_FIRST = frozenset({"glassdoor"})


def _is_noise(line: str) -> bool:
    s = line.strip(" \u00a0\u200b\u200c\u200d\ufeff")
    return not s or bool(_NOISE.match(s)) or bool(_BUTTON.match(s))


def _is_salary(line: str) -> bool:
    return bool(_SALARY.search(line) and _SALARY_NUM.search(line)) and len(line) <= 80


def _is_posted(line: str) -> bool:
    return bool(_POSTED.search(line)) and len(line) <= 40


def _is_experience(line: str) -> bool:
    return bool(_EXPERIENCE.match(line.strip()))


_REL = re.compile(r"(\d+|a|an|one)\+?\s*(minute|min|hour|hr|day|week|month)s?\b|^(\d+)\s*([hdwm])\+?$", re.I)


def posted_to_iso(text: str | None, sent: datetime | None) -> str | None:
    if not text or sent is None:
        return None
    t = text.strip().lower()
    if "just" in t or "today" in t or t == "new":
        delta = timedelta(0)
    elif "yesterday" in t:
        delta = timedelta(days=1)
    else:
        m = _REL.search(t)
        if not m:
            return None
        if m.group(1):
            n = 1 if m.group(1) in ("a", "an", "one") else int(m.group(1))
            unit = m.group(2)[0]
            if m.group(2).startswith("mi"):
                unit = "n"
        else:
            n, unit = int(m.group(3)), m.group(4)
        delta = {
            "n": timedelta(minutes=n),
            "h": timedelta(hours=n),
            "d": timedelta(days=n),
            "w": timedelta(weeks=n),
            "m": timedelta(days=30 * n),
        }[unit]
    return (sent - delta).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class _Card:
    jid: str
    url: str
    title: str | None
    lines: list[str]


_SEPS = (" · ", " • ", " | ", " — ", " – ", " - ")
_EMPLOYMENT = re.compile(
    r"^(full[- ]?time|part[- ]?time|contract(or)?|internship|temporary|freelance|permanent|regular)$", re.I
)
_PLACE_WORD = re.compile(r"\b(remote|hybrid|on[- ]?site|work from home|wfh|anywhere)\b", re.I)


def looks_like_location(s: str | None) -> bool:
    if not s or len(s) > 80 or s.endswith("."):
        return False
    if _PLACE_WORD.search(s):
        return True
    if len(s.split()) > 4 and "," not in s and "/" not in s:
        return False  # a sentence or a tagline, not a place
    loc = parse_location(s)
    if loc.remote or loc.region:
        return True
    if loc.country_code and loc.city and loc.city.lower() == s.strip().lower():
        return True  # city-states: "Singapore"
    return bool(loc.country_code and not loc.city)


def _split_company_location(line: str) -> tuple[str, str] | None:
    """'Company · Location' (LinkedIn and others) when the right half is a place."""
    for sep in _SEPS:
        if sep in line:
            a, b = line.split(sep, 1)
            a, b = a.strip(), b.strip()
            if a and looks_like_location(b) and not looks_like_location(a):
                return a, b
    return None


def _clean_company(s: str) -> str:
    s = _RATING_SUFFIX.sub("", s).strip()
    s = re.sub(r"^(company|at)\s*:\s*", "", s, flags=re.I)
    s = re.sub(r"^(?:at\s+|@\s*)(?=\S)", "", s)  # "at Acme" / "@ Acme" under the title (lower-case 'at' only)
    return s.strip(" -–|·•")


def _clean_location(s: str) -> str:
    s = re.sub(r"^(location|loc|📍)\s*:?\s*", "", s, flags=re.I)
    for sep in (" · ", " • ", " | "):
        if sep in s:
            parts = [p.strip() for p in s.split(sep)]
            s = sep.join(p for p in parts if p and not _EMPLOYMENT.match(p))
    return s.strip(" -–|·•")


_IIM_TITLE = re.compile(
    r"^(?P<company>.+?)\s+-\s+(?P<title>.+?)(\s*\((?P<exp>\d+\s*-\s*\d+\s*yrs?)\))?$", re.I
)


def _classified(piece: str) -> bool:
    return _is_experience(piece) or _is_salary(piece) or _is_posted(piece) or bool(_EMPLOYMENT.match(piece))


def _meta(piece: str) -> bool:
    """Experience / posted / employment type: pieces that never belong inside a salary text."""
    return _is_experience(piece) or _is_posted(piece) or bool(_EMPLOYMENT.match(piece))


def _explode(lines: list[str]) -> list[str]:
    """Split meta rows such as '2-5 Yrs | Mumbai', 'Remote (India) • Full-time' or '5-9 Yrs | 20-32 Lacs | Pune' into
    their pieces when a piece is experience / salary / posted / employment type. Salary lines whose other pieces are
    not such meta ('$40k – $60k • 0.1% equity') stay whole."""
    out: list[str] = []
    for ln in lines:
        parts = [p.strip() for p in re.split(r"\s+[|•·]\s+|\s*\u00a0\|\u00a0\s*", ln) if p.strip()]
        if len(parts) > 1 and (
            any(_meta(p) for p in parts) or not _is_salary(ln) and any(_classified(p) for p in parts)
        ):
            out.extend(p for p in parts if not _EMPLOYMENT.match(p))
        else:
            out.append(ln)
    return out


def _build_job(platform: str, card: _Card, sent: datetime | None) -> RawJob | None:
    title = re.sub(r"\s+", " ", card.title or "").strip()
    lines = [ln for ln in card.lines if not _is_noise(ln)]
    # Title: the link text, else the first non-classified line.
    if title:
        tl = title.lower()
        for i, ln in enumerate(lines):
            if ln.lower() == tl or (ln.lower().startswith(tl) and len(ln) - len(tl) <= 3):
                lines = lines[:i] + lines[i + 1 :]
                break
    salary = posted = experience = None
    info: list[str] = []
    for ln in _explode(lines):
        if _is_noise(ln) or _NAV.search(ln) and len(ln) < 60:
            continue
        if salary is None and _is_salary(ln):
            salary = ln
        elif experience is None and _is_experience(ln):
            experience = ln
        elif posted is None and _is_posted(ln):
            posted = (
                re.sub(r"^posted\s*(on)?\s*:?\s*", "", ln, flags=re.I)
                if ln.lower().startswith("posted")
                else ln
            )
        else:
            info.append(ln)
    company = location = None
    # A line that ends in a star rating ("Acme Corp 4.2 ★") is the company line, wherever it sits in the card.
    for i, ln in enumerate(info[:4]):
        if (m := _RATED.match(ln)) and not _is_salary(ln):
            company = m.group("name")
            info = info[:i] + info[i + 1 :]
            break
    if not title:
        if not info:
            return None
        if company is None and platform in _COMPANY_FIRST and len(info) >= 2:
            company = info.pop(0)  # e.g. Glassdoor: the company sits above the title
        title = info.pop(0)
    if _BUTTON.match(title) or (_NAV.search(title) and len(title) < 60):
        return None
    if company is None and platform in ("iimjobs", "hirist") and (m := _IIM_TITLE.match(title)):
        # iimjobs/hirist titles carry the company and experience: "Company - Title (8-12 yrs)"
        company, title = m.group("company"), m.group("title")
        experience = experience or m.group("exp")
    if company is None:
        for i, ln in enumerate(info[:3]):
            parts = _split_company_location(ln)
            if parts:
                company, location = parts
                info = info[:i] + info[i + 1 :]
                break
    rest = [ln for ln in info if len(ln) <= 90]
    if company is None and rest:
        company = rest.pop(0)
    if location is None and rest:
        location = next((ln for ln in rest if looks_like_location(_clean_location(ln))), None)
        if location is None and len(rest[0]) <= 50 and not re.search(r"[.!?]$", rest[0]):
            location = rest[0]
    company = _clean_company(company or "")
    location = _clean_location(location) if location else None
    if company and title.lower().endswith(f" at {company.lower()}"):
        title = title[: -(len(company) + 4)].strip()
    extra: dict = {"platform": platform}
    if posted:
        extra["posted_text"] = posted
    if experience:
        extra["experience_text"] = experience
    return RawJob(
        source_id=f"alert_{platform}",
        external_id=f"{platform}:{card.jid}",
        title=title,
        company_name=company,
        location_raw=location or None,
        apply_url=card.url,
        source_url=card.url,
        posted_at=posted_to_iso(posted, sent),
        salary_raw=salary,
        extra=extra,
    )


# ---------------------------------------------------------------------------------------------------------------
# HTML and text strategies
# ---------------------------------------------------------------------------------------------------------------


def _cards_from_html(doc: str, platform: str | None) -> tuple[str | None, list[_Card]]:
    root = parse_html(doc)
    anchors: list[tuple[Node, tuple[str, str, str]]] = []
    for n in root.iter():
        if n.tag != "a" or not n.attrs.get("href"):
            continue
        ref = job_ref(unwrap_url(n.attrs["href"]))
        if ref is None or (platform and ref[0] != platform):
            continue
        anchors.append((n, ref))
    if not anchors:
        return platform, []
    if platform is None:
        platform = Counter(r[0] for _, r in anchors).most_common(1)[0][0]
        anchors = [(n, r) for n, r in anchors if r[0] == platform]
    # mark every ancestor with the job ids below it
    for n, ref in anchors:
        p: Node | None = n
        while p is not None:
            p.jobs.add(ref[1])
            p = p.parent
    groups: dict[str, list[tuple[Node, str]]] = {}
    for n, ref in anchors:
        groups.setdefault(ref[1], []).append((n, ref[2]))
    cards: list[_Card] = []
    for jid, items in groups.items():
        first = items[0][0]
        container = first
        while (
            container.parent is not None
            and container.parent.jobs <= {jid}
            and container.parent.tag != "#root"
        ):
            if container.parent.tag in ("body", "html"):
                break
            container = container.parent
        title = None
        for a, _ in items:
            t = a.text().strip()
            if t and len(t) < 200 and not (_NAV.search(t) and len(t) < 60) and not _is_noise(t):
                title = t  # the first real link text is the title (logo and button links have none / "Apply")
                break
        cards.append(_Card(jid=jid, url=items[0][1], title=title, lines=container.lines()))
    return platform, cards


_URL_RX = re.compile(r"https?://[^\s<>\"')\]]+", re.I)
_SEP = re.compile(r"^\s*([-=_*~]{3,}|\u2014{2,})\s*$")
_QUOTE = re.compile(r"^(?:[ \t]*>)+[ \t]?")
_LIST_MARKER = re.compile(r"^(?:\(\d{1,3}\)|#?\d{1,3}[.)])\s+(?=\S)")  # "1. ", "2) ", "(3) ", "#4. "


def _cards_from_text(text: str, platform: str | None) -> tuple[str | None, list[_Card]]:
    # quoted replies / inline forwards prefix every line with "> " (possibly nested): drop the markers; a change of
    # quote depth ("On ... wrote:" above the quoted alert) is a paragraph break
    lines: list[str] = []
    depth = 0
    for raw_ln in text.splitlines():
        m = _QUOTE.match(raw_ln)
        d = m.group(0).count(">") if m else 0
        if d != depth and lines and lines[-1].strip():
            lines.append("")
        depth = d
        lines.append(raw_ln[m.end() :] if m else raw_ln)
    found: list[tuple[int, str, tuple[str, str, str], str]] = []  # (line no, label, ref, url)
    for i, ln in enumerate(lines):
        for m in _URL_RX.finditer(ln):
            url = m.group(0).rstrip(".,;>")
            ref = job_ref(unwrap_url(url))
            if ref is None or (platform and ref[0] != platform):
                continue
            label = (ln[: m.start()] + " " + ln[m.end() :]).strip(" :<>-\t")
            found.append((i, label, ref, url))
            break
    if not found:
        return platform, []
    if platform is None:
        platform = Counter(r[0] for _, _, r, _ in found).most_common(1)[0][0]
        found = [f for f in found if f[2][0] == platform]
    cards: list[_Card] = []
    seen: set[str] = set()
    prev = -1
    for i, label, ref, _url in found:
        # the card is the last blank-line-delimited paragraph before the URL line (headings and intros come
        # before a blank line)
        paras: list[list[str]] = [[]]
        for ln in lines[prev + 1 : i]:
            if _SEP.match(ln) or _URL_RX.search(ln):
                paras = [[]]
                continue
            s = re.sub(r"\s+", " ", ln).strip()
            if s:
                paras[-1].append(s)
            elif paras[-1]:
                paras.append([])
        block = next((p for p in reversed(paras) if p), [])
        prev = i
        if ref[1] in seen:
            continue
        # a long preamble before the first card: keep only the last lines (title, company, location, ...)
        block = block[-6:]
        if block:  # numbered lists: "1. Senior Data Engineer"
            block[0] = _LIST_MARKER.sub("", block[0])
        title = None
        if label and not _BUTTON.match(label) and not _NAV.search(label):
            title = label
        if not block and not title:
            continue
        seen.add(ref[1])
        cards.append(_Card(jid=ref[1], url=ref[2], title=title, lines=block))
    return platform, cards


# ---------------------------------------------------------------------------------------------------------------
# Message decoding
# ---------------------------------------------------------------------------------------------------------------

_HEADER_LINE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{1,40}:[ \t]")


def _looks_like_message(text: str) -> bool:
    head = text.lstrip("\ufeff").split("\n\n", 1)[0].split("\r\n\r\n", 1)[0]
    names = {ln.split(":", 1)[0].lower() for ln in head.splitlines() if _HEADER_LINE.match(ln)}
    return bool(names & {"from", "content-type", "mime-version", "subject", "received", "delivered-to"})


def _decode_part(part) -> str:
    try:
        return part.get_content()
    except Exception:
        payload = part.get_payload(decode=True) or b""
        return payload.decode(part.get_content_charset() or "utf-8", errors="replace")


def _message_parts(raw: bytes | str) -> tuple[str, datetime | None, list[str], list[str], str]:
    """(from address, sent time, html parts, text parts, subject)."""
    if isinstance(raw, bytes):
        text_guess = raw[:4096].decode("utf-8", errors="replace")
        is_msg = _looks_like_message(text_guess)
    else:
        is_msg = _looks_like_message(raw)
    if not is_msg:
        s = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
        if re.search(r"<(html|body|table|div|a)\b", s, re.I):
            return "", None, [s], [], ""
        return "", None, [], [s], ""
    msg = (
        email.message_from_bytes(raw, policy=email.policy.default)
        if isinstance(raw, bytes)
        else email.message_from_string(raw, policy=email.policy.default)
    )
    sender = parseaddr(str(msg.get("From", "")))[1].lower()
    subject = str(msg.get("Subject", "") or "")
    sent = None
    try:
        if msg.get("Date"):
            sent = parsedate_to_datetime(str(msg["Date"]))
            if sent.tzinfo is None:
                sent = sent.replace(tzinfo=UTC)
    except (TypeError, ValueError, IndexError):
        sent = None
    htmls: list[str] = []
    texts: list[str] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        if part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype == "text/html":
            htmls.append(_decode_part(part))
        elif ctype == "text/plain":
            texts.append(_decode_part(part))
        elif ctype == "message/rfc822":  # forwarded as attachment-inline
            continue
    return sender, sent, htmls, texts, subject


def parse_alert_email(raw: bytes | str) -> AlertParse:
    """Parse one job-alert email. platform is None (and jobs empty) for anything that is not a known alert."""
    if not raw:
        return AlertParse(platform=None, jobs=[])
    sender, sent, htmls, texts, _subject = _message_parts(raw)
    platform = platform_for_host(sender.rsplit("@", 1)[-1]) if sender else None
    cards: list[_Card] = []
    for doc in htmls:
        plat, cs = _cards_from_html(doc, platform)
        if cs:
            platform, cards = plat, cs
            break
    if not cards:
        for doc in texts:
            plat, cs = _cards_from_text(doc, platform)
            if cs:
                platform, cards = plat, cs
                break
    jobs: list[RawJob] = []
    seen: set[str] = set()
    for c in cards:
        if c.jid in seen or platform is None:
            continue
        job = _build_job(platform, c, sent)
        if job is not None and job.title:
            seen.add(c.jid)
            jobs.append(job)
    if not jobs:
        return AlertParse(platform=None, jobs=[])
    return AlertParse(platform=platform, jobs=jobs)
