"""Deterministic resume parser for JobLens spike S3 (no network, no LLM).

parse_file(path, as_of=(2026, 10)) -> profile dict with the same keys as the gold labels.
Pipeline: extract text (pdf/docx/txt) -> un-mangle two-column text -> section detection ->
date ranges in the experience section (merged) -> titles next to each range -> skills via
skills.txt dictionary + SKILLS-section items -> regexes for email/links/locations -> seniority.
"""
from __future__ import annotations

import re
import sys
from datetime import date
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent

# --------------------------------------------------------------------------- text extraction


def extract_text(path: str | Path) -> str:
    p = Path(path)
    suf = p.suffix.lower()
    if suf == ".pdf":
        from pypdf import PdfReader

        return "\n".join((pg.extract_text() or "") for pg in PdfReader(str(p)).pages)
    if suf == ".docx":
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        d = docx.Document(str(p))
        parts = []
        for el in d.element.body.iterchildren():  # document order: tables stay where they are
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "p":
                parts.append(Paragraph(el, d).text)
            elif tag == "tbl":
                for row in Table(el, d).rows:
                    parts.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n".join(parts)
    return p.read_text(encoding="utf-8", errors="replace")


def split_two_columns(text: str) -> str:
    """If many lines share a wide gap at one column, emit the left column then the right column."""
    lines = text.splitlines()
    gaps: dict[int, int] = {}
    for ln in lines:
        for m in re.finditer(r"\S( {3,})(?=\S)", ln):
            gaps[m.end(1)] = gaps.get(m.end(1), 0) + 1
    if not gaps:
        return text
    col, cnt = max(gaps.items(), key=lambda kv: kv[1])
    nonempty = sum(1 for ln in lines if ln.strip())
    if cnt < 6 or cnt < 0.3 * nonempty or col < 20:
        return text
    left, right = [], []
    for ln in lines:
        if len(ln) > col and ln[col - 1] == " " and ln[col:].strip():
            left.append(ln[:col].rstrip())
            right.append(ln[col:].rstrip())
        else:
            left.append(ln.rstrip())
    return "\n".join(left) + "\n\n" + "\n".join(right)


# --------------------------------------------------------------------------- sections

SECTION_ALIASES = {
    "experience": ["experience", "work experience", "professional experience", "employment history",
                   "work history", "employment", "career history", "clinical experience", "teaching experience",
                   "relevant experience", "professional background"],
    "skills": ["skills", "key skills", "technical skills", "core competencies", "competencies", "digital skills",
               "skills & tools", "areas of expertise", "expertise", "core skills"],
    "education": ["education", "educational qualifications", "education and training", "academic background",
                  "qualifications", "academics"],
    "summary": ["summary", "profile", "about me", "career objective", "objective", "professional summary"],
    "certifications": ["certifications", "licenses & certifications", "licenses and certifications",
                       "certificates", "licences"],
    "contact": ["contact", "personal information", "personal details", "contact information"],
    "other": ["projects", "awards", "publications", "languages", "interests", "references", "volunteering",
              "curriculum vitae"],
}
_HEADER = {a: k for k, v in SECTION_ALIASES.items() for a in v}


def _header_of(line: str) -> tuple[str | None, str]:
    """Return (section, inline_rest) if the line is a section header."""
    s = line.strip()
    m = re.match(r"^([A-Za-z &]{3,40}?)\s*:\s*(.*)$", s)
    if m and m.group(1).strip().lower() in _HEADER:
        return _HEADER[m.group(1).strip().lower()], m.group(2)
    key = s.rstrip(":").strip().lower()
    if key in _HEADER and len(s) <= 45:
        return _HEADER[key], ""
    return None, ""


