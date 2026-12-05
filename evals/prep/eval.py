"""Interview prep eval (DR-035): does a pack built by the real Claude calls pass the checks, and what does it use?

  ANTHROPIC_API_KEY=... .venv/bin/python -m evals.prep.eval              # 10 question calls + 3 company briefs
  .venv/bin/python -m evals.prep.eval --limit 2 --no-company             # a cheaper smoke run

This spends real money (a few cents at Haiku prices): run it only with the owner's OK. Inputs are the ten fictional
job descriptions and the fictional resume of evals/jdfit/data.py. The company briefs use three real, public company
names (COMPANIES), because a fictional company has nothing to search for; no personal data is sent.

Checks per pack: the answer parses and at least 5 questions survive joblens.prep.engine.clean_questions; every
group is present; no question points at a resume line that does not exist (raw count, before cleaning removes
them); the `why` of role questions shares words with the job description. Per brief: sections found, sources
found, every source an https link. Token and search counts come from `usage`; this script prints no price, because
prices change: multiply by the current price list.

Writes evals/prep/results.json and evals/prep/REPORT.md. Question quality needs a human read: the report lists
every question for that.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from evals.jdfit.data import JDS, RESUME
from joblens.match.jdfit.lines import resume_lines
from joblens.prep import engine
from joblens.prep.claude import GROUPS, PrepClient

OUT = Path(__file__).resolve().parent
COMPANIES = ("Zoho", "Freshworks", "Infosys")  # real and public, for the web search step only
STOP = set(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "in",
        "for",
        "with",
        "on",
        "at",
        "by",
        "is",
        "are",
        "be",
        "as",
        "you",
        "your",
        "we",
        "our",
        "this",
        "that",
        "will",
        "have",
        "has",
    ]
)


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z0-9+#.]{2,}", text.lower()) if w not in STOP}


def run_pack(client: PrepClient, jd: dict, brief: dict | None) -> dict:
    lines = resume_lines(RESUME)
    ids = {ln.id for ln in lines}
    prompt = engine.build_prompt(jd["title"], (brief or {}).get("name", ""), jd["jd"], brief, lines, [])
    t = time.monotonic()
    got = client.questions(prompt)
    secs = round(time.monotonic() - t, 1)
    if got is None:
        return {"id": jd["id"], "ok": False, "seconds": secs}
    raw, usage = got
    clean = engine.clean_questions(raw, ids)
    jd_words = words(jd["jd"])
    role = [q for q in clean if q["group"] == "role"]
    return {
        "id": jd["id"],
        "ok": len(clean) >= 5,
        "seconds": secs,
        "usage": usage,
        "raw": len(raw),
        "kept": len(clean),
        "groups_missing": [g for g in GROUPS if not any(q["group"] == g for q in clean)],
        "bad_line_ids": sum(1 for q in raw if str(q.get("resume_line", "")).strip("[] ") not in ids | {""}),
        "with_resume_line": sum(1 for q in clean if q["resume_line"]),
        "role_why_grounded": sum(1 for q in role if len(words(q["why"]) & jd_words) >= 2),
        "role": len(role),
        "questions": clean,
    }


def run_brief(client: PrepClient, company: str) -> dict:
    t = time.monotonic()
    b = client.company_brief(company, "Product Manager")
    secs = round(time.monotonic() - t, 1)
    if b is None:
        return {"company": company, "ok": False, "seconds": secs, "stopped": client.last_stop}
    return {
        "company": company,
        "ok": bool(b.sections),
        "seconds": secs,
        "usage": b.usage,
        "sections": b.sections,
        "sources": b.sources,
        "https_only": all(s["url"].startswith("https://") for s in b.sources),
    }


def report(res: dict) -> str:
    packs, briefs = res["packs"], res["briefs"]
    ok = [p for p in packs if p.get("ok")]
    secs = sorted(p["seconds"] for p in packs) or [0]
    out = [
        "# Interview prep eval",
        "",
        f"Model `{res['model']}`, run {res['at']}. Fictional job descriptions and resume (evals/jdfit/data.py).",
        "",
        f"- packs valid: {len(ok)}/{len(packs)}",
        f"- packs with every group: {sum(1 for p in ok if not p['groups_missing'])}/{len(ok)}",
        f"- resume line ids that do not exist (raw answers): {sum(p.get('bad_line_ids', 0) for p in ok)}",
        f"- role questions whose reason shares words with the JD: "
        f"{sum(p['role_why_grounded'] for p in ok)}/{sum(p['role'] for p in ok)}",
        f"- questions step seconds: median {secs[len(secs) // 2]}, max {secs[-1]}",
        f"- tokens per pack (mean): in {mean(ok, 'input_tokens')}, out {mean(ok, 'output_tokens')}",
        f"- company briefs with sections: {sum(1 for b in briefs if b.get('ok'))}/{len(briefs)};"
        f" with sources: {sum(1 for b in briefs if b.get('sources'))}/{len(briefs)}",
        f"- web searches per brief: {[b.get('usage', {}).get('web_searches') for b in briefs]};"
        f" brief seconds: {[b['seconds'] for b in briefs]}",
        f"- briefs that failed, and how the call ended: {[(b['company'], b.get('stopped')) for b in briefs if not b.get('ok')]}",
        f"- input tokens per brief: {[b.get('usage', {}).get('input_tokens') for b in briefs]}",
        "",
        "## Company briefs",
    ]
    for b in briefs:
        out += ["", f"### {b['company']}"] + [
            f"- **{s['heading']}**: {s['text']}" for s in b.get("sections", [])
        ]
        out += [f"- source: {s['url']}" for s in b.get("sources", [])]
    out += ["", "## Questions (for the human read)"]
    for p in ok:
        out += ["", f"### {p['id']}"]
        out += [
            f"- [{q['group']}] {q['question']} (why: {q['why']}; line: {q['resume_line'] or 'none'})"
            for q in p["questions"]
        ]
    return "\n".join(out) + "\n"


def mean(packs: list[dict], key: str) -> int:
    vals = [p["usage"].get(key, 0) for p in packs if p.get("usage")]
    return round(sum(vals) / len(vals)) if vals else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=len(JDS))
    ap.add_argument("--no-company", action="store_true")
    args = ap.parse_args()
    client = PrepClient(timeout_s=90.0)
    if not client.enabled:
        print("ANTHROPIC_API_KEY is not set: nothing run.")
        return 2
    briefs = [] if args.no_company else [run_brief(client, c) for c in COMPANIES]
    usable = [{"name": b["company"], "sections": b["sections"]} for b in briefs if b.get("ok")]
    packs = []
    for i, jd in enumerate(JDS[: args.limit]):
        packs.append(run_pack(client, jd, usable[i] if i < len(usable) else None))
        print(jd["id"], "ok" if packs[-1]["ok"] else "FAILED", packs[-1]["seconds"], "s", flush=True)
    res = {
        "model": client.model,
        "at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
        "packs": packs,
        "briefs": briefs,
    }
    (OUT / "results.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    (OUT / "REPORT.md").write_text(report(res), encoding="utf-8")
    print((OUT / "REPORT.md").read_text(encoding="utf-8").split("## Company briefs")[0])
    return 0 if all(p["ok"] for p in packs) else 1


if __name__ == "__main__":
    raise SystemExit(main())
