"""Deterministic resume parser: the instant first answer and the full fallback when no LLM is available (DR-011).

Ported from spikes/003-resume-parsing/parse_rules.py and hardened for production. Pipeline:
normalise text -> un-mangle two-column text -> detect sections (English, German, Spanish, French, Portuguese
headers) -> date ranges in the experience section -> merge overlapping ranges -> titles next to each range ->
skills from data/skills.txt plus SKILLS-section items -> regexes for email, links and locations -> seniority.

Date rules (documented in evals/profile/REPORT.md):
- A year-only range is inclusive: "2016 – 2018" is Jan 2016 to Dec 2018 = 36 months. CVs that list years only
  usually list contiguous roles, and adjacent ranges overlap and merge, so the inclusive reading doesn't double
  count; for an isolated range it is an upper bound (at most 11 months high). The spike read it as Jan 2016 to
  Jan 2018 (25 months), a systematic under-count against hand-labelled gold.
- A month-precise range is inclusive of both months ("Jan 2019 – Mar 2019" = 3 months).
- Open ends: Present, Current(ly), Now, Today, Ongoing, To date, Till date, Till now (and heute, aktuell, bis
  heute, actualidad, presente, actual, aujourd'hui, en cours, atual) resolve to `as_of`.
- "Since April 2022" (also seit, desde, depuis, ab, from) is an open range to `as_of`.
- Overlapping or adjacent ranges are merged before summing, so parallel roles count once.
- Ranges ending after `as_of` are clipped to `as_of`; ranges outside 1950..as_of are ignored.
- Only ranges in the experience section count. With no detectable experience header, every section except
  education, certifications and skills counts.
"""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from pathlib import Path

from joblens.profile.models import Education, Profile

DATA = Path(__file__).resolve().parent / "data"

# --------------------------------------------------------------------------- normalisation / columns


def normalise(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    text = text.replace("\u2010", "-").replace("\u2011", "-").replace("\u2212", "-")
    text = re.sub(r"[\u200b-\u200d\ufeff]", "", text)
    return "\n".join(_unspace(ln) for ln in text.split("\n"))


_SPACED = re.compile(r"(?<!\S)\w(?: {1,2}\w){2,}(?:(?: {3,5})\w(?: {1,2}\w)+)*(?!\S)")


def _unspace(line: str) -> str:
    """Collapse letter-spaced words used as design headings: "W O R K   H I S T O R Y" -> "WORK HISTORY"."""
    if not _SPACED.search(line):
        return line
    return _SPACED.sub(lambda m: " ".join(w.replace(" ", "") for w in re.split(r" {3,5}", m.group(0))), line)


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
    "experience": [
        "experience", "work experience", "professional experience", "employment history", "work history",
        "employment", "career history", "clinical experience", "teaching experience", "relevant experience",
        "professional background", "experience summary", "career", "work",
        # de / es / fr / pt
        "berufserfahrung", "berufliche erfahrung", "beruflicher werdegang", "werdegang", "praxiserfahrung",
        "experiencia", "experiencia profesional", "experiencia laboral", "trayectoria profesional",
        "expérience", "expérience professionnelle", "expériences professionnelles", "parcours professionnel",
        "experiência", "experiência profissional",
    ],
    "skills": [
        "skills", "key skills", "technical skills", "core competencies", "competencies", "digital skills",
        "skills & tools", "skills and tools", "areas of expertise", "expertise", "core skills", "toolkit",
        "technologies", "tech stack",
        "kenntnisse", "fähigkeiten", "kompetenzen", "fachkenntnisse", "it-kenntnisse", "edv-kenntnisse",
        "habilidades", "competencias", "conocimientos", "aptitudes",
        "compétences", "compétences techniques", "competências", "habilidades técnicas",
    ],
    "education": [
        "education", "educational qualifications", "education and training", "academic background",
        "qualifications", "academics", "academic qualifications", "school",
        "ausbildung", "bildungsweg", "studium", "aus- und weiterbildung", "weiterbildung",
        "educación", "formación", "formación académica", "estudios",
        "formation", "études", "formação", "formação acadêmica", "educação",
    ],
    "summary": [
        "summary", "profile", "about me", "career objective", "objective", "professional summary", "about",
        "profil", "kurzprofil", "über mich", "perfil", "perfil profesional", "resumen", "sobre mí",
        "à propos", "resumo",
    ],
    "certifications": [
        "certifications", "licenses & certifications", "licenses and certifications", "certificates",
        "licences", "licenses", "zertifikate", "zertifizierungen", "certificaciones", "certificados",
    ],
    "contact": [
        "contact", "personal information", "personal details", "contact information", "persönliche daten",
        "kontakt", "datos personales", "contacto", "coordonnées",
    ],
    "other": [
        "projects", "awards", "publications", "languages", "interests", "references", "volunteering",
        "curriculum vitae", "resume", "lebenslauf", "sprachen", "hobbys", "interessen", "idiomas", "langues",
        "projekte", "proyectos", "projets", "intereses", "referencias", "leadership", "activities",
    ],
}  # fmt: skip
_HEADER = {a: k for k, v in SECTION_ALIASES.items() for a in v}
_DECOR = re.compile(r"^[\W_]+|[\W_]+$")


