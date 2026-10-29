"""JD Fit Engine (P4 stage 3), ported from the JD Fit Engine (github.com/saumya-dabi, ai-portfolio/jdfit, MIT).

Pipeline for one job:
1. extract_requirements: one JSON-mode LLM call turns the job text into 6-14 atomic requirements, each must/nice
   with a category. The prompt depends only on the job title and text, so llm_cache (sha256(model + prompt))
   caches it per job text and every resume reuses it.
2. match_requirements: one LLM call judges every requirement against the numbered resume lines as strong, partial
   or none, citing line ids.
3. validate (deterministic, never trusts the model):
   - Rule A (id): credit (strong/partial) needs at least one cited id that exists in the resume. Otherwise the
     verdict becomes 'gap' and the reason says why.
   - Rule B (overlap): a cited line only counts if it shares at least one meaningful token with the requirement.
     The line's text and its section/role header both count. Tokens are lower-cased words minus stopwords and
     generic hiring words ('experience', 'years', 'strong', ...); two tokens match when they are equal, when
     they share a 5-char prefix (4 for 4-letter words: 'manager'/'management', 'data'/'database'), when they are
     known irregular forms ('led'/'lead'), when an abbreviation expands to it ('pm' -> 'product',
     'manager'), or when both belong to the same synonym group in SYNONYMS ('llm' and
     'genai', 'sql' and 'analytics'). Lines failing the check are dropped from the evidence; if none remain,
     credit is revoked. This is a sanity floor that catches citations of unrelated lines; it is deliberately
     lenient, so it doesn't second-guess transferable evidence (known leniency: prefixes can collide, e.g.
     'marketing'/'marketplace'; the model's verdict still has to be strong or partial).
4. score: must-haves weigh 2, nice-to-haves 1; strong earns 1, partial 0.5, gap 0. One must-have gap caps the
   score at 69, two or more at 49. Bands: High >= 70, Medium 50-69, Low < 50.

fabrication_check is kept for future resume tailoring: numbers in a rewrite that are not in its source line.
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from joblens.llm import LLMClient
from joblens.match.jdfit.lines import ResumeLine

PROMPT_VERSION = "jdfit-v3"
MAX_JD_CHARS = 12_000
MIN_REQS, MAX_REQS = 1, 14

WEIGHT = {"must": 2.0, "nice": 1.0}
CREDIT = {"strong": 1.0, "partial": 0.5, "gap": 0.0}
CAP_ONE_GAP, CAP_MULTI_GAP = 69, 49
CATEGORIES = ("domain", "technical", "product_craft", "leadership", "experience", "education", "other")

EXTRACT_PROMPT = """Extract the hiring requirements from a job description. Return ONLY JSON of this shape:
{{"requirements": [{{"id": "R1", "text": "one atomic requirement, under 15 words", "priority": "must" | "nice",
"category": one of {categories}}}]}}

Rules:
- Make each requirement atomic (one skill, experience or qualification each), 6 to 14 in total. Keep
  alternatives together as ONE requirement: "Mixpanel/PostHog/Amplitude" or "Python or SQL" is one requirement
  that any of the options satisfies, never one requirement per option.
- Requirements describe the candidate. The hiring company's own industry, product or stage (e.g. "D2C consumer
  brand", "Series B startup") is not a requirement unless the JD explicitly asks for that background.
- 'must' only for explicitly required or core items (must have, required, you have, minimum); 'nice' for
  preferred, bonus or plus items.
- If the description lists no explicit requirements, derive the core ones from the responsibilities and mark at
  most 6 of them 'must'.
- Skip generic soft skills and personality traits a resume cannot evidence ("good communication skills",
  "self-starter", "passion for games", "thrives in a fast-paced environment"). Keep concrete interpersonal duties
  that work history can show ("client-facing communication", "stakeholder management", "managing a team of PMs").
- Keep years of experience inside the requirement text (e.g. "3+ years of product management").
- Ignore perks, salary, company boilerplate, benefits and EEO text. Use ids R1, R2, ...

