"""Diagnose known-item misses split by DEV (even pid number) / HELD-OUT (odd) halves.

    .venv/bin/python evals/match/diagnose.py [--split dev|held|all] [--results evals/match/results.json]
                                             [--only p016,p032] [--md evals/match/DIAGNOSIS.md]

Only the DEV half should be looked at while tuning (the held-out half is the honest measurement). For every miss
(rank > 10 in the results file) it prints the parsed Profile, the prefs, the target job and where the target was
lost: a hard filter (which one), absent from the BM25 / dense candidate lists (with its rank in the uncapped
lists), or scored below the top 10 (component breakdown of the target vs the rank-10 job).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

os.environ.setdefault("JOBLENS_LLM_ENABLED", "0")

from eval import build_inputs, load_items, open_live_ro, resolve_target  # noqa: E402


def split_of(pid: str) -> str:
    return "dev" if int(pid[1:]) % 2 == 0 else "held"


def diagnose(conn, item: dict) -> dict:
    from joblens.match import embed as embed_mod
    from joblens.match import feed
    from joblens.match import retrieve as R
    from joblens.match.score import build_context, score_job
    from joblens.match.vectors import get_index

    profile, prefs, _ = build_inputs(item, HERE)
    targets, status = resolve_target(conn, item)
    now = datetime.now(UTC)
    tid = item["job_id"] if item["job_id"] in targets else (min(targets) if targets else item["job_id"])
    row = R.fetch_jobs(conn, [tid]).get(tid)
    out: dict = {
        "pid": item["pid"],
        "industry": item["industry"],
        "profile": {
            "titles": profile.titles,
            "skills": profile.skills,
            "years": profile.total_years,
            "seniority": profile.seniority,
            "locations": profile.locations,
        },
        "prefs": item["prefs"],
        "target": {
            k: (row or {}).get(k)
            for k in ("id", "title", "company_name", "location_raw", "city", "country_code", "workplace")
        }
        | {"seniority": (row or {}).get("seniority"), "employment_type": (row or {}).get("employment_type")},
        "status": status,
    }
    if row is None:
        out["reason"] = "target not visible"
        return out
    viol = R.violations(row, prefs, now=now)
    out["hard_filter"] = viol
    meta = R.get_meta(conn)
    mask = meta.mask(prefs, now=now)
    out["allowed"] = int(mask.sum())
    in_mask = bool(meta.contains(np.array([tid]), mask)[0])
    out["in_mask"] = in_mask
    q = R.fts_query(profile, prefs)
    out["fts_query"] = q
    bm_full = R.bm25_search(conn, q, meta, mask, k=20000)
    out["bm25_rank"] = bm_full.index(tid) + 1 if tid in bm_full else None
    out["bm25_hits"] = len(bm_full)
    index = get_index()
    emb = embed_mod.get_query_embedder()
    tq = feed.title_query_texts(profile, prefs)
    out["title_queries"] = tq
    title_q = feed.VEC_CACHE.get_many(tq, emb)
    body_q = feed.VEC_CACHE.get_many([feed.profile_query_text(profile, prefs)], emb)[0]
    tsim, bsim, fused = index.dense(title_q, body_q)
    allowed = meta.contains(index.job_ids, mask)
    fused = R.dense_rank_scores(tsim, bsim, fused, allowed, R.DENSE_K)  # what the dense channel ranks by
    pos = index.positions(np.array([tid], dtype=np.int64))[0]
    if pos >= 0:
        out["title_sim"] = round(float(tsim[pos]), 4)
        out["body_sim"] = None if np.isnan(bsim[pos]) else round(float(bsim[pos]), 4)
        out["dense"] = round(float(fused[pos]), 4)
        better = allowed & (fused > fused[pos])
        out["dense_rank"] = int(better.sum()) + 1
    else:
        out["dense_rank"] = None
        out["title_sim"] = None
    timing: dict = {}
    ranked = feed.rank_all(conn, profile, prefs, now=now, timing=timing)
    ids = [r.job_id for r in ranked]
    out["candidates"] = timing.get("candidates")
    out["stage2_rank"] = next((i for i, j in enumerate(ids, 1) if j in targets), None)
    ctx = build_context(profile, prefs, now)
    sc, comps, ev = score_job(row, ctx, title_sim=out.get("title_sim"))
    out["target_score"] = sc
    out["target_components"] = comps
    out["target_evidence"] = {
        k: ev[k] for k in ("matched_skills", "matched_title_tokens", "location", "seniority")
    }
    out["top10"] = [
        {
            "rank": i,
            "job_id": r.job_id,
            "score": r.score,
            "title": r.title,
            "company": r.company_name,
            "location": r.location,
            "components": r.components,
        }
        for i, r in enumerate(ranked[:10], 1)
    ]
    if viol:
        out["reason"] = "hard filter: " + ",".join(viol)
    elif out["stage2_rank"] is None:
        out["reason"] = "not retrieved (bm25 rank {}, dense rank {}; pools cut at {}/{})".format(
            out["bm25_rank"], out["dense_rank"], R.BM25_K, R.DENSE_K
        )
    else:
        out["reason"] = f"stage-2 score {sc} vs rank-10 {ranked[9].score if len(ranked) >= 10 else '-'}"
    return out


def to_md(rows: list[dict]) -> str:
    lines = [
        "| pid | industry | parsed titles / years / seniority | prefs | target | where lost |",
        "|---|---|---|---|---|---|",
    ]
    for d in rows:
        p, t, pr = d["profile"], d["target"], d["prefs"]
        lines.append(
            f"| {d['pid']} | {d['industry']} | {'; '.join(p['titles'][:3])} / {p['years']}y / {p['seniority']} | "
            f"{','.join(pr.get('countries', []))} remote_ok={pr.get('remote_ok')} sen={','.join(pr.get('seniority', []))} | "
            f"{t['title']} @ {t['company_name']} ({t['location_raw']}, {t['country_code']}, {t['workplace']}, "
            f"{t['seniority']}) | {d['reason']} |"
        )
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "held", "all"], default="dev")
    ap.add_argument("--results", type=Path, default=HERE / "results.json")
    ap.add_argument("--only")
    ap.add_argument("--json", type=Path, help="write the full per-miss diagnosis as JSON")
    args = ap.parse_args()
    res = json.loads(args.results.read_text())
    miss = {r["pid"] for r in res["items"] if not r["hit@10"] and r["target_status"] != "stale"}
    items = [it for it in load_items() if it["pid"] in miss]
    if args.split != "all":
        items = [it for it in items if split_of(it["pid"]) == args.split]
    if args.only:
        keep = set(args.only.split(","))
        items = [it for it in items if it["pid"] in keep]
    conn = open_live_ro()
    rows = []
    for it in items:
        d = diagnose(conn, it)
        rows.append(d)
        print(f"\n=== {d['pid']} {d['industry']} :: {d['reason']}")
        print(f"profile: {json.dumps(d['profile'])}")
        print(f"prefs: {json.dumps(d['prefs'])}")
        print(f"target: {json.dumps(d['target'])}")
        for k in ("hard_filter", "allowed", "fts_query", "bm25_rank", "bm25_hits", "title_queries", "title_sim",
                  "body_sim", "dense_rank", "candidates", "stage2_rank", "target_score", "target_components",
                  "target_evidence"):  # fmt: skip
            print(f"  {k}: {d.get(k)}")
        for r in d.get("top10", []):
            print(f"    {r['rank']:>2} {r['score']:6.2f} {r['title'][:50]:<50} | {r['company'][:22]:<22} | "
                  f"{r['location'][:30]:<30} | {r['components']}")  # fmt: skip
    if args.json:
        args.json.write_text(json.dumps(rows, indent=1, default=str))
    print("\n" + to_md(rows))


if __name__ == "__main__":
    main()