def _header_of(line: str) -> tuple[str | None, str]:
    """Return (section, inline_rest) if the line is a section header."""
    s = line.strip()
    m = re.match(r"^([^\W\d_][\w &\-]{2,40}?)\s*:\s*(.*)$", s)
    if m and m.group(1).strip().lower() in _HEADER:
        return _HEADER[m.group(1).strip().lower()], m.group(2)
    key = _DECOR.sub("", s).strip().lower()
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

_MONTH_WORDS = {
    1: ["january", "jan", "januar", "jänner", "enero", "ene", "janvier", "janv", "janeiro"],
    2: ["february", "feb", "februar", "febrero", "février", "févr", "fevereiro", "fev"],
    3: ["march", "mar", "märz", "maerz", "marzo", "mars", "março"],
    4: ["april", "apr", "abril", "abr", "avril", "avr"],
    5: ["may", "mai", "mayo", "maio"],
    6: ["june", "jun", "juni", "junio", "juin", "junho"],
    7: ["july", "jul", "juli", "julio", "juillet", "juil", "julho"],
    8: ["august", "aug", "agosto", "ago", "août", "aout"],
    9: ["september", "sept", "sep", "septiembre", "setiembre", "septembre", "setembro", "set"],
    10: ["october", "oct", "oktober", "okt", "octubre", "octobre", "outubro", "out"],
    11: ["november", "nov", "noviembre", "novembre", "novembro"],
    12: ["december", "dec", "dezember", "dez", "diciembre", "dic", "décembre", "déc", "dezembro"],
}
MONTHS = {w: n for n, ws in _MONTH_WORDS.items() for w in ws}
_MON = "(?:" + "|".join(sorted((re.escape(w) for w in MONTHS), key=len, reverse=True)) + ")"
_PT = (
    rf"(?:{_MON}\.?\s*(?:de\s+)?['’]?\s*\d{{2,4}}"  # Jan 2019, March 2020, Mar'18, enero de 2020
    r"|\d{1,2}[/.]\d{4}"  # 09/2019, 09.2019
    r"|\d{4}[-/.]\d{1,2}(?!\d)"  # 2020-10, 2021/06
    r"|(?:19|20)\d{2})"  # 2017
)
_OPEN = (
    r"(?:present|current(?:ly)?|now|today|ongoing|to\s+date|till\s+date|till\s+now|date|"
    r"bis\s+heute|heute|aktuell|dato|la\s+actualidad|actualidad|presente|actual|hoy|"
    r"aujourd['’]hui|présent|en\s+cours|atual|o\s+momento)"
)
_END = rf"(?:{_PT}|{_OPEN})"
_SEP = r"(?:[-–—~]+>?|→|⟶|»|to|until|till|through|thru|bis|hasta|a|al|au|à|até)"
_SINCE = r"(?:since|from|seit|desde|depuis|ab)"
DATE_RANGE = re.compile(
    rf"(?<![\w/])({_PT})\s*{_SEP}\s*({_END})(?![\w/])"
    rf"|\b{_SINCE}\s+({_PT})(?![\w/])(?!\s*{_SEP}\s*{_END})",
    re.IGNORECASE,
)
_OPEN_RE = re.compile(rf"{_OPEN}", re.IGNORECASE)


