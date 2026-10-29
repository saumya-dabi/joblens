"""Stage 2: deterministic 0-100 fit score with a component breakdown and evidence (P4, DR-005).

Every component is a pure function returning 0..1. Unknowns are NEUTRAL (0.5) so a missing salary or applicant
count neither helps nor sinks a job. The score is 100 x the weighted sum:

| component   | weight | what it measures                                                                    |
|-------------|-------:|-------------------------------------------------------------------------------------|
| title       |   0.30 | 0.65 x dense title similarity (bge cosine rescaled) + 0.35 x target-title token overlap |
| skills      |   0.25 | profile skills found in the job title/description (word-boundary match), saturating at 8 |
| seniority   |   0.15 | 0.6 x seniority band distance + 0.4 x required years ("5+ years") vs the profile's years |
| location    |   0.10 | preferred city > remote allowed > preferred country > elsewhere                      |
| freshness   |   0.10 | exponential decay of the posting age, half-life 14 days                             |
| salary      |   0.05 | annualised top of range vs the floor (same currency only); neutral when unknown      |
| competition |   0.05 | 1 / (1 + applicants / 50) when the applicant count is known; neutral otherwise       |
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from joblens.profile.models import SENIORITIES, Preferences, Profile

WEIGHTS: dict[str, float] = {
    "title": 0.30,
    "skills": 0.25,
    "seniority": 0.15,
    "location": 0.10,
    "freshness": 0.10,
    "salary": 0.05,
    "competition": 0.05,
}
NEUTRAL = 0.5
FRESH_HALF_LIFE_DAYS = 14.0
SKILL_SATURATION = 8
# bge-small cosine between titles: unrelated ~0.55-0.65, same role reworded ~0.85+, identical 1.0.
SIM_LO, SIM_HI = 0.62, 0.92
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


def title_tokens(title: str) -> set[str]:
    out = set()
    for t in _TOKEN.findall((title or "").lower()):
        t = t.strip(".")
        if t and t not in TITLE_STOP:
            out.add(t[:-1] if len(t) > 4 and t.endswith("s") and not t.endswith("ss") else t)
    return out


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


def title_fit(sim: float | None, job_title: str, targets: list[set[str]]) -> tuple[float, list[str]]:
    """Dense title similarity (rescaled) blended with the best token overlap against any target title."""
    jt = title_tokens(job_title)
    best, matched = 0.0, []
    for tt in targets:
        if not tt:
            continue
        inter = tt & jt
        ov = len(inter) / len(tt)
        if ov > best:
            best, matched = ov, sorted(inter)
    if sim is None or (isinstance(sim, float) and math.isnan(sim)):
        return best, matched
    dense = min(1.0, max(0.0, (sim - SIM_LO) / (SIM_HI - SIM_LO)))
    return 0.65 * dense + 0.35 * best, matched


@dataclass
class SkillMatcher:
    skills: list[str]
    _rx: re.Pattern | None = None
    _short: list[tuple[str, re.Pattern]] = field(default_factory=list)
    _canon: dict[str, str] = field(default_factory=dict)

    @classmethod
    def build(cls, skills: list[str], cap: int = 40) -> SkillMatcher:
        m = cls(skills=[s for s in skills if s.strip()][:cap])
        alts: list[str] = []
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
        if alts:
            alts.sort(key=len, reverse=True)
            m._rx = re.compile(r"(?<![a-z0-9])(?:" + "|".join(alts) + r")(?![a-z0-9+#])")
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


def skills_fit(matched: list[str], n_skills: int) -> float:
    if n_skills <= 0:
        return NEUTRAL
    return min(1.0, len(matched) / min(SKILL_SATURATION, n_skills))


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


def location_fit(
    job: Mapping[str, Any], cities: set[str], countries: set[str], remote_ok: bool
) -> tuple[float, str]:
    if not cities and not countries:
        return NEUTRAL, "no location preference"
    city = (job.get("city") or "").strip().lower()
    cc = (job.get("country_code") or "").upper()
    remote = job.get("workplace") == "remote"
    raw = (job.get("location_raw") or "").lower()
    if city and city in cities and (not countries or not cc or cc in countries):
        return 1.0, f"in {job.get('city')}"
    if not city and cities and any(c and c in raw for c in cities):
        return 1.0, f"in {job.get('location_raw')}"
    if remote and (not cc or cc in countries or not countries):
        return (0.9 if remote_ok else 0.6), "remote" + (f" ({cc})" if cc else "")
    if cc and cc in countries:
        return 0.7, f"in {cc}"
    return 0.3, "outside preferred locations"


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


def target_titles(profile: Profile, prefs: Preferences) -> list[str]:
    titles = list(prefs.target_titles) or list(profile.titles[:3])
    return titles[:5]


def build_context(profile: Profile, prefs: Preferences, now: datetime | None = None) -> ScoreContext:
    sen = list(prefs.seniority) or (
        [profile.seniority]
        if profile.seniority
        else ([implied_seniority(profile.total_years)] if profile.total_years else [])
    )
    locs = list(prefs.locations) or list(profile.locations)
    cities = {loc.split(",")[0].strip().lower() for loc in locs if loc.strip()}
    cities.discard("remote")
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
    )


def score_job(
    job: Mapping[str, Any], ctx: ScoreContext, *, title_sim: float | None = None
) -> tuple[float, dict[str, float], dict[str, Any]]:
    """(score 0-100, components 0..1, evidence) for one job row (dict with the jobs-table columns)."""
    title = job.get("title") or ""
    desc = job.get("description_text") or ""
    t_score, t_tokens = title_fit(title_sim, title, ctx.target_tokens)
    matched = ctx.matcher.find(title + "\n" + desc)
    s_score = skills_fit(matched, len(ctx.matcher.skills))
    sen_score, sen_ev = seniority_fit(
        job.get("seniority"), ctx.seniority_targets, required_years(desc), ctx.total_years
    )
    loc_score, loc_ev = location_fit(job, ctx.cities, ctx.countries, ctx.remote_ok)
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
        "matched_title_tokens": t_tokens,
        "title_sim": None if title_sim is None or math.isnan(title_sim) else round(float(title_sim), 4),
        "seniority": sen_ev,
        "location": loc_ev,
        "age_days": age,
        "annual_salary": annual_salary(job),
    }
    return round(min(100.0, max(0.0, total)), 2), components, evidence
