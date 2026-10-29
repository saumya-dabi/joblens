"""Field-by-field merge of the rules profile and the LLM profile, exactly as DR-011 decides:

- titles and seniority from the LLM (rules when the LLM returned none);
- years from the rules, unless the LLM differs by more than 1.5 years (then the rules most likely missed a date
  format, so the LLM value is used);
- skills as the union (LLM first, then rules), de-duplicated through the skills.txt alias map, minus any LLM
  skill whose text, or an alias of it, does not appear in the resume (fabrication guard);
- email and links from the regexes (the rules profile).

Fields DR-011 doesn't name (industries, education, locations, summary) take the LLM value when it has one, else
the rules value, following the spike's recommended design. With no LLM profile the result is the rules profile.
"""

from __future__ import annotations

import re

from joblens.profile.models import Profile
from joblens.profile.rules import canon_skill, skill_terms

YEARS_TOLERANCE = 1.5


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w+#/&.\- ]+", " ", s.lower())).strip()


def skill_key(s: str) -> str:
    c = canon_skill(re.sub(r"\s*\([^)]*\)", "", s))
    return re.sub(r"[^a-z0-9+#/&]+", " ", c.lower()).strip()


def skill_in_text(skill: str, norm_text: str) -> bool:
    """True when the skill, an alias, or its text without a parenthetical appears in the (normalised) resume."""
    candidates = set(skill_terms(skill))
    for c in list(candidates):
        candidates.add(re.sub(r"\s*\([^)]*\)", "", c))  # "Accessibility (WCAG)" -> "Accessibility"
        candidates.update(re.findall(r"\(([^)]+)\)", c))  # ... and "WCAG"
    for c in candidates:
        n = _norm(c)
        if len(n) < 1:
            continue
        variants = {n, n + "s", n[:-1] if n.endswith("s") and len(n) > 3 else n}
        for v in variants:
            if re.search(rf"(?<![\w]){re.escape(v)}(?![\w])", norm_text):
                return True
    return False


def merge(rules: Profile, llm: Profile | None, text: str) -> Profile:
    if llm is None:
        return rules.model_copy(deep=True)
    norm_text = _norm(text)

    ry, ly = rules.total_years, llm.total_years
    # An LLM total of 0 means "not given" (the field defaults to 0), not "no experience": keep the rules value.
    years = ly if ly > 0 and abs(ry - ly) > YEARS_TOLERANCE else ry

    skills: list[str] = []
    seen: set[str] = set()
    for s, from_llm in [(s, True) for s in llm.skills] + [(s, False) for s in rules.skills]:
        k = skill_key(s)
        if not k or k in seen:
            continue
        if from_llm and not skill_in_text(s, norm_text):
            continue  # fabrication guard
        seen.add(k)
        skills.append(s)

    return Profile(
        titles=llm.titles or rules.titles,
        total_years=years,
        seniority=llm.seniority or rules.seniority,
        skills=skills,
        industries=llm.industries or rules.industries,
        education=llm.education or rules.education,
        locations=llm.locations or rules.locations,
        links=rules.links,
        email=rules.email,
        summary=llm.summary or rules.summary,
    )
