"""Stage 2: deterministic 0-100 fit score with a component breakdown and evidence (P4, DR-005).

Every component is a pure function returning 0..1. Unknowns are NEUTRAL (0.5) so a missing salary or applicant
count neither helps nor sinks a job. The score is 100 x the weighted sum:

| component   | weight | what it measures                                                                    |
|-------------|-------:|-------------------------------------------------------------------------------------|
| title       |   0.22 | per target title: 0.65 x dense title similarity (bge cosine rescaled) + 0.35 x token   |
|             |        | overlap, times a recency weight (resume titles: 1.0, 0.9, 0.85, ...); max over targets; |
|             |        | at least TITLE_FROM_SKILLS x the skills component (a differently worded title of a job  |
|             |        | whose text fits the resume: "Business Recruiter" for a "Talent Acquisition Specialist"); |
|             |        | a job whose main title (before " - ...", ", ...", "(...)") is the target title is 1.0    |
| skills      |   0.27 | profile skills found in the job title/description (word-boundary match), saturating at 8, |
|             |        | + PHRASE_WEIGHT x partial credit for paraphrased multi-word skills (content words close  |
|             |        | together), plus/minus SEMANTIC_SHARE x (resume-to-description cosine vs a typical one's) |
| seniority   |   0.17 | 0.6 x seniority band distance + 0.4 x required years ("5+ years") vs the profile's years |
| location    |   0.19 | preferred city 1.0 > remote allowed 0.9 > same state/region 0.75 > same country, city   |
|             |        | not stated 0.6 > same country 0.5 (0.8 when only countries are known) > elsewhere 0.2; |
|             |        | remote with remote_ok=false 0.5                                                      |
| freshness   |   0.07 | exponential decay of the posting age, half-life 21 days                             |
| salary      |   0.04 | annualised top of range vs the floor (same currency only); neutral when unknown      |
| competition |   0.04 | 1 / (1 + applicants / 50) when the applicant count is known; neutral otherwise       |

Weights were recalibrated on the DEV half of the known-item eval (evals/match/DIAGNOSIS.md, run 6): at 0.30 the
title, which saturates for every same-family posting, decided most ties and buried the posting that fits the
resume on skills, description and place.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from joblens.profile.models import SENIORITIES, Preferences, Profile

WEIGHTS: dict[str, float] = {
    "title": 0.22,
    "skills": 0.27,
    "seniority": 0.17,
    "location": 0.19,
    "freshness": 0.07,
    "salary": 0.04,
    "competition": 0.04,
}
NEUTRAL = 0.5
FRESH_HALF_LIFE_DAYS = 21.0
# Resume titles are most recent first; older roles still count but rank a little lower than the current one.
# Titles the user typed as preferences (prefs.target_titles) all weigh 1.0.
TITLE_RECENCY = (1.0, 0.9, 0.85, 0.8, 0.8)
SKILL_SATURATION = 8
# bge-small cosine between titles: unrelated ~0.55-0.65, same role reworded ~0.85+, identical 1.0.
SIM_LO, SIM_HI = 0.62, 0.92
# Skills component = literal skills found + SEMANTIC_SHARE x (semantic - 0.5), where semantic is the
# resume-to-description cosine (bge body vectors) rescaled from BODY_LO..BODY_HI to 0..1. The midpoint 0.70 is the
# typical (median) cosine of a candidate pool, so a job without a body vector yet (no adjustment) is treated like
# a typical candidate: body vectors are a partial backfill and must not decide by their mere presence.
SEMANTIC_SHARE = 0.4
BODY_LO, BODY_HI = 0.60, 0.80
# The title component is at least this share of the skills component.
TITLE_FROM_SKILLS = 0.5
# Location of an onsite/hybrid posting that names only the user's country (city unknown), when the user named
# cities or regions: between a known other city (0.5) and the same state (0.75).
COUNTRY_ONLY = 0.6
PERIOD_TO_YEAR = {"year": 1.0, "month": 12.0, "week": 52.0, "day": 260.0, "hour": 2080.0}

TITLE_STOP = {
    "a", "an", "and", "the", "of", "for", "to", "in", "at", "on", "with", "or", "&", "-", "i", "ii", "iii", "iv",
    "senior", "sr", "junior", "jr", "lead", "principal", "staff", "head", "chief", "associate", "entry", "level",
    "mid", "intern", "internship", "trainee", "remote", "hybrid", "onsite", "m", "w", "d", "f", "x", "all",
    "genders", "full", "time", "part", "contract", "temporary", "new", "grad", "graduate",
}  # fmt: skip
SKILL_ALIASES = {
    "postgresql": ["postgres"], "postgres": ["postgresql"], "javascript": ["js"], "typescript": ["ts"],
    "kubernetes": ["k8s"], "k8s": ["kubernetes"], "machine learning": ["ml"], "golang": ["go"],
    "amazon web services": ["aws"], "aws": ["amazon web services"], "google cloud": ["gcp"], "gcp": ["google cloud"],
    "node.js": ["nodejs", "node"], "nodejs": ["node.js"], "react": ["react.js", "reactjs"], "ci/cd": ["cicd"],
    "microsoft excel": ["excel"], "excel": ["microsoft excel"], "power bi": ["powerbi"],
}  # fmt: skip
_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#.]*")
_YEARS = re.compile(
    r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|to|–)?\s*(?:\d{1,2})?\s*\+?\s*(?:years|yrs|year)(?:'|’)?\s*(?:of\s+)?"
    r"(?:[a-z/&,\- ]{0,40}?)(?:experience|exp\b)",
    re.I,
)


# Seniority words that are also the role noun when they END a title ("Sales Associate", "Team Lead"): kept there.
HEAD_ROLE_WORDS = {"associate", "lead"}
_LEVEL_SUFFIX = {"i", "ii", "iii", "iv", "1", "2", "3"}


_QUALIFIER = re.compile(r"\s[-–|/]\s|,|\(|:")


def title_words(title: str) -> list[str]:
    """Lowercased title words without seniority/stop words, in order. The last word of the main part (before a
    ", ..." / " - ..." / "(...)" qualifier) is kept even when it is a HEAD_ROLE_WORDS word, because there it
    names the role ("Sales Associate, Jewelry" is not "Sales"); elsewhere it is a level ("Associate PM")."""
    low = (title or "").lower()
    main_len = len([t for t in _TOKEN.findall(_QUALIFIER.split(low, maxsplit=1)[0]) if t.strip(".")])
    raw = [t.strip(".") for t in _TOKEN.findall(low)]
    raw = [t for t in raw if t]
    last = min(main_len, len(raw)) - 1
    while last > 0 and raw[last] in _LEVEL_SUFFIX:
        last -= 1
    keep = last if last > 0 and raw[last] in HEAD_ROLE_WORDS and raw[last - 1] not in TITLE_STOP else -1
    return [t for i, t in enumerate(raw) if t not in TITLE_STOP or i == keep]


def title_tokens(title: str) -> set[str]:
    out = set()
    for t in title_words(title):
        out.add(t[:-1] if len(t) > 4 and t.endswith("s") and not t.endswith("ss") else t)
    return out


def main_title_tokens(title: str) -> set[str]:
    """title_tokens of the main part of a title, before a qualifier (" - AI", ", Jewelry", "(Remote)", ": ...")."""
    return title_tokens(_QUALIFIER.split((title or "").lower(), maxsplit=1)[0])


def implied_seniority(years: float) -> str:
    if years < 1:
        return "junior"
    if years < 3:
        return "junior"
    if years < 6:
        return "mid"
    if years < 11:
        return "senior"
    return "lead"


def band(s: str | None) -> int | None:
    return SENIORITIES.index(s) if s in SENIORITIES else None


# ---------------------------------------------------------------------------------------------------------------
# Components (pure)
# ---------------------------------------------------------------------------------------------------------------


def _rescale(sim: float | None) -> float | None:
    if sim is None or math.isnan(float(sim)):
        return None
    return min(1.0, max(0.0, (float(sim) - SIM_LO) / (SIM_HI - SIM_LO)))


def title_fit(
    sim: float | None,
    job_title: str,
    targets: list[set[str]],
    *,
    target_sims: list[float] | None = None,
    weights: list[float] | tuple[float, ...] | None = None,
) -> tuple[float, list[str]]:
    """Per target title: 0.65 x rescaled dense similarity + 0.35 x token overlap, times the target's weight
    (recency); the best target wins. `target_sims` are the per-target cosines; without them `sim` (the max over
    targets) is used for every target. Without any vector the token overlap alone counts. A job whose main title
    (before a qualifier, see main_title_tokens) has exactly the target's words is the same title: the qualifier
    ("Product Manager - AI", "Graphic Designer (Permanent work from home)") only dilutes the title cosine."""
    jt = title_tokens(job_title)
    jm = main_title_tokens(job_title)
    best, matched = 0.0, []
    for i, tt in enumerate(targets):
        w = weights[i] if weights is not None and i < len(weights) else 1.0
        inter = tt & jt if tt else set()
        ov = len(inter) / len(tt) if tt else 0.0
        d = _rescale(target_sims[i] if target_sims is not None and i < len(target_sims) else sim)
        if tt and jm == tt:
            d = 1.0
        fit = w * (ov if d is None else 0.65 * d + 0.35 * ov)
        if fit > best or (not matched and inter and fit >= best):
            best, matched = fit, sorted(inter)
    if not targets:
        d = _rescale(sim)
        return (0.0 if d is None else 0.65 * d), []
    return best, matched


# Paraphrased multi-word skills ("Customer feedback analysis" vs "uses customer feedback to prioritize"): the
# skill's content words, compared by a PHRASE_STEM-letter prefix (optimization/optimizing, onboarding/onboardings),
# must appear close together (within PHRASE_SPAN characters, about one bullet point). A skill whose phrase is not
# found verbatim earns found/k credit when at least max(2, ceil(PHRASE_MIN_SHARE x k)) of its k words are there.
PHRASE_STEM = 5
PHRASE_SPAN = 120
PHRASE_MIN_SHARE = 0.6
# A paraphrase is weaker evidence than the skill's own words: its credit counts this much of a verbatim match.
PHRASE_WEIGHT = 0.5
PHRASE_STOP = {
    "and", "or", "of", "in", "on", "the", "a", "an", "to", "for", "with", "using", "use", "via", "at", "by", "from",
    "based", "skills", "skill", "excellence", "strong", "advanced", "effective", "excellent", "proficiency",
    "knowledge", "experience", "expertise", "best", "high", "level", "one", "two", "three",
}  # fmt: skip
_PHRASE_TOKEN = re.compile(r"[a-z0-9][a-z0-9+#]*")


def phrase_stem(word: str) -> str:
    """Prefix stem of one lowercased word: the first PHRASE_STEM letters; shorter words lose a plural 's'."""
    if len(word) > PHRASE_STEM:
        return word[:PHRASE_STEM]
    return (
        word[:-1] if len(word) == PHRASE_STEM - 1 and word.endswith("s") and not word.endswith("ss") else word
    )


def phrase_stems(skill: str) -> list[str]:
    """Distinct content-word stems of a skill phrase, in order (stop and filler words dropped)."""
    words = [w for w in _PHRASE_TOKEN.findall(skill.lower()) if w not in PHRASE_STOP and len(w) >= 2]
    return list(dict.fromkeys(phrase_stem(w) for w in words))


@dataclass
class SkillMatcher:
    skills: list[str]
    _rx: re.Pattern | None = None
    _short: list[tuple[str, re.Pattern]] = field(default_factory=list)
    _canon: dict[str, str] = field(default_factory=dict)
    _phrases: list[tuple[str, list[str]]] = field(default_factory=list)  # (skill, content stems), multi-word
    _stems: list[str] = field(default_factory=list)  # every content stem of _phrases

    @classmethod
    def build(cls, skills: list[str], cap: int = 40) -> SkillMatcher:
        m = cls(skills=[s for s in skills if s.strip()][:cap])
        alts: list[str] = []
        stems: set[str] = set()
        for s in m.skills:
            low = s.lower().strip()
            if len(low) <= 2 and low.isalpha():
                # "R", "Go", "C": case-sensitive, no word chars or +#./&- around
                pat = re.compile(r"(?<![\w.+#/-])" + re.escape(s.strip()) + r"(?![\w+#&/-])")
                m._short.append((s, pat))
                continue
            for variant in [low, *SKILL_ALIASES.get(low, [])]:
                if len(variant) <= 2:
                    continue
                m._canon.setdefault(variant, s)
                alts.append(re.escape(variant))
            ps = phrase_stems(low)
            if len(ps) >= 2:
                m._phrases.append((s, ps))
                stems.update(ps)
        if alts:
            alts.sort(key=len, reverse=True)
            m._rx = re.compile(r"(?<![a-z0-9])(?:" + "|".join(alts) + r")(?![a-z0-9+#])")
        m._stems = sorted(stems)
        return m

    def find(self, text: str) -> list[str]:
        found: dict[str, None] = {}
        if self._rx is not None:
            low = text.lower()
            for hit in self._rx.finditer(low):
                found.setdefault(self._canon.get(hit.group(0), hit.group(0)), None)
        for s, pat in self._short:
            if pat.search(text):
                found.setdefault(s, None)
        order = {s: i for i, s in enumerate(self.skills)}
        return sorted(found, key=lambda s: order.get(s, 999))

    def find_partial(self, text: str, exclude: Iterable[str] = ()) -> dict[str, float]:
        """Multi-word skills not in `exclude` (the verbatim matches) whose content words appear close together
        in `text` (see PHRASE_SPAN): skill -> credit found/k (0 < credit <= 1)."""
        if not self._stems:
            return {}
        skip = set(exclude)
        todo = [(s, ps) for s, ps in self._phrases if s not in skip]
        if not todo:
            return {}
        hits = _stem_positions(text.lower(), self._stems)
        out: dict[str, float] = {}
        for s, ps in todo:
            need = max(2, math.ceil(PHRASE_MIN_SHARE * len(ps)))
            events = sorted((pos, t) for t in ps for pos in hits.get(t, ()))
            if len({t for _, t in events}) < need:
                continue
            best, lo = 0, 0
            for hi in range(len(events)):
                while events[hi][0] - events[lo][0] > PHRASE_SPAN:
                    lo += 1
                best = max(best, len({t for _, t in events[lo : hi + 1]}))
            if best >= need:
                out[s] = best / len(ps)
        return out


def _stem_positions(low: str, stems: list[str]) -> dict[str, list[int]]:
    """stem -> start offsets of the words in `low` (lowercased text) with that phrase_stem (one str.find scan per
    stem; runs for each of the ~500 candidates of a feed request)."""
    out: dict[str, list[int]] = {}
    n = len(low)
    for t in stems:
        long = len(t) == PHRASE_STEM
        i = low.find(t)
        while i >= 0:
            j = i + len(t)
            if i == 0 or not low[i - 1].isalnum():
                if long:
                    ok = True
                else:  # short stem: the whole word, optionally plural
                    if j < n and low[j] == "s":
                        j += 1
                    ok = j >= n or not low[j].isalnum()
                if ok:
                    out.setdefault(t, []).append(i)
            i = low.find(t, i + 1)
    return out


def skills_fit(matched: list[str], n_skills: int, partial: float = 0.0) -> float:
    """Share of the profile's skills found (saturating at SKILL_SATURATION); `partial` adds the summed credit of
    paraphrased multi-word skills (SkillMatcher.find_partial)."""
    if n_skills <= 0:
        return NEUTRAL
    return min(1.0, (len(matched) + partial) / min(SKILL_SATURATION, n_skills))


def semantic_fit(body_sim: float | None) -> float | None:
    """Rescaled resume-to-description cosine (0..1), None when the job has no body vector."""
    if body_sim is None or math.isnan(float(body_sim)):
        return None
    return min(1.0, max(0.0, (float(body_sim) - BODY_LO) / (BODY_HI - BODY_LO)))


def skills_component(literal: float, semantic: float | None) -> float:
    """Literal skills fit moved up or down by how the description's similarity to the resume compares with a
    typical candidate's (semantic 0.5); unchanged when the job has no body vector."""
    if semantic is None:
        return literal
    return min(1.0, max(0.0, literal + SEMANTIC_SHARE * (semantic - NEUTRAL)))