def _pt(s: str, as_of: tuple[int, int], is_end: bool) -> int | None:
    """Month index (year*12 + month-1) for one date point."""
    s = re.sub(r"\s+", " ", s.strip().lower().replace("’", "'"))
    if _OPEN_RE.fullmatch(s):
        return as_of[0] * 12 + as_of[1] - 1
    m = re.fullmatch(rf"({_MON})\.? ?(?:de )?'? ?(\d{{2,4}})", s)
    if m:
        mon = MONTHS[m.group(1)]
        y = int(m.group(2))
        if y < 100:
            y = y + 2000 if y <= as_of[0] % 100 + 1 else y + 1900
        return y * 12 + mon - 1
    m = re.fullmatch(r"(\d{1,2})[/.](\d{4})", s)
    if m and 1 <= int(m.group(1)) <= 12:
        return int(m.group(2)) * 12 + int(m.group(1)) - 1
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})", s)
    if m and 1 <= int(m.group(2)) <= 12:
        return int(m.group(1)) * 12 + int(m.group(2)) - 1
    m = re.fullmatch(r"(\d{4})", s)
    if m:  # year-only: inclusive, January when it starts a range and December when it ends one
        return int(m.group(1)) * 12 + (11 if is_end else 0)
    return None


def find_ranges(line: str, as_of: tuple[int, int]) -> list[tuple[int, int, re.Match]]:
    out = []
    now = as_of[0] * 12 + as_of[1] - 1
    for m in DATE_RANGE.finditer(line):
        if m.group(3):  # "Since April 2022" -> open-ended range
            a, b = _pt(m.group(3), as_of, False), now
        else:
            a, b = _pt(m.group(1), as_of, False), _pt(m.group(2), as_of, True)
        if a is None or b is None:
            continue
        b = min(b, now)
        if 1950 * 12 <= a <= b and b - a < 50 * 12:
            out.append((a, b, m))
    return out


def merged_months(ranges: list[tuple[int, int]]) -> int:
    """Total inclusive months covered by the union of the ranges."""
    if not ranges:
        return 0
    rs = sorted(ranges)
    total, (cs, ce) = 0, rs[0]
    for s, e in rs[1:]:
        if s <= ce + 1:
            ce = max(ce, e)
        else:
            total += ce - cs + 1
            cs, ce = s, e
    return total + ce - cs + 1


def merged_years(ranges: list[tuple[int, int]]) -> float:
    return round(merged_months(ranges) / 12, 1)


# --------------------------------------------------------------------------- titles

_EN_NOUNS = (
    "engineer|developer|manager|nurse|teacher|analyst|scientist|associate|specialist|coordinator|accountant|"
    "assistant|designer|consultant|director|head|lead|officer|intern|architect|administrator|executive|"
    "controller|auditor|technician|researcher|instructor|professor|lecturer|president|founder|vp|cto|ceo|cfo|"
    "coo|owner|supervisor|representative|advisor|adviser|strategist|writer|editor|therapist|physician|"
    "pharmacist|programmer|tester|trainee|apprentice|partner|principal|planner|buyer|chef|clerk|agent|"
    "operator|inspector|surveyor|paralegal|attorney|lawyer|counsel|recruiter|producer|economist|"
    "statistician|psychologist|dentist|veterinarian|electrician|mechanic|foreman|superintendent|"
    "receptionist|cashier|bookkeeper|underwriter|actuary|librarian|curator|translator|interpreter"
)
_ES_FR_PT_NOUNS = (
    "ingeniero|ingeniera|desarrollador|desarrolladora|gerente|jefe|jefa|analista|contador|contadora|"
    "enfermero|enfermera|profesor|profesora|director|directora|coordinador|coordinadora|consultor|consultora|"
    "diseñador|diseñadora|técnico|técnica|especialista|responsable|asistente|abogado|abogada|"
    "ingénieur|ingénieure|développeur|développeuse|chef de projet|chargé|chargée|comptable|directeur|"
    "directrice|consultante|analyste|engenheiro|engenheira|desenvolvedor|gerente|coordenador|"
    "coordenadora|contador"
)
# German compounds end in the role noun ("Finanzbuchhalterin", "Projektleiter"), so match it as a suffix.
_DE_SUFFIX = (
    r"\w*(?:leiter|ingenieur|entwickler|berater|buchhalter|referent|sachbearbeiter|assistent|direktor|"
    r"techniker|lehrer|pfleger|architekt|analyst|designer|verkäufer|kaufmann|kauffrau|fachkraft|"
    r"spezialist|koordinator|manager|prüfer|mitarbeiter|vorstand|geschäftsführer|wissenschaftler)(?:in)?"
)
_TITLE_RE = re.compile(rf"\b(?:(?:{_EN_NOUNS})s?|{_ES_FR_PT_NOUNS}|{_DE_SUFFIX})\b", re.IGNORECASE)
_NOT_TITLE = re.compile(
    r"\b(university|universität|universidad|université|college|hospital|school|inc|ltd|llc|gmbh|ag|kg|"
    r"b\.v\.|co\.|center|centre|institute|& co|pte|fze|s\.a\.|s\.l\.|sarl|corp|plc)\b",
    re.IGNORECASE,
)


