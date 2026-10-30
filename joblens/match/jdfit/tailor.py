"""JD Fit tailoring: the top 5 resume lines rewritten in the job's vocabulary, and one honest talking point per gap.

Ported from the JD Fit Engine's tailor() (github.com/saumya-dabi, ai-portfolio/jdfit, MIT), with two changes: the
lines to rewrite are chosen deterministically (the model only rewrites them), and gap talking points are guarded
and backed by a rule-based template, so every gap has exactly one point even without the LLM.

1. select_lines (deterministic): the K (5) resume lines most relevant to the job's must-haves. A line earns weight
   for each requirement it is cited as evidence for (must-haves far above nice-to-haves, strong above partial),
   plus meaningful-token overlap (engine.tokens / the rule-B matcher) with the must-have texts (double) and with
   all requirement texts. Without requirements (no AI), overlap with the job text is used. Skills, education and
   certification lines are down-weighted: they are lists, not bullets to rewrite.
2. tailor: ONE JSON-mode LLM call rewrites those lines and drafts a talking point per gap requirement. The prompt
   holds resume text, so it is cached as llm_cache kind 'profile' (purged with guest data).
3. guard (deterministic; the LLM never grades its own honesty):
   - a rewrite with any number that is not in its source line (engine.fabrication_check) is REJECTED: the report
     shows the original line and says why. Empty or overlong rewrites are rejected too; rewrites for line ids
     outside the selection are ignored.
   - a gap point is kept only for a requirement whose verdict is 'gap'. A point with a number that is neither in
     the requirement nor in the resume ("0 to 1" and line ids aside), or a first-person experience claim ("I have
     led", "my experience in"), is replaced by the rule-based template; gaps the model skipped get it too.

TAILOR_VERSION names this prompt. It is separate from engine.PROMPT_VERSION (requirement extraction and matching):
changing this prompt changes its llm_cache key by itself, and match_cache rows don't depend on it.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Any

from joblens.llm import LLMClient
from joblens.match.jdfit.engine import _tok_match, fabrication_check, tokens
from joblens.match.jdfit.lines import ResumeLine

TAILOR_VERSION = "tailor-v1"
TOP_K = 5
MAX_REWRITE_WORDS = 60
MAX_POINT_CHARS = 600
MAX_CONTEXT_LINES = 40
LIST_SECTION = re.compile(r"skill|education|certif|language|interest|award|tool", re.IGNORECASE)

TAILOR_PROMPT = """You help a candidate tailor their OWN resume to one job. Return ONLY JSON of this shape:
{{"bullets": [{{"line_id": "L3", "rewrite": "..."}}], "gap_points": [{{"gap_id": "G1", "point": "..."}}]}}

Bullets: rewrite each resume line listed under REWRITE so it speaks to this job, one bullet per line id.
- Keep every fact true to its line. Never add a number, percentage, metric, tool, employer, team size, scale or
  outcome that the line does not state. Copy the line's own numbers exactly, or leave them out.
- Use the job's vocabulary only where it honestly describes the same work. Under 35 words, no first person.

Gap points: for each gap id, one talking point (under 45 words) on how to address that gap honestly in an
interview, written as advice to the candidate ("Say plainly that...", "Point to..."). Never claim or imply
experience the resume does not show. Acknowledge the gap, name related evidence only if a resume line below
shows it, and suggest a concrete way to close the gap. Do not use numbers.

JOB TITLE: {title}
JOB REQUIREMENTS:
{requirements}

REWRITE (resume lines):
{rewrite}

GAPS:
{gaps}

OTHER RESUME LINES (context only, do not rewrite):
{context}"""

# First-person experience claims a gap point must not make (it is advice to the candidate, not a script that
# invents history). "I haven't ..." / "I have not ..." stay allowed.
CLAIM = re.compile(
    r"\b(?:i['\u2019]ve|i have|i had)\b(?!\s*(?:not|never|no)\b)"
    r"|\bi (?:led|built|managed|shipped|ran|owned|designed|developed|launched|worked|used|delivered)\b"
    r"|\bmy (?:experience|expertise|background|track record) (?:in|with|of)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------------------------- data


@dataclass
class Bullet:
    line_id: str
    section: str
    source: str  # the resume line, verbatim
    rewrite: str | None  # the accepted rewrite; None means: show the source line
    status: str  # 'ok' | 'rejected' | 'missing'
    reason: str = ""  # why a rewrite was rejected or is missing
    raw_rewrite: str | None = None  # what the model wrote (kept for rejected ones, shown flagged)
    new_numbers: list[str] = field(default_factory=list)  # numbers the model invented (rejected)
    targets: list[str] = field(default_factory=list)  # requirement texts this line is cited for


@dataclass
class GapPoint:
    requirement: str
    must: bool
    point: str
    source: str  # 'llm' | 'rule'
    replaced: str = ""  # why the model's point was replaced by the rule-based one


@dataclass
class Tailoring:
    bullets: list[Bullet]
    gap_points: list[GapPoint]
    source: str  # 'llm' | 'rules' (no LLM answer: originals + template points)
    models: list[str] = field(default_factory=list)
    cached: bool = False
    note: str = ""
    version: str = TAILOR_VERSION

    @property
    def raw_invented(self) -> int:
        """Rewrites the model produced with a number that isn't in the source line (all rejected)."""
        return sum(1 for b in self.bullets if b.new_numbers)

    @property
    def raw_rewrites(self) -> int:
        return sum(1 for b in self.bullets if b.raw_rewrite is not None)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["raw_invented"] = self.raw_invented
        d["raw_rewrites"] = self.raw_rewrites
        return d


