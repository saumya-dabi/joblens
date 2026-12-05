"""LLM resume parser (DR-011 background step), ported from spikes/003-resume-parsing/parse_llm.py onto joblens.llm.

One JSON-mode prompt carrying the JSON Schema, the rules and an explicit `as_of` month. The answer is validated
into a Profile; a structurally wrong answer rotates to the next model. Responses are cached in llm_cache
(kind='profile'), which the 24 h guest retention purge also clears.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any

from joblens.llm import LLMClient
from joblens.profile.models import SENIORITIES, Profile

PROMPT_VERSION = "p3-v1"
MAX_RESUME_CHARS = 24_000

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "titles": {
            "type": "array",
            "items": {"type": "string"},
            "description": "job titles held, most recent first, as written (no company names)",
        },
        "total_years_experience": {"type": "number"},
        "seniority": {"type": "string", "enum": list(SENIORITIES)},
        "skills": {"type": "array", "items": {"type": "string"}},
        "industries": {"type": "array", "items": {"type": "string"}},
        "education": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"degree": {"type": "string"}, "institution": {"type": "string"}},
            },
        },
        "locations": {"type": "array", "items": {"type": "string"}},
        "links": {"type": "array", "items": {"type": "string"}},
        "email": {"type": ["string", "null"]},
        "summary": {"type": "string", "description": "one or two sentences, third person, no PII"},
    },
    "required": [
        "titles", "total_years_experience", "seniority", "skills", "industries", "education", "locations",
        "links", "email", "summary",
    ],
}  # fmt: skip

PROMPT = """You extract a structured candidate profile from a resume. Return ONLY JSON matching this JSON Schema:
{schema}

Rules:
- Today is {as_of}. Treat "Present"/"current"/"heute"/"actualidad" as {as_of}.
- titles: every job title in work experience, most recent first, without company or location. Keep the language
  the resume uses.
- total_years_experience: sum of paid work-experience date ranges, in years with one decimal. Merge overlapping
  ranges. A year-only range like "2016 - 2018" runs from January of the first year to December of the last.
  Exclude career breaks, education, and articleship, student teaching or training listed under education. Do not
  trust a self-reported total if the dates disagree.
- seniority: one of intern, junior, mid, senior, lead, executive, judged from the most recent title and years.
  "Head", "Lead", "Principal", team leads -> lead; Director/VP/C-level -> executive; plain titles with <2y junior,
  2-7y mid, 7y+ senior.
- skills: concrete skills, tools, methods and certifications the resume explicitly mentions (skills section AND
  experience bullets), using the resume's own words or the short canonical name (e.g. "AWS", "A/B Testing",
  "Epic EHR"). No soft skills. Never add a skill that is not written in the resume.
- links: URLs/profiles without scheme or www. locations: "City, Region, Country" where possible.
- summary: one or two neutral sentences about the candidate's career, without names or contact details.
- Never invent facts not in the text.

RESUME:
<<<
{text}
>>>"""


def build_prompt(text: str, as_of: tuple[int, int]) -> str:
    return PROMPT.format(
        schema=json.dumps(SCHEMA),
        as_of=f"{as_of[0]}-{as_of[1]:02d}",
        text=text[:MAX_RESUME_CHARS],
    )


def _valid(data: Any) -> bool:
    return (
        isinstance(data, dict)
        and isinstance(data.get("titles"), list)
        and isinstance(data.get("skills"), list)
    )


def parse_with_llm(
    text: str,
    client: LLMClient,
    *,
    conn: sqlite3.Connection | None = None,
    as_of: tuple[int, int] | None = None,
    deadline_s: float | None = None,
) -> tuple[Profile | None, dict[str, Any]]:
    """(profile, meta). profile is None when the LLM is disabled or every model failed; meta never holds text.
    `deadline_s` bounds the whole chain (a serverless step, DR-034); None keeps the client's default."""
    if as_of is None:
        d = date.today()
        as_of = (d.year, d.month)
    limit = {} if deadline_s is None else {"deadline_s": deadline_s}
    res = client.complete_json(build_prompt(text, as_of), conn=conn, kind="profile", validate=_valid, **limit)
    if res is None:
        return None, {"model": None, "prompt_version": PROMPT_VERSION}
    meta = {
        "model": res.model,
        "cached": res.cached,
        "latency_ms": res.latency_ms,
        "cache_key": res.cache_key,
        "prompt_version": PROMPT_VERSION,
        "rotations": len(res.errors),
    }
    try:
        return Profile.model_validate(res.data), meta
    except ValueError:
        return None, meta | {"model": None, "error": "invalid profile"}