def _clean_title(seg: str) -> str:
    seg = re.sub(r"\(\s*\)", "", seg)
    return seg.strip(" \t-–—|,@:;•*·()").strip()


def _title_from_line(line: str) -> str | None:
    if re.match(r"^\s*[-•*·▸▪►■◦‣]", line):
        return None
    for seg in re.split(r"\s+[|@·]\s+|\s+[–—-]\s+|,\s+|\s{3,}|\t|\(", line):
        seg = _clean_title(seg)
        if (
            2 < len(seg) < 70
            and _TITLE_RE.search(seg)
            and not _NOT_TITLE.search(seg)
            and len(seg.split()) <= 8
            and not _OPEN_RE.fullmatch(seg.lower())
        ):
            return seg
    return None


_BREAK = re.compile(
    r"\b(career break|career gap|sabbatical|parental leave|maternity leave|paternity leave|caregiving|"
    r"gap year|elternzeit|auszeit|excedencia)\b",
    re.IGNORECASE,
)


def extract_experience(lines: list[str], as_of: tuple[int, int]) -> tuple[list[str], list[tuple[int, int]]]:
    titles: list[str] = []
    ranges: list[tuple[int, int]] = []
    for i, ln in enumerate(lines):
        rs = find_ranges(ln, as_of)
        if not rs or _BREAK.search(ln):
            continue
        for a, b, _ in rs:
            ranges.append((a, b))
        t = _title_from_line(DATE_RANGE.sub(" ", ln))
        j = i - 1
        while t is None and j >= max(0, i - 2):  # title above the date line
            if lines[j].strip() and not find_ranges(lines[j], as_of):
                t = _title_from_line(lines[j])
            j -= 1
        if t is None and i + 1 < len(lines) and not find_ranges(lines[i + 1], as_of):  # or just below it
            t = _title_from_line(lines[i + 1])
        if t and t.lower() not in {x.lower() for x in titles}:
            titles.append(t)
    return titles, ranges


# --------------------------------------------------------------------------- skills


@lru_cache(maxsize=1)
def skill_dict() -> tuple[dict[str, str], dict[str, list[str]], list[tuple[re.Pattern, str]]]:
    """(alias -> canonical, canonical -> all terms, patterns longest first)."""
    alias: dict[str, str] = {}
    terms: dict[str, list[str]] = {}
    pats: list[tuple[re.Pattern, str]] = []
    for raw in (DATA / "skills.txt").read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#"):
            continue
        force_cs = raw.startswith("!")
        parts = [p.strip() for p in raw.lstrip("!").split("|") if p.strip()]
        canon = parts[0]
        for term in parts:
            alias[term.lower()] = canon
            terms.setdefault(canon, []).append(term)
            cs = force_cs or len(term) <= 3
            body = re.escape(term).replace("\\ ", r"\s+")  # justified PDF text has doubled spaces
            pat = re.compile(
                rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9+#]|-[A-Za-z])", 0 if cs else re.IGNORECASE
            )
            pats.append((pat, canon))
    pats.sort(key=lambda pc: -len(pc[0].pattern))
    return alias, terms, pats


def canon_skill(s: str) -> str:
    alias, _, _ = skill_dict()
    k = re.sub(r"\s+", " ", s.strip().lower())
    return alias.get(k, s.strip())


def skill_terms(skill: str) -> list[str]:
    """Every surface form of a skill: itself plus its dictionary aliases."""
    _, terms, _ = skill_dict()
    c = canon_skill(skill)
    return list(dict.fromkeys([skill.strip(), c, *terms.get(c, [])]))