def required_years(text: str) -> int | None:
    """Smallest plausible 'N+ years ... experience' requirement in the text (1..20), or None."""
    vals = [int(m.group(1)) for m in _YEARS.finditer(text[:8000])]
    vals = [v for v in vals if 1 <= v <= 20]
    return min(vals) if vals else None


def seniority_fit(
    job_seniority: str | None, targets: list[str], req_years: int | None, total_years: float
) -> tuple[float, dict[str, Any]]:
    jb = band(job_seniority)
    tbands = [b for b in (band(t) for t in targets) if b is not None]
    if jb is None or not tbands:
        s_band = NEUTRAL
        dist = None
    else:
        dist = min(abs(jb - t) for t in tbands)
        s_band = {0: 1.0, 1: 0.6, 2: 0.25}.get(dist, 0.0)
    if req_years is None:
        s_years = NEUTRAL
    elif total_years >= req_years:
        s_years = 1.0
    else:
        s_years = max(0.0, 1.0 - 1.5 * (req_years - total_years) / max(req_years, 1))
    return 0.6 * s_band + 0.4 * s_years, {"band_distance": dist, "required_years": req_years}


# ---------------------------------------------------------------------------------------------------------------
# Locations: city aliases, state/province names, and the user's places parsed from "City, ST, Country" strings
# ---------------------------------------------------------------------------------------------------------------