def sections(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {"header": []}
    cur = "header"
    for ln in text.splitlines():
        sec, rest = _header_of(ln)
        if sec:
            cur = sec
            out.setdefault(cur, [])
            if rest:
                out[cur].append(rest)
            continue
        out.setdefault(cur, []).append(ln)
    return out


# --------------------------------------------------------------------------- dates

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
MONTHS["sept"] = 9
_MON = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_PT = (rf"(?:{_MON}\.?\s*['’]?\s*\d{{2,4}}"      # Jan 2019, March 2020, Mar'18
       r"|\d{1,2}[/.]\d{4}"                       # 09/2019, 09.2019
       r"|\d{4}[-/.]\d{1,2}(?!\d)"                # 2020-10
       r"|(?:19|20)\d{2})")                       # 2017
_END = rf"(?:{_PT}|present|current|now|today|date|heute|till date|ongoing)"
DATE_RANGE = re.compile(rf"(?<![\w/])({_PT})\s*(?:[-–—~]|to|until|till)\s*({_END})(?![\w/])"
                        rf"|\b(?:since|from)\s+({_PT})(?![\w/])", re.IGNORECASE)


def _pt(s: str, as_of: tuple[int, int], is_end: bool) -> int | None:
    s = s.strip().lower().replace("’", "'")
    if re.fullmatch(r"present|current|now|today|date|heute|till date|ongoing", s):
        return as_of[0] * 12 + as_of[1] - 1
    m = re.fullmatch(rf"({_MON})\.?\s*'?\s*(\d{{2,4}})", s)
    if m:
        mon = MONTHS[m.group(1)[:4] if m.group(1).startswith("sept") else m.group(1)[:3]]
        y = int(m.group(2))
        y = y + 2000 if y < 100 and y <= as_of[0] % 100 + 1 else (y + 1900 if y < 100 else y)
        return y * 12 + mon - 1
    m = re.fullmatch(r"(\d{1,2})[/.](\d{4})", s)
    if m:
        return int(m.group(2)) * 12 + int(m.group(1)) - 1
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})", s)
    if m:
        return int(m.group(1)) * 12 + int(m.group(2)) - 1
    m = re.fullmatch(r"(\d{4})", s)
    if m:
        return int(m.group(1)) * 12  # year-only: January for both start and end
    return None


def find_ranges(line: str, as_of: tuple[int, int]) -> list[tuple[int, int, re.Match]]:
    out = []
    for m in DATE_RANGE.finditer(line):
        if m.group(3):  # "Since April 2022" -> open-ended range
            a, b = _pt(m.group(3), as_of, False), _pt("present", as_of, True)
        else:
            a, b = _pt(m.group(1), as_of, False), _pt(m.group(2), as_of, True)
        if a is not None and b is not None and b >= a > 1950 * 12:
            out.append((a, b, m))
    return out


def merged_years(ranges: list[tuple[int, int]]) -> float:
    if not ranges:
        return 0.0
    rs = sorted(ranges)
    total, (cs, ce) = 0, rs[0]
    for s, e in rs[1:]:
        if s <= ce + 1:
            ce = max(ce, e)
        else:
            total += ce - cs + 1
            cs, ce = s, e
    total += ce - cs + 1
    return round(total / 12, 1)


# --------------------------------------------------------------------------- titles

TITLE_NOUNS = r"(engineer|developer|manager|nurse|teacher|analyst|scientist|associate|specialist|coordinator|" \
              r"accountant|assistant|designer|consultant|director|head|lead|officer|intern|architect|" \
              r"administrator|executive|controller|auditor|technician|researcher|instructor|professor|lecturer|" \
              r"president|founder|vp|cto|ceo|cfo|owner|supervisor|representative|advisor|strategist|writer|" \
              r"editor|therapist|physician|pharmacist|programmer|tester|trainee|apprentice|partner|principal)"
_TITLE_RE = re.compile(rf"\b{TITLE_NOUNS}s?\b", re.IGNORECASE)
_NOT_TITLE = re.compile(r"\b(university|college|hospital|school|inc|ltd|llc|gmbh|b\.v\.|co\.|center|centre|"
                        r"institute|& co)\b", re.IGNORECASE)


def _clean_title(seg: str) -> str:
    seg = re.sub(r"\(\s*\)", "", seg)
    return seg.strip(" \t-–—|,@:;•*·()").strip()


def _title_from_line(line: str) -> str | None:
    if re.match(r"^\s*[-•*·]", line):
        return None
    for seg in re.split(r"\s+[|@]\s+|\s+[–—-]\s+|,\s+|\s{3,}|\t|\(", line):
        seg = _clean_title(seg)
        if 2 < len(seg) < 70 and _TITLE_RE.search(seg) and not _NOT_TITLE.search(seg) and len(seg.split()) <= 8:
            return seg
    return None


def extract_experience(lines: list[str], as_of) -> tuple[list[str], list[tuple[int, int]]]:
    titles, ranges = [], []
    for i, ln in enumerate(lines):
        rs = find_ranges(ln, as_of)
        if not rs:
            continue
        for a, b, m in rs:
            ranges.append((a, b))
        rest = DATE_RANGE.sub(" ", ln)
        t = _title_from_line(rest)
        j = i - 1
        while t is None and j >= max(0, i - 2):
            if lines[j].strip() and not find_ranges(lines[j], as_of):
                t = _title_from_line(lines[j])
            j -= 1
        if t and t not in titles:
            titles.append(t)
    # most recent first: sort by range end/start of the line they came from (resumes are usually reverse-chron)
    return titles, ranges


# --------------------------------------------------------------------------- skills