def extract_skills(text: str, skill_lines: list[str]) -> list[str]:
    _, _, pats = skill_dict()
    found: dict[str, int] = {}
    taken: list[tuple[int, int]] = []
    for pat, canon in pats:  # longest patterns first; drop matches nested in an earlier, longer match
        for m in pat.finditer(text):
            if any(s <= m.start() and m.end() <= e for s, e in taken):
                continue
            taken.append((m.start(), m.end()))
            found.setdefault(canon, m.start())
    # SKILLS-section items that are not in the dictionary. PDF extraction wraps long delimited lists: rejoin.
    if any(re.search(r"[,|·•;▪■◦]|\s/\s", ln) for ln in skill_lines):
        skill_lines = [" ".join(ln.strip() for ln in skill_lines)]
    for ln in skill_lines:
        for item in re.split(r"[,|·•;▪■◦\n]|\s/\s|\s/$|\s{3,}", ln):
            item = re.sub(r"\s+", " ", re.sub(r"\s*\([^)]*\)", "", item)).strip(" .-*/\t")
            if 1 < len(item) <= 40 and len(item.split()) <= 4 and not re.search(r"\d{4}", item):
                found.setdefault(canon_skill(item), 10**9)
    return sorted(found, key=lambda k: found[k])[:80]


# --------------------------------------------------------------------------- contact / misc

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
LINK = re.compile(
    r"(?<![\w.])(?:https?://)?(?:www\.)?(?:[a-z0-9-]+\.)+(?:com|org|io|dev|net|ai|co|in|de|me|app|eu|uk)"
    r"(?![\w])(?:/[^\s|,;)]*)?"
)  # lowercase only: avoids 'B.Com', 'Inc.'-style false hits
US_STATES = [
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA",
    "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK",
    "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC",
]  # fmt: skip
STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA", "colorado": "CO",
    "connecticut": "CT", "delaware": "DE", "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY", "north carolina": "NC",
    "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR", "pennsylvania": "PA",
    "rhode island": "RI", "south carolina": "SC", "south dakota": "SD", "tennessee": "TN", "texas": "TX",
    "utah": "UT", "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY",
}  # fmt: skip
COUNTRIES = [
    "USA", "United States", "India", "Germany", "Netherlands", "Canada", "United Kingdom", "UK", "France",
    "Spain", "Italy", "Ireland", "Singapore", "Australia", "Poland", "Sweden", "Switzerland", "Austria",
    "Belgium", "Portugal", "UAE", "Mexico", "Brazil", "Japan", "New Zealand",
]  # fmt: skip
# Province codes (none is a US state code; NL and PE are left out: in resumes they mean the Netherlands and Peru).
CA_PROV = ["ON", "BC", "QC", "AB", "MB", "SK", "NS", "NB", "YT", "NT", "NU"]
CA_PROV_NAMES = {
    "ontario": "ON", "british columbia": "BC", "quebec": "QC", "québec": "QC", "alberta": "AB", "manitoba": "MB",
    "saskatchewan": "SK", "nova scotia": "NS", "new brunswick": "NB", "newfoundland and labrador": "NL",
    "prince edward island": "PE", "yukon": "YT",
}  # fmt: skip
IN_STATES = [
    "Maharashtra",
    "Karnataka",
    "Tamil Nadu",
    "Delhi",
    "Telangana",
    "Gujarat",
    "Haryana",
    "West Bengal",
    "Uttar Pradesh",
    "Kerala",
]
# A place name: up to four capitalised words in any Latin script ("New York City", "Montréal", "São Paulo",
# "Zürich", "St. Louis", "Winston-Salem", "Coeur d'Alene"), optionally joined by a lower-case particle ("Rio de
# Janeiro", "Frankfurt am Main", "Newcastle upon Tyne"). Words are separated by single spaces, never a line break.
_UPPER = "A-Z" + "".join(c for c in map(chr, range(0xC0, 0x250)) if c.isupper())
_WORD = rf"[{_UPPER}][^\W\d_]*(?:['’-][^\W\d_]+)*\.?"
_PARTICLE = r"(?:de|da|do|dos|das|del|della|di|la|le|les|am|an|im|upon|on|sur|en|y|el)"
_CITY = rf"({_WORD}(?: (?:{_PARTICLE} )?{_WORD}){{0,3}})"
_DC = r"D\.\s?C\.?|DC"
BIG_CITIES = (
    "Mumbai", "Pune", "Bengaluru", "Bangalore", "Delhi", "Hyderabad", "Chennai", "Gurugram", "Gurgaon", "Noida",
    "Kolkata", "Berlin", "London", "Amsterdam", "Paris", "Munich", "Dublin", "Singapore", "Toronto", "Montréal",
    "Montreal", "Vancouver", "Sydney", "Melbourne", "Madrid", "Barcelona", "Hamburg", "Zürich", "Zurich",
    "São Paulo", "Sao Paulo",
)  # fmt: skip