JOB TITLE: {title}
JOB DESCRIPTION:
<<<
{jd}
>>>"""

MATCH_PROMPT = """You are a strict, fair hiring screener. For each requirement, judge whether the numbered resume
lines PROVE it. Return ONLY JSON of this shape:
{{"matches": [{{"req_id": "R1", "strength": "strong" | "partial" | "none", "evidence_ids": ["L3"],
"reason": "under 25 words"}}]}}

Rules:
- strong: a resume line directly demonstrates it.
- partial: adjacent or transferable evidence in the same area (similar domain, smaller scale, implied skill).
  Generic teamwork, collaboration or "cross-functional" lines are not partial evidence for a specific function
  or domain (e.g. performance marketing, credit risk, hardware) the resume never mentions.
- none: no evidence. Do not give credit for a skills-list keyword alone when the requirement is about years or
  domain depth.
- For years-of-experience requirements: {years_note} Compare honestly; cite the dated role lines.
- Cite evidence_ids from the resume line ids only (L1, L2, ...), the line(s) whose words support the verdict.
  Cite nothing for 'none'.
- Return one entry per requirement.

REQUIREMENTS:
{requirements}

RESUME LINES:
{resume}"""


# ---------------------------------------------------------------------------------------------- data


@dataclass
class Requirement:
    id: str
    text: str
    must: bool
    category: str
    verdict: str = "gap"  # strong | partial | gap
    evidence_line_id: str | None = None
    evidence_text: str | None = None
    reason: str = ""
    revoked: str | None = None  # None | 'no_valid_id' | 'no_overlap'

    def public(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "must": self.must,
            "category": self.category,
            "verdict": self.verdict,
            "evidence_line_id": self.evidence_line_id,
            "evidence_text": self.evidence_text,
            "reason": self.reason,
        }


@dataclass
class Analysis:
    score: int
    band: str
    capped: bool
    must_gaps: list[str]
    requirements: list[Requirement]
    models: list[str] = field(default_factory=list)
    cached: bool = False
    revocations: dict[str, int] = field(default_factory=dict)
    raw_uncited_credit: int = (
        0  # credit the model gave without a valid, overlapping citation (before validation)
    )


# ---------------------------------------------------------------------------------------------- tokens

STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "by",
        "can",
        "could",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "having",
        "he",
        "her",
        "his",
        "how",
        "i",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "our",
        "she",
        "so",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "under",
        "up",
        "us",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "within",
        "without",
        "you",
        "your",
        "yours",
        "via",
        "per",
        "etc",
        "e.g",
        "i.e",
        "plus",
        "also",
        "any",
        "all",
        "both",
        "each",
        "other",
        "more",
        "most",
        "own",
        "same",
        "some",
        "very",
        "just",
        "only",
        "over",
        "across",
        "about",
        "after",
        "before",
        "between",
    ]
)
GENERIC = frozenset(
    [
        "experience",
        "experienced",
        "experiences",
        "year",
        "years",
        "yr",
        "yrs",
        "strong",
        "ability",
        "able",
        "skill",
        "skills",
        "skilled",
        "knowledge",
        "working",
        "work",
        "worked",
        "works",
        "proven",
        "track",
        "record",
        "deep",
        "good",
        "great",
        "excellent",
        "familiarity",
        "familiar",
        "comfort",
        "comfortable",
        "hands-on",
        "hands",
        "using",
        "use",
        "used",
        "including",
        "include",
        "related",
        "relevant",
        "least",
        "minimum",
        "preferred",
        "required",
        "requirement",
        "requirements",
        "must",
        "nice",
        "bonus",
        "background",
        "understanding",
        "demonstrated",
        "solid",
        "environment",
        "environments",
        "role",
        "roles",
        "candidate",
        "ideal",
        "similar",
        "equivalent",
        "field",
        "fields",
        "high",
        "level",
        "levels",
        "new",
        "well",
        "ideally",
        "someone",
        "things",
        "thing",
        "way",
        "ways",
        "like",
        "least",
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
    ]
)
ABBREV = {
    "pm": ("product", "manager"),
    "pms": ("product", "manager"),
    "tpm": ("technical", "product", "manager"),
    "apm": ("product", "manager"),
    "ml": ("machine", "learning"),
    "ux": ("user", "design"),
    "ui": ("interface", "design"),
    "qa": ("quality", "testing"),
    "gtm": ("market", "launch"),
    "kpi": ("metrics",),
    "kpis": ("metrics",),
    "e-commerce": ("ecommerce",),
}
IRREGULAR = {
    "led": "lead",
    "leading": "lead",
    "leader": "lead",
    "built": "build",
    "ran": "run",
    "wrote": "write",
    "written": "write",
    "drove": "drive",
    "driven": "drive",
    "grew": "grow",
    "grown": "grow",
    "won": "win",
    "taught": "teach",
    "sold": "sell",
    "spoke": "speak",
    "met": "meet",
    "chose": "choose",
}
SYNONYMS: tuple[frozenset[str], ...] = tuple(
    frozenset(g.split())
    for g in (
        "ai genai llm llms rag gpt openai copilot chatbot generative gemini claude nlp ml machine-learning "
        "artificial machine agentic agent agents prompt prompts embeddings vector pgvector",
        "sql analytics analysis analyse analyze metabase amplitude mixpanel posthog looker tableau data metrics "
        "funnel funnels cohort cohorts dashboard dashboards bigquery",
        "lead manage managed managing manager management mentor mentored pod pods team teams cross-functional "
        "stakeholder stakeholders head",
        "a/b ab experiment experiments experimentation experimental test tests testing",
        "api apis rest webhook webhooks backend platform platforms integration integrations sdk microservices",
        "aws gcp azure lambda s3 cloud",
        "market markets competitive competitor competitors research sizing benchmark",
        "client clients customer customers stakeholder",
        "retention repeat rebooking churn recurring lifecycle engagement",
        "marketplace marketplaces supply partner partners two-sided gig",
        "roadmap roadmaps roadmapping planning strategy strategic okr okrs prioritise prioritize",
        "fintech lending credit payment payments invoicing invoice billing collections banking finance nbfc "
        "underwriting",
        "spec specs specification specifications prd prds documentation",
        "consulting consultant consultants advisory",
        "degree bachelor bachelors b.e b.tech btech b.s bsc master masters ms m.s msc mba phd doctorate",
        "ship shipped launch launched release released production deliver delivered",
        "migration migrate migrated migrating",
        "quality incentive incentives penalty penalties payout payouts rewards",
        "growth acquisition activation conversion",
        "python pandas javascript typescript java go golang swift kotlin",
        "mobile ios android app apps",
        "code coding programming software developer engineer engineering computer python",
        "prototype prototypes prototyping figma wireframe wireframes mockup mockups",
    )
)
_TOKEN = re.compile(r"[a-z][a-z0-9+#/.\-]*[a-z0-9+#]|[a-z]{2}")


def _norm(tok: str) -> str:
    tok = tok.strip(".-/")
    return IRREGULAR.get(tok, tok)


def tokens(text: str) -> set[str]:
    out = set()
    for raw in _TOKEN.findall((text or "").lower()):
        parts = {raw, *re.split(r"[/\-.]", raw)} if any(c in raw for c in "/-.") else {raw}
        for p in parts:
            p = _norm(p)
            if len(p) >= 2 and p not in STOPWORDS and p not in GENERIC and not p.isdigit():
                out.add(p)
                out.update(ABBREV.get(p, ()))
    return out


def _syn_groups(tok: str) -> set[int]:
    return {i for i, g in enumerate(SYNONYMS) if tok in g}


def _tok_match(a: str, b: str) -> bool:
    if a == b:
        return True
    n = min(len(a), len(b))
    if n >= 4 and a[: min(5, n)] == b[: min(5, n)]:
        return True
    return bool(_syn_groups(a) & _syn_groups(b))


def shares_meaningful_token(requirement: str, line: str) -> bool:
    """Rule B: does the cited line (text plus its section header) share a meaningful token with the requirement?"""
    rt, lt = tokens(requirement), tokens(line)
    return any(_tok_match(a, b) for a in rt for b in lt)


# ---------------------------------------------------------------------------------------------- prompts


def build_extract_prompt(title: str, jd: str) -> str:
    return EXTRACT_PROMPT.format(
        categories=" | ".join(CATEGORIES),
        title=(title or "").strip()[:200],
        jd=(jd or "").strip()[:MAX_JD_CHARS],
    )


def build_match_prompt(
    reqs: list[Requirement], lines: list[ResumeLine], candidate_years: float | None, as_of: str
) -> str:
    if candidate_years is not None:
        years_note = (
            f"the candidate has about {candidate_years:.1f} years of full-time work experience in total."
        )
    else:
        years_note = f"today is {as_of}; work out the candidate's full-time years from the dated roles."
    rq = "\n".join(f"{r.id} ({'must' if r.must else 'nice'}, {r.category}): {r.text}" for r in reqs)
    resume = "\n".join(f"[{ln.id}] ({ln.section}) {ln.text}" for ln in lines)
    return MATCH_PROMPT.format(years_note=years_note, requirements=rq, resume=resume)


def _valid_extract(data: Any) -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("requirements"), list):
        return False
    good = [r for r in data["requirements"] if isinstance(r, dict) and str(r.get("text") or "").strip()]
    return len(good) >= MIN_REQS


def _valid_match(data: Any) -> bool:
    return isinstance(data, dict) and isinstance(data.get("matches"), list)


def parse_requirements(data: dict[str, Any]) -> list[Requirement]:
    out: list[Requirement] = []
    seen: set[str] = set()
    for r in data.get("requirements", []):
        if not isinstance(r, dict):
            continue
        text = re.sub(r"\s+", " ", str(r.get("text") or "")).strip()[:200]
        if not text or text.lower() in seen:
            continue
        seen.add(text.lower())
        cat = str(r.get("category") or "other").strip().lower()
        out.append(
            Requirement(
                id=f"R{len(out) + 1}",
                text=text,
                must=str(r.get("priority") or "").strip().lower() == "must",
                category=cat if cat in CATEGORIES else ("technical" if cat == "ai_technical" else "other"),
            )
        )
        if len(out) >= MAX_REQS:
            break
    return out


# ---------------------------------------------------------------------------------------------- validation


def validate_matches(
    reqs: list[Requirement],
    matches: list[dict[str, Any]],
    lines: list[ResumeLine],
    *,
    original_ids: list[str],
) -> tuple[list[Requirement], int]:
    """Apply the model's verdicts to `reqs` under rules A and B. `original_ids` maps position -> the id the model
    saw (always R1..Rn here). Returns (requirements, credit the model gave that validation revoked)."""
    by_line = {ln.id: ln for ln in lines}
    by_req: dict[str, dict[str, Any]] = {}
    for m in matches:
        if isinstance(m, dict) and m.get("req_id") is not None:
            by_req.setdefault(str(m["req_id"]).strip(), m)
    revoked = 0
    for req, rid in zip(reqs, original_ids, strict=True):
        m = by_req.get(rid)
        if m is None:
            req.verdict, req.reason = "gap", "not assessed"
            continue
        strength = str(m.get("strength") or "none").strip().lower()
        verdict = {"strong": "strong", "partial": "partial"}.get(strength, "gap")
        reason = re.sub(r"\s+", " ", str(m.get("reason") or "")).strip()[:300]
        ids = m.get("evidence_ids") or []
        if isinstance(ids, str):
            ids = [ids]
        cited = [str(i).strip().strip("[]") for i in ids if str(i).strip()]
        valid = [i for i in cited if i in by_line]
        overlapping = [
            i for i in valid if shares_meaningful_token(req.text, f"{by_line[i].section} {by_line[i].text}")
        ]
        if verdict != "gap":
            if not valid:
                req.revoked = "no_valid_id"
            elif not overlapping:
                req.revoked = "no_overlap"
            if req.revoked:
                revoked += 1
                verdict = "gap"
                reason = f"credit revoked ({req.revoked.replace('_', ' ')}): {reason}"[:300]
        req.verdict, req.reason = verdict, reason
        if verdict != "gap":
            ln = by_line[overlapping[0]]
            req.evidence_line_id, req.evidence_text = ln.id, ln.text
        else:
            req.evidence_line_id = req.evidence_text = None
    return reqs, revoked


# ---------------------------------------------------------------------------------------------- scoring


def band_for(score: float) -> str:
    return "High" if score >= 70 else "Medium" if score >= 50 else "Low"


def score_requirements(reqs: list[Requirement]) -> tuple[int, str, bool, list[str]]:
    """(score 0-100, band, capped, must-have gap texts)."""
    total = sum(WEIGHT["must" if r.must else "nice"] for r in reqs) or 1.0
    got = sum(WEIGHT["must" if r.must else "nice"] * CREDIT[r.verdict] for r in reqs)
    raw = round(100 * got / total)
    must_gaps = [r.text for r in reqs if r.must and r.verdict == "gap"]
    cap = 100 if not must_gaps else (CAP_ONE_GAP if len(must_gaps) == 1 else CAP_MULTI_GAP)
    score = min(raw, cap)
    return score, band_for(score), score < raw, must_gaps


# ---------------------------------------------------------------------------------------------- LLM steps


def extract_requirements(
    client: LLMClient,
    title: str,
    jd: str,
    *,
    conn: sqlite3.Connection | Any | None = None,
    deadline_s: float = 60.0,
) -> tuple[list[Requirement], str, bool] | None:
    """(requirements, model, cached) or None when the LLM is unavailable. Cached in llm_cache (kind 'jdfit_req')."""
    res = client.complete_json(
        build_extract_prompt(title, jd),
        conn=conn,
        kind="jdfit_req",
        validate=_valid_extract,
        deadline_s=deadline_s,
    )
    if res is None:
        return None
    reqs = parse_requirements(res.data)
    return (reqs, res.model, res.cached) if reqs else None


def analyse(
    client: LLMClient,
    title: str,
    jd: str,
    lines: list[ResumeLine],
    *,
    conn: sqlite3.Connection | Any | None = None,
    candidate_years: float | None = None,
    deadline: float | None = None,
    as_of: str | None = None,
    min_call_s: float = 5.0,
) -> Analysis | None:
    """Extract, match, validate, score. None when the LLM is unavailable or the deadline (time.monotonic())
    leaves less than `min_call_s` before a call. Match prompts hold resume text, so they are cached as kind
    'profile' (purged with guest data after 24 h)."""

    def remaining() -> float:
        return 100.0 if deadline is None else deadline - time.monotonic()

    if not lines or not (jd or "").strip() or remaining() < min_call_s:
        return None
    ext = extract_requirements(client, title, jd, conn=conn, deadline_s=max(remaining() - min_call_s, 0.1))
    if ext is None or remaining() < min_call_s:
        return None
    reqs, m1, c1 = ext
    ids = [r.id for r in reqs]
    as_of = as_of or date.today().strftime("%Y-%m")
    res = client.complete_json(
        build_match_prompt(reqs, lines, candidate_years, as_of),
        conn=conn,
        kind="profile",
        validate=_valid_match,
        deadline_s=max(remaining() - min_call_s, 0.1),
    )
    if res is None:
        return None
    reqs, revoked = validate_matches(reqs, res.data["matches"], lines, original_ids=ids)
    score, band, capped, must_gaps = score_requirements(reqs)
    rev = {"no_valid_id": 0, "no_overlap": 0}
    for r in reqs:
        if r.revoked:
            rev[r.revoked] += 1
    return Analysis(
        score=score,
        band=band,
        capped=capped,
        must_gaps=must_gaps,
        requirements=reqs,
        models=sorted({m1, res.model}),
        cached=c1 and res.cached,
        revocations=rev,
        raw_uncited_credit=revoked,
    )


# ---------------------------------------------------------------------------------------------- tailoring guard

NUM = re.compile(r"\d+(?:[.,]\d+)?")


def _nums(s: str) -> set[str]:
    return {n.replace(",", "") for n in NUM.findall(s or "")}


def fabrication_check(rewrite: str, source: str) -> list[str]:
    """Numbers in a tailored rewrite that do not exist in its source line: likely fabrication."""
    return sorted(_nums(rewrite) - _nums(source))