CITY_ALIASES = {
    "new york city": "new york", "nyc": "new york", "sf": "san francisco", "washington dc": "washington", "washington d.c.": "washington",
    "d.c.": "washington", "bangalore": "bengaluru", "bombay": "mumbai", "gurgaon": "gurugram",
    "new delhi": "delhi", "münchen": "munich", "muenchen": "munich", "köln": "cologne", "koeln": "cologne",
    "frankfurt am main": "frankfurt", "greater london": "london", "city of london": "london",
}  # fmt: skip
US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin",
    "WY": "Wyoming", "PR": "Puerto Rico",
}  # fmt: skip
CA_PROVINCES = {
    "AB": "Alberta", "BC": "British Columbia", "MB": "Manitoba", "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador", "NS": "Nova Scotia", "ON": "Ontario", "PE": "Prince Edward Island",
    "QC": "Quebec", "SK": "Saskatchewan",
}  # fmt: skip
AU_STATES = {
    "NSW": "New South Wales", "VIC": "Victoria", "QLD": "Queensland", "WA": "Western Australia",
    "SA": "South Australia", "TAS": "Tasmania", "ACT": "Australian Capital Territory", "NT": "Northern Territory",
}  # fmt: skip
REGION_NAMES = {v.lower() for d in (US_STATES, CA_PROVINCES, AU_STATES) for v in d.values()} | {
    "england", "scotland", "wales", "northern ireland",
}  # fmt: skip
# A region word that is also a big city: "New York, USA" means the city (and therefore the state).
CITY_AND_REGION = {"new york", "washington"}
COUNTRY_WORDS = {
    "usa", "us", "u.s.", "u.s.a.", "united states", "united states of america", "uk", "united kingdom",
    "great britain", "india", "canada", "australia", "germany", "deutschland", "france", "netherlands", "spain",
    "singapore", "ireland", "remote", "anywhere", "worldwide",
}  # fmt: skip