def _known_city(key: str, cc: str | None) -> bool:
    """Is the folded name a GeoNames city (or a city alias) in country `cc` (any country when None)?"""
    from joblens.ingest.geo_data import CITY_ALIASES, tables

    if key in CITY_ALIASES:
        return cc is None or CITY_ALIASES[key][0] == cc
    t = tables()
    ids = t.city_primary.get(key, []) + (t.city_alt.get(key, []) if cc else [])
    return any(cc is None or t.cities[i].cc == cc for i in ids)


_PARTICLE_WORDS = set(_PARTICLE.strip("(?:)").split("|"))
_DEGREE_STATES = {"MA", "MS", "MD", "ME"}
# Words that make a capitalised run a job title or an organisation, not a place ("Nurse Practitioner, MA" is a
# title and a degree; "Example Corp, TX" a company).
_NOT_PLACE_WORDS = {
    "nurse", "practitioner", "engineer", "engineering", "manager", "management", "developer", "analyst",
    "designer", "teacher", "intern", "internship", "specialist", "consultant", "director", "officer", "assistant",
    "associate", "coordinator", "lead", "senior", "junior", "head", "scientist", "accountant", "architect",
    "administrator", "representative", "technician", "therapist", "physician", "attorney", "paralegal",
    "inc", "llc", "ltd", "corp", "corporation", "company", "co", "gmbh", "pte", "plc", "group", "university",
    "college", "school", "institute", "hospital", "clinic", "center", "centre", "bank", "studio", "labs",
    "systems", "solutions", "technologies", "services", "health", "address", "location", "phone", "email",
}  # fmt: skip


def _known_city(key: str, cc: str | None) -> bool:
    """Is the folded name a GeoNames city (or a city alias) in country `cc` (any country when None)?"""
    from joblens.ingest.geo_data import CITY_ALIASES, tables

    if key in CITY_ALIASES:
        return cc is None or CITY_ALIASES[key][0] == cc
    t = tables()
    ids = t.city_primary.get(key, []) + (t.city_alt.get(key, []) if cc else [])
    return any(cc is None or t.cities[i].cc == cc for i in ids)


def _city_key(name: str) -> str:
    """Folded, alias-resolved city name: 'Bangalore' and 'Bengaluru' share a key, so do 'Zurich' and 'Zürich'."""
    from joblens.ingest.geo_data import CITY_ALIASES, fold

    key = fold(name)
    return fold(CITY_ALIASES[key][1]) if key in CITY_ALIASES else key


def _place(span: str, cc: str | None, *, strict: bool) -> str | None:
    """The city in a captured run of capitalised words: the longest trailing run that is a known city in `cc`
    ("New York City", not "York City"; "Austin" from "Jane Doe Austin"). A place missing from the gazetteer (a
    small town) keeps the last one or two words unless they read as a job title or an organisation, or `strict`
    is set (then None: "Fictional Studio, Singapore" names a company, not a place)."""
    from joblens.ingest.geo_data import fold

    words = span.split(" ")
    for i in range(len(words)):
        if words[i] in _PARTICLE_WORDS:
            continue
        cand = " ".join(words[i:])
        if _known_city(fold(cand), cc):
            return cand
    if strict:
        return None
    tail = words[-2:] if len(words) >= 2 and words[-2] not in _PARTICLE_WORDS else words[-1:]
    city = " ".join(tail)
    if any(fold(w) in _NOT_PLACE_WORDS for w in tail) or len(city) < 3 or _known_city(fold(city), None):
        return None  # a title/organisation, or a known city of another country ("Amsterdam, NL" isn't Canada)
    return city


def _country(text: str) -> tuple[str, str] | None:
    """(ISO2, label) for the words after a comma: the longest leading run that names a country (English or local
    name, ISO3, "UK"). Two-letter codes don't count: they collide with US states (CA, DE, IN, ...). The label is
    the text as written for the common names in COUNTRIES, else the English name ("Deutschland" -> "Germany")."""
    from joblens.ingest.geo import country_code, country_name

    words = text.split(" ")
    for k in range(len(words), 0, -1):
        cand = " ".join(words[:k]).rstrip(".")
        if len(cand) < 3 and cand != "UK":
            continue
        cc = country_code(cand)
        if cc:
            return cc, cand if cand in COUNTRIES else (country_name(cc) or cand)
    return None


