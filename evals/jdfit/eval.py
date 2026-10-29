"""JD Fit eval: band accuracy, Spearman vs labels, credit without evidence, must-have gap detection, rerun drift.

  .venv/bin/python -m evals.jdfit.eval            # run 1 (llm_cache + match_cache in .cache/jdfit.db), run 2
                                                  # (cache hits), run 3 (cache bypassed: real LLM drift)
  .venv/bin/python -m evals.jdfit.eval --fresh    # delete the eval cache first, so run 1 is uncached too
  .venv/bin/python -m evals.jdfit.eval --no-uncached

Writes evals/jdfit/results.json and evals/jdfit/REPORT.md (with evals/jdfit/NOTES.md appended; `--report-only`
rebuilds the report from results.json). The eval DB is a scratch SQLite file under .cache/
(gitignored), never data/joblens.db. Jobs that fall back (rate limits) in run 1 are retried up to --retries times,
60 s apart; whatever still falls back is reported, not hidden.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from pathlib import Path

from evals.jdfit.data import CANDIDATE_YEARS, JDS, PERSONA, RESUME
from joblens.config import PROJECT_ROOT
from joblens.db import connect, migrate
from joblens.llm import LLMClient
from joblens.match.jdfit import rerank
from joblens.match.jdfit.engine import PROMPT_VERSION
from joblens.match.jdfit.lines import resume_lines

OUT = Path(__file__).resolve().parent
CACHE_DB = PROJECT_ROOT / ".cache" / "jdfit.db"
ORDER = {"Low": 0, "Medium": 1, "High": 2}


def avg_ranks(x: list[float]) -> list[float]:
    order = sorted(range(len(x)), key=lambda i: x[i])
    r = [0.0] * len(x)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and x[order[j + 1]] == x[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2
        i = j + 1
    return r


def spearman(a: list[float], b: list[float]) -> float:
    ra, rb = avg_ranks(a), avg_ranks(b)
    ma, mb = statistics.mean(ra), statistics.mean(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb, strict=True))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return round(cov / (va * vb), 3) if va and vb else 0.0


def setup_db(fresh: bool):
    CACHE_DB.parent.mkdir(parents=True, exist_ok=True)
    if fresh:
        for suffix in ("", "-wal", "-shm"):
            Path(str(CACHE_DB) + suffix).unlink(missing_ok=True)
    conn = connect(CACHE_DB)
    migrate(conn)
    for i, jd in enumerate(JDS, start=1):
        conn.execute(
            "INSERT OR IGNORE INTO jobs(id, fingerprint, title, company_name, description_text)"
            " VALUES (?, ?, ?, 'Eval Co (synthetic)', ?)",
            (i, f"jdfit-eval-{jd['id']}", jd["title"], jd["jd"]),
        )
    return conn


def run_once(conn, client, *, use_cache: bool, retries: int = 0) -> tuple[dict, dict, float]:
    jobs = [(i, jd["title"], jd["jd"]) for i, jd in enumerate(JDS, start=1)]
    s2 = {i: 50.0 for i, _, _ in jobs}
    analyses: dict[int, object] = {}
    t0 = time.monotonic()
    res = rerank(
        conn,
        RESUME,
        jobs,
        stage2_scores=s2,
        top_n=len(jobs),
        client=client,
        candidate_years=CANDIDATE_YEARS,
        budget_s=600,
        use_cache=use_cache,
        on_analysis=lambda jid, a: analyses.__setitem__(jid, a),
    )
    for attempt in range(retries):
        missing = [j for j in jobs if res[j[0]].source != "llm"]
        if not missing:
            break
        print(f"  {len(missing)} fallbacks, retry {attempt + 1}/{retries} in 60 s", flush=True)
        time.sleep(60)
        more = rerank(
            conn,
            RESUME,
            missing,
            stage2_scores=s2,
            top_n=len(missing),
            client=client,
            candidate_years=CANDIDATE_YEARS,
            budget_s=600,
            use_cache=use_cache,
            on_analysis=lambda jid, a: analyses.__setitem__(jid, a),
        )
        res.update(more)
    return res, analyses, time.monotonic() - t0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true", help="delete the eval cache DB first")
    ap.add_argument("--no-uncached", action="store_true", help="skip run 3 (cache bypassed)")
    ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--report-only", action="store_true", help="rebuild REPORT.md from results.json")
    args = ap.parse_args()
    if args.report_only:
        write_report(json.loads((OUT / "results.json").read_text()))
        return

    conn = setup_db(args.fresh)
    client = LLMClient(os.environ.get("JOBLENS_LLM_MODELS"))
    chain = [m.name for m in client.models]
    valid_ids = {ln.id for ln in resume_lines(RESUME)}

    print("run 1 (cache read/write)", flush=True)
    r1, a1, t1 = run_once(conn, client, use_cache=True, retries=args.retries)
    print(f"  {t1:.1f} s", flush=True)
    print("run 2 (same cache)", flush=True)
    r2, _, t2 = run_once(conn, client, use_cache=True)
    print(f"  {t2:.1f} s", flush=True)
    r3, a3, t3 = ({}, {}, 0.0)
    if not args.no_uncached:
        print("run 3 (cache bypassed)", flush=True)
        r3, a3, t3 = run_once(conn, client, use_cache=False, retries=args.retries)
        print(f"  {t3:.1f} s", flush=True)

    rows = []
    for i, jd in enumerate(JDS, start=1):
        f1 = r1[i]
        must_gap_text = " ".join(f1.must_gaps).lower()
        gap_ok = (
            all(any(k in must_gap_text for k in grp) for grp in jd["gap_groups"])
            if jd["gap_groups"]
            else None
        )
        uncited = sum(
            1
            for q in f1.requirements
            if q["verdict"] != "gap" and (not q["evidence_line_id"] or q["evidence_line_id"] not in valid_ids)
        )
        an = a1.get(i)
        rows.append(
            {
                "id": jd["id"],
                "label": jd["band"],
                "source": f1.source,
                "note": f1.note,
                "scores": [f1.score, r2[i].score] + ([r3[i].score] if r3 else []),
                "bands": [f1.band, r2[i].band] + ([r3[i].band] if r3 else []),
                "sources": [f1.source, r2[i].source] + ([r3[i].source] if r3 else []),
                "band": f1.band,
                "band_ok": f1.source == "llm" and f1.band in jd["band"],
                "band_ok_strict": f1.source == "llm" and f1.band == jd["band"][0],
                "capped": f1.capped,
                "must_gaps": f1.must_gaps,
                "gap_ok": gap_ok,
                "n_requirements": len(f1.requirements),
                "n_must": sum(1 for q in f1.requirements if q["must"]),
                "credit_without_evidence": uncited,
                "revoked_by_validation": an.raw_uncited_credit if an else None,
                "revocations": an.revocations if an else None,
                "models": f1.models,
                "requirements": f1.requirements,
            }
        )

    llm_rows = [r for r in rows if r["source"] == "llm"]
    label_mid = [statistics.mean(ORDER[b] for b in r["label"]) for r in rows]

    def drift(k: int) -> dict:
        pairs = [r for r in rows if len(r["sources"]) > k and r["sources"][0] == r["sources"][k] == "llm"]
        if not pairs:
            return {"pairs": 0}
        diffs = [abs(r["scores"][0] - r["scores"][k]) for r in pairs]
        return {
            "pairs": len(pairs),
            "mean_abs_score_diff": round(statistics.mean(diffs), 1),
            "max_abs_score_diff": max(diffs),
            "band_changes": sum(1 for r in pairs if r["bands"][0] != r["bands"][k]),
        }

    models_used = sorted({m for r in rows for m in r["models"]} | {m for a in a3.values() for m in a.models})
    gap_rows = [r for r in rows if r["gap_ok"] is not None]
    summary = {
        "jds": len(rows),
        "llm_results": len(llm_rows),
        "fallbacks": len(rows) - len(llm_rows),
        "band_accuracy": f"{sum(r['band_ok'] for r in rows)}/{len(rows)}",
        "band_accuracy_strict_primary_label": f"{sum(r['band_ok_strict'] for r in rows)}/{len(rows)}",
        "spearman_vs_labels": spearman([r["scores"][0] for r in rows], label_mid),
        "credit_without_evidence": sum(r["credit_without_evidence"] for r in rows),
        "credit_revoked_by_validation": sum(r["revoked_by_validation"] or 0 for r in rows),
        "revoked_no_valid_id": sum((r["revocations"] or {}).get("no_valid_id", 0) for r in rows),
        "revoked_no_overlap": sum((r["revocations"] or {}).get("no_overlap", 0) for r in rows),
        "must_gap_detection_non_fit": f"{sum(1 for r in gap_rows if r['gap_ok'])}/{len(gap_rows)}",
        "drift_run1_vs_run2_cached": drift(1),
        "drift_run1_vs_run3_uncached": drift(2) if r3 else "skipped",
        "run_seconds": {"run1": round(t1, 1), "run2": round(t2, 1), "run3": round(t3, 1) if r3 else None},
        "models_used": models_used,
    }
    ts = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    res = {"ts": ts, "prompt_version": PROMPT_VERSION, "chain": chain, "persona": PERSONA, "summary": summary}
    res["rows"] = rows
    (OUT / "results.json").write_text(json.dumps(res, indent=2) + "\n")
    write_report(res)


def write_report(res: dict) -> None:
    ts, chain, summary, rows = res["ts"], res["chain"], res["summary"], res["rows"]
    L = [
        "# JD Fit eval report (P4 stage 3)",
        "",
        "Ported from the JD Fit Engine (github.com/saumya-dabi, ai-portfolio/jdfit).",
        "",
        f"Run: {ts} | prompt {res['prompt_version']} | chain: {', '.join(chain)}",
        f"Resume: {res['persona']}. 10 synthetic JDs adapted from the original engine's labelled set; labels in",
        "`evals/jdfit/data.py` were set by hand before any run. Command: `.venv/bin/python -m evals.jdfit.eval`.",
        "",
        "## Summary",
        "",
    ]
    L += [f"- {k}: {json.dumps(v) if isinstance(v, dict | list) else v}" for k, v in summary.items()]
    L += [
        "",
        "Definitions: band accuracy counts a JD correct when run 1's band is one of its accepted labels (strict uses",
        "only the first label). Spearman is between run-1 scores and the mean label order (Low 0, Medium 1, High 2).",
        "Credit without evidence counts strong/partial verdicts whose evidence line id is missing or not in the",
        "resume, after validation. Revoked-by-validation counts credit the model gave that rules A (no valid line id)",
        "and B (cited line shares no meaningful token) took away. Gap detection: on the 4 non-fit JDs, every",
        "expected must-have gap group appears in the flagged must-have gaps. Drift: run 2 reads the caches (expected",
        "0); run 3 bypasses both caches, so it measures real model nondeterminism at temperature 0.",
        "",
        "## Per JD",
        "",
        "| JD | Label | Scores (run1, run2, run3) | Band | OK | Capped | Reqs (must) | Revoked | Must-have gaps flagged |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        L.append(
            f"| {r['id']} | {'/'.join(r['label'])} | {', '.join(map(str, r['scores']))} | {r['band']}"
            f"{'' if r['source'] == 'llm' else ' (fallback)'} | {'yes' if r['band_ok'] else 'NO'} |"
            f" {'yes' if r['capped'] else '-'} | {r['n_requirements']} ({r['n_must']}) |"
            f" {r['revoked_by_validation'] if r['revoked_by_validation'] is not None else '-'} |"
            f" {'; '.join(r['must_gaps'])[:120] or '-'} |"
        )
    notes = OUT / "NOTES.md"  # hand-written context (history, caveats), appended verbatim
    if notes.exists():
        L += ["", notes.read_text().strip()]
    (OUT / "REPORT.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


if __name__ == "__main__":
    main()