@lru_cache(maxsize=1)
def skill_dict() -> tuple[dict[str, str], list[tuple[re.Pattern, str]]]:
    alias: dict[str, str] = {}
    pats: list[tuple[re.Pattern, str]] = []
    for raw in (HERE / "skills.txt").read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        force_cs = raw.startswith("!")
        parts = [p.strip() for p in raw.lstrip("!").split("|") if p.strip()]
        canon = parts[0]
        for term in parts:
            alias[term.lower()] = canon
            cs = force_cs or len(term) <= 3
            pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9+#]|-[A-Za-z])", 0 if cs else re.IGNORECASE)
            pats.append((pat, canon))
    pats.sort(key=lambda pc: -len(pc[0].pattern))
    return alias, pats


def canon_skill(s: str) -> str:
    alias, _ = skill_dict()
    k = re.sub(r"\s+", " ", s.strip().lower())
    return alias.get(k, s.strip())


def extract_skills(text: str, skill_lines: list[str]) -> list[str]:
    _, pats = skill_dict()
    found: dict[str, int] = {}
    taken: list[tuple[int, int]] = []
    for pat, canon in pats:  # longest patterns first; drop matches nested in an earlier, longer match
        for m in pat.finditer(text):
            if any(s <= m.start() and m.end() <= e for s, e in taken):
                continue
            taken.append((m.start(), m.end()))
            found.setdefault(canon, m.start())
    # SKILLS-section items that are not in the dictionary
    # PDF extraction wraps long comma lists; rejoin when the section is a delimited list
    if any(re.search(r"[,|·•;]|\s/\s", ln) for ln in skill_lines):
        skill_lines = [" ".join(ln.strip() for ln in skill_lines)]
    for ln in skill_lines:
        for item in re.split(r"[,|·•;\n]|\s/\s|\s/$|\s{3,}", ln):
            item = re.sub(r"\s*\([^)]*\)", "", item).strip(" .-*/\t")
            if 1 < len(item) <= 40 and len(item.split()) <= 4 and not re.search(r"\d{4}", item):
                c = canon_skill(item)
                found.setdefault(c, 10**9)
    return sorted(found, key=lambda k: found[k])


# --------------------------------------------------------------------------- contact / misc

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
LINK = re.compile(r"(?<![\w.])(?:https?://)?(?:www\.)?(?:[a-z0-9-]+\.)+(?:com|org|io|dev|net|ai|co|in|de|me|app|eu|uk)"
                  r"(?![\w])(?:/[^\s|,;)]*)?")  # lowercase only: avoids 'B.Com', 'Inc.'-style false hits
US_STATES = ["AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC"]
STATE_NAMES = {"texas": "TX", "california": "CA", "new york": "NY", "washington": "WA", "illinois": "IL",
               "massachusetts": "MA", "michigan": "MI"}
COUNTRIES = ["USA", "United States", "India", "Germany", "Netherlands", "Canada", "United Kingdom", "UK", "France",
             "Spain", "Italy", "Ireland", "Singapore", "Australia", "Poland", "Sweden", "Switzerland", "Austria",
             "Belgium", "Portugal", "UAE"]
CA_PROV = ["ON", "BC", "QC", "AB"]
IN_STATES = ["Maharashtra", "Karnataka", "Tamil Nadu", "Delhi", "Telangana", "Gujarat", "Haryana", "West Bengal"]
_CITY = r"([A-Z][a-zA-Z]+(?: [A-Z][a-zA-Z]+)?)"


def extract_locations(text: str) -> list[str]:
    locs: list[str] = []

    def add(x: str) -> None:
        if x not in locs:
            locs.append(x)

    for m in re.finditer(rf"{_CITY},\s*({'|'.join(US_STATES)})\b(?!\w)", text):
        add(f"{m.group(1)}, {m.group(2)}, USA")
    for m in re.finditer(rf"{_CITY},\s*({'|'.join(STATE_NAMES)})\b", text, re.IGNORECASE):
        if m.group(1)[0].isupper():
            add(f"{m.group(1)}, {STATE_NAMES[m.group(2).lower()]}, USA")
    for m in re.finditer(rf"{_CITY},\s*({'|'.join(CA_PROV)}),\s*Canada", text):
        add(f"{m.group(1)}, {m.group(2)}, Canada")
    for m in re.finditer(rf"{_CITY},\s*({'|'.join(IN_STATES)}),\s*India", text):
        add(f"{m.group(1)}, {m.group(2)}, India")
    for m in re.finditer(rf"{_CITY}(?:,\s*|\s+\()({'|'.join(COUNTRIES)})\)?(?![a-z])", text):
        city = m.group(1)
        if city.isupper() or city.split()[-1] in ("Address", "Location") or any(city in loc for loc in locs):
            continue
        if not any(loc.startswith(city + ",") for loc in locs):
            add(f"{city}, {m.group(2)}")
    for city in ("Mumbai", "Pune", "Bengaluru", "Bangalore", "Delhi", "Hyderabad", "Chennai", "Berlin", "London",
                 "Amsterdam", "Paris", "Munich", "Dublin"):
        if re.search(rf"\b{city}\b", text) and not any(loc.startswith(city) for loc in locs):
            add(city)
    return locs