def extract_locations(text: str) -> list[str]:
    """Places from the resume text, "City, ST, USA" / "City, Province, Country" / "City, Country" / a bare big
    city, at most 10, deduplicated by city (aliases and accents folded). Cities are checked against the GeoNames
    gazetteer the ingest geo parser uses (joblens.ingest.geo_data)."""
    locs: list[str] = []
    keys: list[str] = []

    def add(city: str | None, rest: str) -> None:
        if not city:
            return
        key = _city_key(city)
        if not key or key in keys:
            return
        keys.append(key)
        locs.append(f"{city}, {rest}" if rest else city)

    states = "|".join(US_STATES)
    for m in re.finditer(rf"{_CITY},\s*({states}|{_DC})(?!\w)", text):
        state = "DC" if m.group(2).replace(".", "").replace(" ", "") == "DC" else m.group(2)
        # MA / MS / MD / ME are degrees too ("Nurse Practitioner, MA"): only gazetteer towns count there
        add(_place(m.group(1), "US", strict=state in _DEGREE_STATES), f"{state}, USA")
    for _ in re.finditer(r"\bWashington,?\s+(?:D\.\s?C\.|DC\b)", text):
        add("Washington", "DC, USA")
    names = "|".join(sorted(STATE_NAMES, key=len, reverse=True))
    for m in re.finditer(rf"{_CITY},\s*((?i:{names}))\b", text):
        if m.group(2)[0].isupper():
            add(_place(m.group(1), "US", strict=True), f"{STATE_NAMES[m.group(2).lower()]}, USA")
    for m in re.finditer(rf"{_CITY},\s*({'|'.join(CA_PROV)})\b(?:,\s*Canada\b)?", text):
        add(_place(m.group(1), "CA", strict=False), f"{m.group(2)}, Canada")
    prov_names = "|".join(sorted(CA_PROV_NAMES, key=len, reverse=True))
    for m in re.finditer(rf"{_CITY},\s*((?i:{prov_names}))\b", text):
        if m.group(2)[0].isupper():
            add(_place(m.group(1), "CA", strict=True), f"{CA_PROV_NAMES[m.group(2).lower()]}, Canada")
    for m in re.finditer(rf"{_CITY},\s*({'|'.join(IN_STATES)}),\s*India", text):
        add(_place(m.group(1), "IN", strict=False), f"{m.group(2)}, India")
    # "City, Country" / "City (Country)": the country goes through the gazetteer (local names too: "Hamburg,
    # Deutschland") and the city must be a known place in that country.
    # The country is a lookahead, so a non-country after a comma ("..., Amsterdam (Netherlands)") isn't consumed.
    for m in re.finditer(
        rf"{_CITY}(?=(?:,\s*|\s+\()({_WORD}(?: {_WORD}){{0,2}}|UK|UAE|USA)\)?(?![^\W\d_]))", text
    ):
        if m.group(1).isupper():
            continue
        found = _country(m.group(2))
        if found is None:
            continue
        span = m.group(1)
        if any(span in loc for loc in locs):  # "Maharashtra, India" inside "Mumbai, Maharashtra, India"
            continue
        if found[0] == "US" and span.lower() in STATE_NAMES:  # "Massachusetts, USA": a state-level place
            add(span, found[1])
            continue
        # a town missing from the gazetteer only counts when it stands alone ("..., Courchevel, France"); a
        # longer run must end in a known city ("Fictional Studio, Singapore" is a company)
        add(_place(span, found[0], strict=" " in span), found[1])
    for city in BIG_CITIES:
        if re.search(rf"(?<![^\W\d_]){city}(?![^\W\d_])", text):
            key = _city_key(city)
            if not any(k == key or k.endswith(" " + key) for k in keys):
                add(city, "")
    return locs[:10]