def norm_city(name: str | None) -> str:
    c = re.sub(r"\s+", " ", (name or "").strip().lower()).strip(" .")
    return CITY_ALIASES.get(c, c)


def norm_region(name: str | None, country: str | None = None) -> str:
    """Full lowercase region name for a state/province name or code ("WI" -> "wisconsin"), '' if unknown."""
    r = (name or "").strip().strip(".")
    if not r:
        return ""
    up = r.upper()
    tables = {"US": [US_STATES], "CA": [CA_PROVINCES], "AU": [AU_STATES]}.get(
        (country or "").upper(), [US_STATES, CA_PROVINCES, AU_STATES]
    )
    for t in tables:
        if up in t:
            return t[up].lower()
    low = r.lower()
    return low if low in REGION_NAMES else ""


def place_prefs(locations: list[str]) -> tuple[set[str], set[str]]:
    """(cities, regions) from location strings like "Waukesha, WI, USA", "Massachusetts, USA", "Bengaluru, India".
    The first part is a city unless it is a region name; later parts that are state/province names or codes are
    regions. Country words and "Remote" are ignored."""
    cities: set[str] = set()
    regions: set[str] = set()
    for loc in locations:
        parts = [p.strip() for p in str(loc).split(",") if p.strip()]
        parts = [p for p in parts if p.lower().strip(" .") not in COUNTRY_WORDS]
        if not parts:
            continue
        first = norm_city(parts[0])
        reg_first = norm_region(parts[0]) if len(parts[0]) > 3 else ""
        if reg_first and first not in CITY_AND_REGION:
            regions.add(reg_first)
        elif first and first != "remote":
            cities.add(first)
        for p in parts[1:]:
            r = norm_region(p)
            if r:
                regions.add(r)
    return cities, regions