INDUSTRY_KW = {
    "Healthcare": r"hospital|clinic|patient|nurs", "Education": r"school|teacher|curriculum|students",
    "Software": r"software|saas|microservices|cloud", "Fintech": r"payment|fintech|banking",
    "Accounting": r"chartered accountant|audit|taxation", "Manufacturing": r"manufactur|plant|fmcg",
    "Automotive": r"automotive|vehicle|motors", "Marketing": r"marketing|seo|ads\b",
    "Retail": r"retail|e-?commerce", "Analytics": r"analytics", "Mobility": r"mobility",
}


def extract_industries(text: str) -> list[str]:
    t = text.lower()
    return [k for k, rx in INDUSTRY_KW.items() if len(re.findall(rx, t)) >= 1]


DEGREE = re.compile(r"\b(Ph\.?D\.?|M\.?B\.?A\.?|M\.?Sc\.?|B\.?Sc\.?|B\.?S\.?|M\.?S\.?|B\.?A\.?|M\.?A\.?|B\.?Com\.?|"
                    r"M\.?Ed\.?|B\.?Ed\.?|BBA|BSN|B\.?Tech|M\.?Tech|B\.?E\.|Bachelor|Master|Chartered Accountant)\b")
_INST = re.compile(r"(university|college|institute|school|academy|icai)", re.IGNORECASE)


def extract_education(lines: list[str]) -> list[dict]:
    out = []
    for ln in lines:
        if not DEGREE.search(ln) or re.match(r"^\s*(articleship|student teaching)", ln, re.IGNORECASE):
            continue
        ln = re.sub(r"^\s*(?:(?:19|20)\d{2}\s*[-–]\s*(?:19|20)\d{2})\s*", "", ln)
        segs = [s.strip() for s in re.split(r",\s+|\s+[–—]\s+", ln) if s.strip()]
        deg = segs[0] if segs else ln.strip()
        inst = next((s for s in segs[1:] if _INST.search(s)), "")
        out.append({"degree": deg, "institution": inst})
    # two-column style: degree line followed by institution line
    for i, d in enumerate(out):
        if not d["institution"]:
            for j, ln in enumerate(lines):
                if d["degree"] in ln and j + 1 < len(lines) and _INST.search(lines[j + 1]):
                    d["institution"] = lines[j + 1].strip()
    return out


# --------------------------------------------------------------------------- seniority

def seniority(titles: list[str], years: float) -> str:
    t = (titles[0] if titles else "").lower()
    if re.search(r"\b(chief|vp|vice president|cto|ceo|cfo|coo|director|president|founder)\b", t):
        return "executive"
    if re.search(r"\b(head|lead|principal|staff)\b", t):
        return "lead"
    if re.search(r"\b(intern|internship|trainee|apprentice)\b", t):
        return "intern"
    if re.search(r"\b(senior|sr\.?)\b", t):
        return "senior"
    if re.search(r"\b(junior|jr\.?|graduate|entry)\b", t):
        return "junior"
    if years < 2:
        return "junior"
    if years < 7:
        return "mid"
    return "senior"


# --------------------------------------------------------------------------- main entry


def parse_text(text: str, as_of: tuple[int, int] | None = None) -> dict:
    if as_of is None:
        d = date.today()
        as_of = (d.year, d.month)
    text = text.replace("\u00a0", " ").replace("\r", "")
    text = split_two_columns(text)
    secs = sections(text)
    exp_lines = secs.get("experience") or [ln for k, v in secs.items() if k not in ("education", "certifications")
                                           for ln in v]
    titles, ranges = extract_experience(exp_lines, as_of)
    years = merged_years(ranges)
    skills = extract_skills(text, secs.get("skills", []))
    emails = EMAIL.findall(text)
    no_email = EMAIL.sub(" ", text)
    links = []
    for m in LINK.finditer(no_email):
        u = re.sub(r"^(https?://)?(www\.)?", "", m.group(0)).rstrip("/.")
        if ("/" in u or not u.lower().startswith("example.com")) and u not in links:
            links.append(u)
    return {
        "titles": titles,
        "total_years_experience": years,
        "seniority": seniority(titles, years),
        "skills": skills,
        "industries": extract_industries(text),
        "education": extract_education(secs.get("education", [])),
        "locations": extract_locations(text),
        "links": links,
        "email": emails[0] if emails else None,
    }


def parse_file(path: str | Path, as_of: tuple[int, int] | None = None) -> dict:
    return parse_text(extract_text(path), as_of)


if __name__ == "__main__":
    import json

    for p in sys.argv[1:]:
        print(json.dumps(parse_file(p, (2026, 10)), indent=2, ensure_ascii=False))
