"""SQL for the catalog's stage 1: the hard filters as a WHERE clause, and the keyword query as a tsquery.

`filter_sql` is `retrieve.JobMeta.mask` in SQL, over the raw columns with the same normalisations ('unknown' for a
missing workplace / employment type / seniority, '' for a missing country). Private jobs never reach the catalog,
so there is no owner clause. Every survivor is re-checked row-wise by `retrieve.violations` in stage 2, as on the
SQLite path.

`title_tsquery` mirrors `retrieve.fts_query` on the title column only (the slim catalog has no description index):
each target title is the AND of its words (FTS5's NEAR becomes AND), skills are phrases. `relaxed_tsquery` mirrors
`retrieve.fts_relaxed_query`. Lexemes are quoted, so user text cannot inject tsquery operators.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from joblens.ingest.freshness import VISIBLE_DAYS
from joblens.match.retrieve import (
    REGIONS,
    RELAX_MAX_WORDS,
    FeedOptions,
    allowed_countries,
    allowed_seniority,
    wants_internships,
)
from joblens.match.score import title_words
from joblens.profile.models import Preferences, Profile

_TOK = re.compile(r"\w+", re.UNICODE)

WP = "COALESCE(workplace, 'unknown')"
ET = "COALESCE(employment_type, 'unknown')"
SN = "COALESCE(seniority, 'unknown')"
CC = "UPPER(COALESCE(country_code, ''))"


def filter_sql(
    prefs: Preferences,
    *,
    now: datetime | None = None,
    options: FeedOptions | None = None,
) -> tuple[str, list[Any]]:
    """(WHERE clause, params) selecting the jobs that pass every hard filter."""
    now = now or datetime.now(UTC)
    opts = options or FeedOptions()
    days = min(VISIBLE_DAYS, opts.max_age_days or VISIBLE_DAYS)
    where = ["fresh_at >= %s"]
    params: list[Any] = [now - timedelta(days=days)]
    allowed = sorted(allowed_countries(prefs))
    if allowed:
        geo = f"{CC} = ANY(%s)"
        params.append(allowed)
        if prefs.remote_ok:
            words = sorted(k for k, v in REGIONS.items() if v & set(allowed))
            geo = f"({geo} OR ({WP} = 'remote' AND {CC} = '' AND (remote_regions IS NULL OR remote_regions && %s)))"
            params.append(words)
        where.append(geo)
    if opts.remote_only:
        where.append(f"{WP} = 'remote'")
    if prefs.job_types:
        where.append(f"({ET} = 'unknown' OR {ET} = ANY(%s))")
        params.append(list(prefs.job_types))
    sen = allowed_seniority(opts.seniority if opts.seniority is not None else prefs.seniority)
    if sen is not None:
        where.append(f"({SN} = 'unknown' OR {SN} = ANY(%s))")
        params.append(sorted(sen))
    if not wants_internships(prefs, opts):
        where.append(f"{SN} <> 'intern' AND {ET} <> 'internship'")
    if prefs.salary_floor and prefs.salary_currency:
        where.append("NOT (sal_cur = %s AND sal_top IS NOT NULL AND sal_top < %s)")
        params += [prefs.salary_currency.upper(), float(prefs.salary_floor)]
    for word in dict.fromkeys(d.lower().strip() for d in prefs.dealbreakers if d.strip()):
        where.append("strpos(lower(title), %s) = 0 AND strpos(lower(company_name), %s) = 0")
        params += [word, word]
    if opts.source:
        where.append("sources @> %s::jsonb")
        params.append(json.dumps([{"id": opts.source}]))
    return " AND ".join(where), params


KEYWORD_ARMS_MAX = 8


def keyword_arms(prefs: Preferences) -> list[str] | None:
    """The country values the keyword query is split on (DR-036): the allowed countries, and '' (no country: the
    remote jobs filter_sql lets in) when remote is acceptable. Each arm reads the combined country + title index
    `cjobs_cc_title_fts`, so Postgres fetches only rows in that country instead of every title match (India is 4
    percent of the catalog). None when there is no country filter or too many arms: the caller queries once."""
    allowed = sorted(allowed_countries(prefs))
    if not allowed:
        return None
    arms = [*allowed, ""] if prefs.remote_ok else allowed
    return arms if len(arms) <= KEYWORD_ARMS_MAX else None


def _lex(tok: str) -> str:
    return "'" + tok.lower().replace("'", "''") + "'"


def _all(toks: list[str]) -> str:
    return "(" + " & ".join(_lex(t) for t in toks) + ")"


def _phrase(toks: list[str]) -> str:
    return "(" + " <-> ".join(_lex(t) for t in toks) + ")"


def _target_titles(profile: Profile, prefs: Preferences) -> list[str]:
    return list(prefs.target_titles) or list(profile.titles[:3])


def title_tsquery(
    profile: Profile, prefs: Preferences, *, max_titles: int = 5, max_skills: int = 12
) -> str | None:
    clauses: list[str] = []
    seen: set[str] = set()
    for t in _target_titles(profile, prefs)[:max_titles]:
        toks = [x for w in title_words(t) for x in _TOK.findall(w) if len(x) > 1][:6]
        key = " ".join(toks).lower()
        if not toks or key in seen:
            continue
        seen.add(key)
        clauses.append(_all(toks))
    skills: list[str] = []
    for s in profile.skills[:max_skills]:
        toks = _TOK.findall(s.lower())
        if not toks or (len(toks) == 1 and len(toks[0]) < 2):
            continue
        p = _phrase(toks)
        if p not in skills:
            skills.append(p)
    if not clauses:
        return " | ".join(skills) if skills else None
    titles = " | ".join(clauses)
    if not skills:
        return titles
    return f"{titles} | (({titles}) & ({' | '.join(skills)}))"


def title_tsqueries(
    profile: Profile, prefs: Preferences, *, max_titles: int = 5, max_skills: int = 12
) -> tuple[str | None, str | None]:
    """title_tsquery in two parts: (specific, generic), whose OR is the same query.

    A target title that comes down to one word ("Graduate Engineer Trainee" -> engineer) matches tens of
    thousands of titles, and ranking them reads every matching row from the table: 10 to 15 s cold on the free
    tier (DR-036). `specific` holds the titles of two or more words and every title-with-a-skill match; it is
    ranked. `generic` holds the one-word titles; the backend only tops the list up from it, unranked, with a
    LIMIT, which stops after a few hundred rows. One-word matches all share the lowest rank, so the ranked order
    of the rest is unchanged."""
    multi: list[str] = []
    single: list[str] = []
    seen: set[str] = set()
    for t in _target_titles(profile, prefs)[:max_titles]:
        toks = [x for w in title_words(t) for x in _TOK.findall(w) if len(x) > 1][:6]
        key = " ".join(toks).lower()
        if not toks or key in seen:
            continue
        seen.add(key)
        (multi if len(toks) > 1 else single).append(_all(toks))
    skills: list[str] = []
    for s in profile.skills[:max_skills]:
        toks = _TOK.findall(s.lower())
        if not toks or (len(toks) == 1 and len(toks[0]) < 2):
            continue
        p = _phrase(toks)
        if p not in skills:
            skills.append(p)
    if not multi and not single:
        return (" | ".join(skills) if skills else None), None
    parts = list(multi)
    if skills:
        parts.append(f"(({' | '.join(multi + single)}) & ({' | '.join(skills)}))")
    return (" | ".join(parts) or None), (" | ".join(single) or None)


def relaxed_tsquery(profile: Profile, prefs: Preferences, *, max_titles: int = 5) -> str | None:
    words: list[str] = []
    for t in _target_titles(profile, prefs)[:max_titles]:
        for w in title_words(t):
            for x in _TOK.findall(w):
                if len(x) > 1 and x.lower() not in words:
                    words.append(x.lower())
    words = words[:RELAX_MAX_WORDS]
    if len(words) < 2:
        return None
    return " | ".join(f"({_lex(a)} & {_lex(b)})" for i, a in enumerate(words) for b in words[i + 1 :])