def _city_rx(cities: set[str]) -> re.Pattern | None:
    names = sorted(
        {c for c in cities if len(c) > 2} | {k for k, v in CITY_ALIASES.items() if v in cities}, key=len
    )
    if not names:
        return None
    return re.compile(r"(?<![a-z])(?:" + "|".join(re.escape(n) for n in reversed(names)) + r")(?![a-z])")


def location_fit(
    job: Mapping[str, Any],
    cities: set[str],
    countries: set[str],
    remote_ok: bool,
    regions: set[str] | frozenset[str] = frozenset(),
    city_rx: re.Pattern | None = None,
) -> tuple[float, str]:
    """Preferred city 1.0; remote and allowed 0.9 (0.5 when remote_ok is false); same state/region 0.75; same
    country 0.5 when the user named cities or regions (0.8 when only countries are known), or COUNTRY_ONLY (0.6)
    when the posting names only the country (no city or region: it may well be in the user's city);
    elsewhere 0.2."""
    if not cities and not countries and not regions:
        return NEUTRAL, "no location preference"
    city = norm_city(job.get("city"))
    cc = (job.get("country_code") or "").upper()
    remote = job.get("workplace") == "remote"
    raw = (job.get("location_raw") or "").lower()
    country_ok = not countries or not cc or cc in countries
    if cities and country_ok and not remote:
        rx = city_rx if city_rx is not None else _city_rx(cities)
        if (city and city in cities) or (rx is not None and rx.search(raw)):
            return 1.0, f"in {job.get('city') or job.get('location_raw')}"
    if remote and (not cc or cc in countries or not countries):
        return (0.9 if remote_ok else 0.5), "remote" + (f" ({cc})" if cc else "")
    if regions and country_ok and norm_region(job.get("region"), cc) in regions:
        return 0.75, f"in {job.get('region')}"
    if cc and cc in countries:
        if not (cities or regions):
            return 0.8, f"in {cc}"
        if not city and not job.get("region"):
            return COUNTRY_ONLY, f"in {cc} (city not stated)"
        return 0.5, f"in {cc}"
    if not countries and not cc:
        return NEUTRAL, "location unknown"
    return 0.2, "outside preferred locations"