# ---------------------------------------------------------------------------------------------- selection


def _overlap(a: set[str], b: set[str]) -> int:
    return sum(1 for x in a if any(_tok_match(x, y) for y in b))


def select_lines(
    requirements: list[dict[str, Any]], lines: list[ResumeLine], *, jd_text: str = "", k: int = TOP_K
) -> list[tuple[ResumeLine, list[str]]]:
    """The k most relevant lines (with the requirement texts each is cited for), best first. Deterministic."""
    by_id = {ln.id: ln for ln in lines}
    weight: dict[str, float] = {}
    targets: dict[str, list[str]] = {}
    for r in requirements:
        lid = r.get("evidence_line_id")
        if r.get("verdict") in ("strong", "partial") and lid in by_id:
            w = (100.0 if r.get("must") else 40.0) + (10.0 if r.get("verdict") == "strong" else 0.0)
            weight[lid] = weight.get(lid, 0.0) + w
            targets.setdefault(lid, []).append(str(r.get("text") or ""))
    must_toks = tokens(" ".join(str(r.get("text") or "") for r in requirements if r.get("must")))
    all_toks = tokens(" ".join(str(r.get("text") or "") for r in requirements)) or tokens(jd_text[:12_000])
    for ln in lines:
        lt = tokens(ln.text)
        weight[ln.id] = weight.get(ln.id, 0.0) + 2 * _overlap(must_toks, lt) + _overlap(all_toks, lt)
        if LIST_SECTION.search(ln.section or ""):
            weight[ln.id] *= 0.25
    ranked = sorted(
        lines, key=lambda ln: (-weight.get(ln.id, 0.0), int(ln.id[1:]) if ln.id[1:].isdigit() else 0)
    )
    return [(ln, targets.get(ln.id, [])) for ln in ranked if weight.get(ln.id, 0.0) > 0][: max(0, k)]


# ---------------------------------------------------------------------------------------------- prompt


def build_tailor_prompt(
    title: str,
    requirements: list[dict[str, Any]],
    picked: list[ResumeLine],
    gaps: list[dict[str, Any]],
    lines: list[ResumeLine],
) -> str:
    rq = "\n".join(
        f"- ({'must' if r.get('must') else 'nice'}, {r.get('verdict', 'gap')}) {r.get('text', '')}"
        for r in requirements
    )
    rw = "\n".join(f"[{ln.id}] {ln.text}" for ln in picked) or "(none)"
    gp = "\n".join(
        f"[G{i}] ({'must' if g.get('must') else 'nice'}) {g.get('text', '')}" for i, g in enumerate(gaps, 1)
    )
    picked_ids = {ln.id for ln in picked}
    ctx = "\n".join([f"[{ln.id}] {ln.text}" for ln in lines if ln.id not in picked_ids][:MAX_CONTEXT_LINES])
    return TAILOR_PROMPT.format(
        title=(title or "").strip()[:200],
        requirements=rq or "(none)",
        rewrite=rw,
        gaps=gp or "(none)",
        context=ctx or "(none)",
    )


def _valid_tailor(data: Any) -> bool:
    return (
        isinstance(data, dict)
        and isinstance(data.get("bullets", []), list)
        and isinstance(data.get("gap_points", []), list)
        and ("bullets" in data or "gap_points" in data)
    )


# ---------------------------------------------------------------------------------------------- guards


def _clean(s: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:limit]


def guard_rewrite(rewrite: str, source: str) -> tuple[bool, str, list[str]]:
    """(accepted, reason, invented numbers) for one rewrite of `source`."""
    new = fabrication_check(rewrite, source)
    if new:
        return False, f"adds {', '.join(new)}, which the original line doesn't say", new
    if not rewrite:
        return False, "empty rewrite", []
    if len(rewrite.split()) > MAX_REWRITE_WORDS:
        return False, "too long", []
    return True, "", []