INDUSTRY_KW = {
    "Healthcare": r"hospital|clinic|patient|nurs",
    "Education": r"school|teacher|curriculum|students",
    "Software": r"software|saas|microservices|cloud",
    "Fintech": r"payment|fintech|banking",
    "Accounting": r"chartered accountant|audit|taxation|bookkeeping",
    "Manufacturing": r"manufactur|plant|fmcg",
    "Automotive": r"automotive|vehicle|motors",
    "Marketing": r"marketing|seo|ads\b",
    "Retail": r"retail|e-?commerce",
    "Analytics": r"analytics",
    "Mobility": r"mobility",
    "Construction": r"construction|civil engineer",
    "Logistics": r"logistic|freight|warehous",
}


def extract_industries(text: str) -> list[str]:
    t = text.lower()
    return [k for k, rx in INDUSTRY_KW.items() if re.search(rx, t)]


DEGREE = re.compile(
    r"\b(Ph\.?D\.?|M\.?B\.?A\.?|M\.?Sc\.?|B\.?Sc\.?|B\.?S\.?|M\.?S\.?|B\.?A\.?|M\.?A\.?|B\.?Com\.?|"
    r"M\.?Ed\.?|B\.?Ed\.?|BBA|BSN|B\.?Tech|M\.?Tech|B\.?E\.|Bachelor|Master|Chartered Accountant|Diplom|"
    r"Licenciatura|Grado|Máster|Licence|Doktor)\b"
)
_INST = re.compile(
    r"(university|college|institute|school|academy|icai|universität|hochschule|universidad)", re.I
)


def extract_education(lines: list[str]) -> list[Education]:
    out: list[dict] = []
    for ln in lines:
        if not DEGREE.search(ln) or re.match(r"^\s*(articleship|student teaching)", ln, re.IGNORECASE):
            continue
        ln = re.sub(r"^\s*(?:(?:19|20)\d{2}\s*[-–]\s*(?:19|20)\d{2})\s*\|?\s*", "", ln)
        segs = [s.strip() for s in re.split(r",\s+|\s+[–—|]\s+", ln) if s.strip()]
        deg = segs[0] if segs else ln.strip()
        inst = next((s for s in segs[1:] if _INST.search(s)), "")
        out.append({"degree": deg, "institution": inst})
    for d in out:  # two-column style: degree line followed by institution line
        if not d["institution"]:
            for j, ln in enumerate(lines):
                if d["degree"] in ln and j + 1 < len(lines) and _INST.search(lines[j + 1]):
                    d["institution"] = lines[j + 1].strip()
    return [Education(**d) for d in out[:10]]


# --------------------------------------------------------------------------- seniority


def seniority(titles: list[str], years: float) -> str:
    t = (titles[0] if titles else "").lower()
    if re.search(
        r"\b(chief|vp|vice president|cto|ceo|cfo|coo|director|directora|directeur|directrice|president|"
        r"founder|geschäftsführer\w*|vorstand)\b",
        t,
    ):
        return "executive"
    if re.search(r"\b(head|lead|principal|staff|jefe|jefa|responsable|chef)\b|leiter(in)?\b", t):
        return "lead"
    if re.search(r"\b(intern|internship|trainee|apprentice|praktikant\w*|becario|becaria|stagiaire)\b", t):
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


def _summary(secs: dict[str, list[str]]) -> str:
    lines = [ln.strip() for ln in secs.get("summary", []) if ln.strip()]
    return " ".join(lines)[:400]


def parse_text(text: str, as_of: tuple[int, int] | None = None) -> Profile:
    if as_of is None:
        d = date.today()
        as_of = (d.year, d.month)
    text = split_two_columns(normalise(text))
    secs = sections(text)
    exp_lines = secs.get("experience") or [
        ln for k, v in secs.items() if k not in ("education", "certifications", "skills") for ln in v
    ]
    titles, ranges = extract_experience(exp_lines, as_of)
    years = merged_years(ranges)
    emails = EMAIL.findall(text)
    no_email = EMAIL.sub(" ", text)
    links: list[str] = []
    for m in LINK.finditer(no_email):
        u = re.sub(r"^(https?://)?(www\.)?", "", m.group(0)).rstrip("/.")
        if ("/" in u or not u.lower().startswith("example.com")) and u not in links:
            links.append(u)
    return Profile(
        titles=titles,
        total_years=years,
        seniority=seniority(titles, years),
        skills=extract_skills(text, secs.get("skills", [])),
        industries=extract_industries(text),
        education=extract_education(secs.get("education", [])),
        locations=extract_locations(text),
        links=links[:10],
        email=emails[0] if emails else None,
        summary=_summary(secs),
    )