def annual_salary(job: Mapping[str, Any]) -> float | None:
    lo, hi = job.get("salary_min"), job.get("salary_max")
    top = max(v for v in (lo, hi) if v is not None) if (lo is not None or hi is not None) else None
    if top is None or top <= 0:
        return None
    mult = PERIOD_TO_YEAR.get((job.get("salary_period") or "year").lower())
    return None if mult is None else float(top) * mult


def salary_fit(job: Mapping[str, Any], floor: int | None, currency: str | None) -> float:
    annual = annual_salary(job)
    if annual is None:
        return NEUTRAL
    if not floor or not currency:
        return 0.6  # transparent pay, no floor to compare with
    if (job.get("salary_currency") or "").upper() != currency.upper():
        return NEUTRAL
    if annual >= floor:
        return 1.0
    return max(0.0, 1.0 - 2.0 * (floor - annual) / floor)


def parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def freshness(fresh_at: str | None, now: datetime) -> tuple[float, float | None]:
    dt = parse_ts(fresh_at)
    if dt is None:
        return NEUTRAL, None
    age = max(0.0, (now - dt).total_seconds() / 86400)
    return 0.5 ** (age / FRESH_HALF_LIFE_DAYS), round(age, 1)


def competition(applicant_count: int | None) -> float:
    if applicant_count is None or applicant_count < 0:
        return NEUTRAL
    return 1.0 / (1.0 + applicant_count / 50.0)


# ---------------------------------------------------------------------------------------------------------------
# Context + combined score
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class ScoreContext:
    target_tokens: list[set[str]]
    matcher: SkillMatcher
    seniority_targets: list[str]
    total_years: float
    cities: set[str]
    countries: set[str]
    remote_ok: bool
    salary_floor: int | None
    salary_currency: str | None
    now: datetime
    regions: set[str] = field(default_factory=set)
    title_weights: tuple[float, ...] | None = None
    city_rx: re.Pattern | None = None


def target_titles(profile: Profile, prefs: Preferences) -> list[str]:
    titles = list(prefs.target_titles) or list(profile.titles[:3])
    return titles[:5]


def target_title_weights(profile: Profile, prefs: Preferences) -> tuple[float, ...]:
    """Weights aligned with target_titles(): 1.0 each for stated targets, TITLE_RECENCY for resume titles."""
    n = len(target_titles(profile, prefs))
    if prefs.target_titles:
        return (1.0,) * n
    return tuple(TITLE_RECENCY[min(i, len(TITLE_RECENCY) - 1)] for i in range(n))


