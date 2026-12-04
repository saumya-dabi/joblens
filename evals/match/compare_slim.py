"""Slim-catalog retrieval drift (2026-12-03): how far do the feed's results move when stage 1 runs on what the slim
Supabase catalog can do, everything else unchanged?

Slim stage 1, simulated on the same SQLite sample:
  - dense candidates chosen by sign-bit (binary, Hamming-equivalent) TITLE vectors only: no description tilt and no
    description channel in the scan (Postgres holds bit(384) title vectors only);
  - keyword search on the title column only (the skills clause can no longer match descriptions).
Kept exact (fetched per candidate from a point-lookup store in the slim design): title and description cosines for the
candidates, so stage 2 scoring is unchanged.

Queries: the 70 synthetic, fictional eval resumes and their stated preferences (evals/match/known_items.jsonl).
Run from the repo root: JOBLENS_DB_PATH=<sample db> .venv/bin/python compare_slim.py
"""

from __future__ import annotations

import json
import os
import sqlite3
import statistics
import sys
from pathlib import Path

import numpy as np

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals" / "match"))
os.environ.setdefault("JOBLENS_LLM_ENABLED", "0")

from eval import _jid, build_inputs, load_items  # noqa: E402

from joblens.match import feed  # noqa: E402
from joblens.match import retrieve as R  # noqa: E402

DB = os.environ["JOBLENS_DB_PATH"]
conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, check_same_thread=False)
conn.row_factory = sqlite3.Row
items = load_items()
K = 10


def run_all() -> dict[str, list[int]]:
    out = {}
    for it in items:
        profile, prefs, _ = build_inputs(it, ROOT / "evals" / "match")
        res = feed.rank(conn, profile, prefs, limit=50, user_id=None, now=None)
        out[it["pid"]] = [_jid(r) for r in res]
    return out


full = run_all()

# ---- slim patches -------------------------------------------------------------------------------------------
orig_dense_search = R.dense_search
orig_fts_query = R.fts_query
_SIGN: dict[int, np.ndarray] = {}


def _sign_titles(index) -> np.ndarray:
    key = id(index)
    if key not in _SIGN:
        segs = [np.asarray(s, dtype=np.float32) for s in index.title_segs]
        X = np.concatenate(segs) if segs else np.zeros((0, 384), np.float32)
        _SIGN[key] = np.where(X > 0, 1.0, -1.0).astype(np.float32)[index.title_row]
    return _SIGN[key]


def slim_dense_search(
    index,
    title_q,
    body_q,
    meta,
    mask,
    k=R.DENSE_K,
    extra_ids=(),
    local=None,
    local_k=R.LOCAL_K,
    body_k=R.BODY_K,
    local_body_k=R.LOCAL_BODY_K,
):
    exact = orig_dense_search(
        index,
        title_q,
        body_q,
        meta,
        mask,
        k=k,
        extra_ids=extra_ids,
        local=local,
        local_k=local_k,
        body_k=0,
        local_body_k=0,
    )
    if not index.n_jobs:
        return exact
    S = _sign_titles(index)
    Q = np.where(np.asarray(title_q, np.float32).reshape(-1, 384) > 0, 1.0, -1.0).astype(np.float32)
    hsim = (S @ Q.T).max(axis=1) / 384.0  # = 1 - 2 * hamming / 384, same order as Hamming distance
    allowed = meta.contains(index.job_ids, mask)
    top = R._top(hsim, np.flatnonzero(allowed), k)
    ltop = np.zeros(0, np.int64)
    if local is not None:
        ltop = R._top(hsim, np.flatnonzero(meta.contains(index.job_ids, mask & local)), local_k)
    jid = index.job_ids
    ids, lids = [int(jid[i]) for i in top], [int(jid[i]) for i in ltop]
    # exact similarities for the candidates (the slim design fetches their float vectors by id)
    need = np.array(sorted(set(ids) | set(lids) | set(exact.title_sim)), dtype=np.int64)
    tq = np.asarray(title_q, np.float32).reshape(-1, 384)
    ts = index.title_sims_for(need, tq)
    title_sim = {int(j): float(np.nanmax(ts[n])) for n, j in enumerate(need) if not np.all(np.isnan(ts[n]))}
    body_sim = {}
    if body_q is not None:
        bs = index.body_sims_for(need, np.asarray(body_q, np.float32))
        body_sim = {int(j): float(bs[n]) for n, j in enumerate(need) if not np.isnan(bs[n])}
    dense = {j: title_sim[j] for j in title_sim}
    dense.update({j: v for j, v in exact.dense.items()})
    return R.DenseResult(ids=ids, title_sim=title_sim, body_sim=body_sim, dense=dense, local_ids=lids)


def slim_fts_query(profile, prefs, **kw):
    q = orig_fts_query(profile, prefs, **kw)
    return f"title : ({q})" if q else q


R.dense_search = slim_dense_search
R.fts_query = slim_fts_query
slim = run_all()

# ---- compare -------------------------------------------------------------------------------------------------
rows = []
for pid, f in full.items():
    s = slim[pid]
    f10, s10 = f[:K], s[:K]
    if not f10:
        continue
    rows.append(
        {
            "pid": pid,
            "overlap10": len(set(f10) & set(s10)) / len(f10),
            "top1_in_slim10": f10[0] in s10,
            "top3_in_slim10": sum(1 for j in f10[:3] if j in s10) / min(3, len(f10)),
            "full_n": len(f),
            "slim_n": len(s),
        }
    )
ov = [r["overlap10"] for r in rows]
report = {
    "queries": len(items),
    "compared": len(rows),
    "overlap_at_10_mean": round(statistics.mean(ov), 3),
    "overlap_at_10_median": round(statistics.median(ov), 3),
    "overlap_at_10_p10": round(sorted(ov)[max(0, len(ov) // 10 - 1)], 3),
    "full_top1_kept_in_slim_top10": round(sum(r["top1_in_slim10"] for r in rows) / len(rows), 3),
    "full_top3_kept_in_slim_top10": round(statistics.mean(r["top3_in_slim10"] for r in rows), 3),
    "worst5": sorted(rows, key=lambda r: r["overlap10"])[:5],
}
print(json.dumps(report, indent=2))
