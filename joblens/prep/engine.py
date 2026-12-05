"""Interview prep steps (DR-035): the company brief, then the questions, one bounded step per tick request
(joblens.jobsteps, DR-034), plus the rules pack that is served whenever the AI can't run (PRODUCT.md: every AI
feature has a rules fallback and says so).

What reaches Claude: the job title and description, the company name, the brief, the requirement verdicts of the
user's own fit report for the job when one exists, and the numbered resume lines only when the profile's AI step is
on (profiles.use_llm). What is stored: the questions with resume line ids (never resume text) and token counts.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from typing import Any

from joblens import analytics, jobsteps
from joblens.match.jdfit.lines import ResumeLine
from joblens.prep import store
from joblens.prep.claude import GROUPS, MAX_QUESTIONS, PrepClient

log = logging.getLogger("joblens.prep")

MAX_ATTEMPTS = 4
MAX_JD_CHARS = 12_000
GROUP_LABELS = {
    "role": "The role",
    "behavioural": "How you work",
    "company": "The company",
    "gaps": "Likely gaps",
    "ask_them": "Questions to ask them",
}
_CUES = re.compile(
    r"\b(experience|knowledge|proficien|familiar|ability|skill|responsib|you will|you have|must|required)\b",
    re.I,
)


# ---------------------------------------------------------------------------------------------- prompt


def build_prompt(
    title: str,
    company: str,
    jd_text: str,
    brief: dict[str, Any] | None,
    lines: list[ResumeLine],
    requirements: list[dict[str, Any]],
) -> str:
    parts = [
        f"Job title: {title}",
        f"Company: {company or 'not named'}",
        "",
        "JOB DESCRIPTION",
        jd_text[:MAX_JD_CHARS],
    ]
    parts += ["", "COMPANY BRIEF"]
    if brief and brief.get("sections"):
        parts += [f"{s['heading']}: {s['text']}" for s in brief["sections"]]
    else:
        parts.append("Nothing was found in public sources.")
    if requirements:
        parts += ["", "REQUIREMENTS ALREADY CHECKED AGAINST THE RESUME (verdict: strong, partial or gap)"]
        parts += [
            f"- [{r.get('verdict', 'gap')}{', must-have' if r.get('must') else ''}] {str(r.get('text', ''))[:200]}"
            for r in requirements[:30]
        ]
    if lines:
        parts += ["", "RESUME LINES"] + [f"[{ln.id}] {ln.text}" for ln in lines[:120]]
    else:
        parts += ["", "RESUME LINES", "Not provided. Leave resume_line empty for every question."]
    return "\n".join(parts)


def clean_questions(items: list[dict[str, Any]], line_ids: set[str]) -> list[dict[str, str]]:
    """Keep well-formed questions, in group order, at most MAX_QUESTIONS; a resume line id that is not in the
    resume is removed (no answer may point at a line that does not exist)."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for q in items:
        group = str(q.get("group", ""))
        text = re.sub(r"\s+", " ", str(q.get("question", ""))).strip()
        if group not in GROUPS or len(text) < 8 or text.lower() in seen:
            continue
        seen.add(text.lower())
        line = str(q.get("resume_line", "")).strip().strip("[]")
        out.append(
            {
                "group": group,
                "question": text[:400],
                "why": re.sub(r"\s+", " ", str(q.get("why", ""))).strip()[:400],
                "resume_line": line if line in line_ids else "",
                "tip": re.sub(r"\s+", " ", str(q.get("tip", ""))).strip()[:400],
            }
        )
    out.sort(key=lambda q: GROUPS.index(q["group"]))
    return out[:MAX_QUESTIONS]


# ---------------------------------------------------------------------------------------------- rules pack


def rules_pack(title: str, company: str, jd_text: str, requirements: list[dict[str, Any]]) -> dict[str, Any]:
    """The pack without AI: one question per requirement (from the user's fit report when there is one, else the
    job description's own requirement sentences) plus standard questions. No company facts."""
    reqs = [str(r.get("text", "")).strip() for r in requirements if str(r.get("text", "")).strip()]
    gaps = [str(r.get("text", "")).strip() for r in requirements if r.get("verdict") == "gap"]
    if not reqs:
        sents = re.split(r"(?<=[.;:!?])\s+|\n+", jd_text or "")
        reqs = [s.strip(" -*•\t") for s in sents if 25 <= len(s.strip()) <= 220 and _CUES.search(s)]
    qs: list[dict[str, str]] = []
    for r in reqs[:8]:
        qs.append(
            {
                "group": "role",
                "question": f"Tell me about your experience with this: {r.rstrip('.')}.",
                "why": "The job description asks for it.",
                "resume_line": "",
                "tip": "Give one concrete example: the situation, what you did and the result.",
            }
        )
    for g in gaps[:4]:
        qs.append(
            {
                "group": "gaps",
                "question": f"Your resume does not show this requirement: {g.rstrip('.')}. How would you cover it?",
                "why": "Your fit report marks it as a gap.",
                "resume_line": "",
                "tip": "Say plainly what you have not done yet, then the nearest thing you have done.",
            }
        )
    role = title or "this role"
    where = company or "this company"
    qs += [
        {
            "group": "behavioural",
            "question": "Tell me about a time you disagreed with a colleague and how it ended.",
            "why": "A standard question about how you work with others.",
            "resume_line": "",
            "tip": "Pick a real disagreement, and say what you would do the same way and what you would change.",
        },
        {
            "group": "behavioural",
            "question": "Describe a project that did not go to plan. What did you do?",
            "why": "A standard question about ownership.",
            "resume_line": "",
            "tip": "Name your own part in it and what you changed afterwards.",
        },
        {
            "group": "company",
            "question": f"Why do you want to work at {where}, and why {role}?",
            "why": "Almost every first interview asks it.",
            "resume_line": "",
            "tip": "Link one thing the company does to one thing you have done.",
        },
        {
            "group": "ask_them",
            "question": "What would a good first three months in this role look like?",
            "why": "It shows how the team measures success.",
            "resume_line": "",
            "tip": "Listen for the first deliverable and who you would work with.",
        },
        {
            "group": "ask_them",
            "question": "What is the hardest problem the team is working on now?",
            "why": "It tells you what the work is really like.",
            "resume_line": "",
            "tip": "Follow up with how the team decided to approach it.",
        },
    ]
    return {"questions": qs[:MAX_QUESTIONS], "brief": None, "source": "rules"}