def user_places(profile: Profile, prefs: Preferences) -> tuple[set[str], set[str]]:
    """(cities, regions) the user wants to work in: prefs.locations, else the resume's locations."""
    return place_prefs(list(prefs.locations) or list(profile.locations))


def build_context(profile: Profile, prefs: Preferences, now: datetime | None = None) -> ScoreContext:
    sen = list(prefs.seniority) or (
        [profile.seniority]
        if profile.seniority
        else ([implied_seniority(profile.total_years)] if profile.total_years else [])
    )
    cities, regions = user_places(profile, prefs)
    countries = {c.upper() for c in (*prefs.countries, *prefs.work_authorization)}
    return ScoreContext(
        target_tokens=[title_tokens(t) for t in target_titles(profile, prefs)],
        matcher=SkillMatcher.build(profile.skills),
        seniority_targets=sen,
        total_years=float(profile.total_years or 0.0),
        cities=cities,
        countries=countries,
        remote_ok=prefs.remote_ok,
        salary_floor=prefs.salary_floor,
        salary_currency=prefs.salary_currency,
        now=now or datetime.now(UTC),
        regions=regions,
        title_weights=target_title_weights(profile, prefs),
        city_rx=_city_rx(cities),
    )


def score_job(
    job: Mapping[str, Any],
    ctx: ScoreContext,
    *,
    title_sim: float | None = None,
    target_sims: list[float] | None = None,
    body_sim: float | None = None,
) -> tuple[float, dict[str, float], dict[str, Any]]:
    """(score 0-100, components 0..1, evidence) for one job row (dict with the jobs-table columns).
    `title_sim` is the max title cosine over the target titles; `target_sims` (optional) the per-target ones;
    `body_sim` the resume-to-description cosine (None when the job has no body vector)."""
    title = job.get("title") or ""
    desc = job.get("description_text") or ""
    t_score, t_tokens = title_fit(
        title_sim, title, ctx.target_tokens, target_sims=target_sims, weights=ctx.title_weights
    )
    text = title + "\n" + desc
    matched = ctx.matcher.find(text)
    n_sk = len(ctx.matcher.skills)
    # paraphrases can't add anything once the verbatim matches saturate the component
    partial = ctx.matcher.find_partial(text, matched) if len(matched) < min(SKILL_SATURATION, n_sk) else {}
    s_score = skills_component(
        skills_fit(matched, n_sk, PHRASE_WEIGHT * sum(partial.values())),
        semantic_fit(body_sim),
    )
    title_via_skills = bool(ctx.matcher.skills) and TITLE_FROM_SKILLS * s_score > t_score
    if title_via_skills:
        t_score = TITLE_FROM_SKILLS * s_score
    sen_score, sen_ev = seniority_fit(
        job.get("seniority"), ctx.seniority_targets, required_years(desc), ctx.total_years
    )
    loc_score, loc_ev = location_fit(
        job, ctx.cities, ctx.countries, ctx.remote_ok, regions=ctx.regions, city_rx=ctx.city_rx
    )
    sal_score = salary_fit(job, ctx.salary_floor, ctx.salary_currency)
    fresh_score, age = freshness(job.get("posted_at") or job.get("first_seen_at"), ctx.now)
    comp_score = competition(job.get("applicant_count"))
    components = {
        "title": t_score,
        "skills": s_score,
        "seniority": sen_score,
        "location": loc_score,
        "freshness": fresh_score,
        "salary": sal_score,
        "competition": comp_score,
    }
    components = {k: round(v, 4) for k, v in components.items()}
    total = 100.0 * sum(WEIGHTS[k] * components[k] for k in WEIGHTS)
    evidence = {
        "matched_skills": matched,
        "related_skills": sorted(partial, key=lambda s: -partial[s]),
        "matched_title_tokens": t_tokens,
        "title_via_skills": title_via_skills,
        "title_sim": None if title_sim is None or math.isnan(title_sim) else round(float(title_sim), 4),
        "body_sim": None if body_sim is None or math.isnan(body_sim) else round(float(body_sim), 4),
        "seniority": sen_ev,
        "location": loc_ev,
        "age_days": age,
        "annual_salary": annual_salary(job),
    }
    return round(min(100.0, max(0.0, total)), 2), components, evidence