_IDIOM = re.compile(r"\b0\s*(?:-|to|\u2192)\s*1\b|\[?\bL\d{1,3}\b\]?", re.IGNORECASE)  # "0-to-1", line ids


def guard_gap_point(point: str, requirement: str, resume_text: str = "") -> str:
    """'' when the point is acceptable, else why it was replaced. Numbers must come from the requirement or the
    resume itself (the "0 to 1" idiom and line-id references don't count as numbers)."""
    if not point:
        return "empty"
    new = fabrication_check(_IDIOM.sub(" ", point), f"{requirement}\n{resume_text}")
    if new:
        return f"uses numbers ({', '.join(new)}) that neither the requirement nor the resume has"
    if CLAIM.search(point):
        return "claims experience in the first person"
    return ""


def rule_point(requirement: str, must: bool) -> str:
    req = requirement.strip().rstrip(".")
    tail = " Because it is a must-have, expect the question early." if must else ""
    return (
        f"Your resume doesn't show this: \u201c{req}\u201d. Say so plainly instead of stretching another role, point to"
        " the closest work you have actually done, and describe how you would close the gap (a course, a side"
        f" project or a ramp-up plan).{tail}"
    )


# ---------------------------------------------------------------------------------------------- public


def tailor(
    client: LLMClient | Any | None,
    title: str,
    requirements: list[dict[str, Any]],
    lines: list[ResumeLine],
    *,
    conn: sqlite3.Connection | Any | None = None,
    jd_text: str = "",
    k: int = TOP_K,
    deadline_s: float = 45.0,
) -> Tailoring:
    """Tailored bullets + gap points. `requirements` are FitResult-style dicts (text, must, verdict,
    evidence_line_id). With client None, or when the LLM is unavailable, returns originals + template points."""
    picks = select_lines(requirements, lines, jd_text=jd_text, k=k)
    picked = [ln for ln, _ in picks]
    gaps = [r for r in requirements if r.get("verdict") == "gap"]
    data: dict[str, Any] | None = None
    models: list[str] = []
    cached = False
    note = ""
    if client is not None and (picked or gaps):
        res = client.complete_json(
            build_tailor_prompt(title, requirements, picked, gaps, lines),
            conn=conn,
            kind="profile",
            validate=_valid_tailor,
            deadline_s=deadline_s,
        )
        if res is None:
            note = "llm unavailable"
        else:
            data, models, cached = res.data, [res.model], res.cached
    elif client is None:
        note = "no llm"

    rewrites: dict[str, str] = {}
    for b in (data or {}).get("bullets", []) or []:
        if isinstance(b, dict):
            lid = _clean(b.get("line_id") or b.get("source_id"), 12).strip("[]")
            if lid and lid not in rewrites:
                rewrites[lid] = _clean(b.get("rewrite"), 600)
    bullets: list[Bullet] = []
    for ln, tg in picks:
        raw = rewrites.get(ln.id)
        if raw is None:
            why = "the AI step was unavailable" if data is None else "the AI didn't rewrite this line"
            bullets.append(Bullet(ln.id, ln.section, ln.text, None, "missing", why, None, [], tg))
            continue
        ok, why, new = guard_rewrite(raw, ln.text)
        bullets.append(
            Bullet(
                ln.id, ln.section, ln.text, raw if ok else None, "ok" if ok else "rejected", why, raw, new, tg
            )
        )

    points: dict[int, str] = {}
    for g in (data or {}).get("gap_points", []) or []:
        if isinstance(g, dict):
            m = re.fullmatch(r"\[?G(\d{1,3})\]?", _clean(g.get("gap_id"), 8), flags=re.IGNORECASE)
            if m and 1 <= int(m.group(1)) <= len(gaps) and int(m.group(1)) not in points:
                points[int(m.group(1))] = _clean(g.get("point"), MAX_POINT_CHARS)
    resume_all = "\n".join(ln.text for ln in lines)
    gap_points: list[GapPoint] = []
    for i, g in enumerate(gaps, 1):
        text, must = str(g.get("text") or ""), bool(g.get("must"))
        p = points.get(i)
        if p is None:
            gap_points.append(
                GapPoint(text, must, rule_point(text, must), "rule", "" if data is None else "missing")
            )
            continue
        bad = guard_gap_point(p, text, resume_all)
        if bad:
            gap_points.append(GapPoint(text, must, rule_point(text, must), "rule", bad))
        else:
            gap_points.append(GapPoint(text, must, p, "llm"))
    gap_points.sort(key=lambda gp: not gp.must)  # must-have gaps first
    return Tailoring(bullets, gap_points, "llm" if data is not None else "rules", models, cached, note)