# ---------------------------------------------------------------------------------------------- steps


def _partial(raw: str | None) -> dict[str, Any]:
    try:
        out = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        out = {}
    return out if isinstance(out, dict) else {}


def advance(
    conn: sqlite3.Connection,
    pid: str,
    *,
    client: PrepClient,
    jd_text: str,
    lines: list[ResumeLine],
    requirements: list[dict[str, Any]],
) -> bool:
    """One tick: run the next step when the lease is free. True while the pack is still queued or running."""
    row = conn.execute("SELECT * FROM interview_preps WHERE id = ?", (pid,)).fetchone()
    if row is None or row["status"] not in store.ACTIVE:
        return False
    title, company = row["title"] or "", row["company"] or ""
    partial = _partial(row["partial_json"])

    def fall_back(note: str) -> bool:
        pack = rules_pack(title, company, jd_text, requirements)
        store.finish(conn, pid, "fallback", note, pack, partial.get("usage"))
        analytics.track("prep_completed", props={"status": "fallback", "questions": len(pack["questions"])})
        return False

    if int(row["attempts"] or 0) >= MAX_ATTEMPTS:
        if jobsteps.lease_live(row["lease_until"]):
            return True
        return fall_back("ai unavailable")
    if not client.enabled:
        return fall_back("ai off")
    if not jobsteps.take_lease(conn, "interview_preps", pid):
        return True
    try:
        conn.execute("UPDATE interview_preps SET status = 'running' WHERE id = ?", (pid,))
        usage: dict[str, Any] = dict(partial.get("usage") or {})
        if not partial.get("company_done"):
            brief = store.get_brief(conn, company)
            if brief is None and company.strip():
                made = client.company_brief(company, title)
                if made is not None:
                    store.put_brief(conn, company, made.sections, made.sources, client.model)
                    usage["company"] = made.usage
                elif not partial.get("c_tries"):
                    # one more try on the next tick: an empty or failed search is often a one-off
                    partial = {**partial, "c_tries": 1, "usage": usage}
                    conn.execute(
                        "UPDATE interview_preps SET partial_json = ? WHERE id = ?", (json.dumps(partial), pid)
                    )
                    jobsteps.release(conn, "interview_preps", pid)
                    return True
                # no brief (nothing found, or the call failed) is not fatal: the questions step says so
            partial = {**partial, "company_done": True, "usage": usage}
            conn.execute(
                "UPDATE interview_preps SET partial_json = ? WHERE id = ?", (json.dumps(partial), pid)
            )
            jobsteps.release(conn, "interview_preps", pid)
            return True  # the questions step gets a tick of its own
        brief = store.get_brief(conn, company, fresh_only=False)
        got = client.questions(build_prompt(title, company, jd_text, brief, lines, requirements))
        if got is None:
            tries = int(partial.get("q_tries") or 0) + 1
            if tries >= 2:
                return fall_back("ai unavailable")
            partial["q_tries"] = tries
            conn.execute(
                "UPDATE interview_preps SET partial_json = ? WHERE id = ?", (json.dumps(partial), pid)
            )
            jobsteps.release(conn, "interview_preps", pid)
            return True
        items, q_usage = got
        questions = clean_questions(items, {ln.id for ln in lines})
        if len(questions) < 5:
            return fall_back("ai answer unusable")
        usage["questions"] = q_usage
        pack = {
            "questions": questions,
            "brief": {k: brief[k] for k in ("name", "sections", "sources", "fetched_at")} if brief else None,
            "source": "claude",
            "used_resume": bool(lines),
        }
        store.finish(conn, pid, "done", None, pack, usage, client.model)
        analytics.track(
            "prep_completed",
            props={
                "status": "done",
                "questions": len(questions),
                "sources": len((brief or {}).get("sources", [])),
            },
        )
        log.info("interview prep finished", extra={"prep": pid, "questions": len(questions)})
        return False
    except Exception:
        log.exception("interview prep step failed", extra={"prep": pid})
        return fall_back("ai unavailable")
