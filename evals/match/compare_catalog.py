"""Catalog-path drift and latency (DR-032): the feed on the real slim catalog (Postgres + Turso) against the SQLite
path, on the same jobs.

Prerequisite: `joblens catalog-sync --migrate` from the same SQLite database and vector store, so both paths hold the
same visible jobs. Unlike compare_slim.py (a simulation on SQLite), this runs the production catalog code end to
end, network round trips included, so its latency is what a serverless function near the stores would see plus the
distance from this machine to the stores.

Queries: the 70 synthetic, fictional eval resumes and their stated preferences (evals/match/known_items.jsonl).
Run from the repo root with JOBLENS_DB_PATH, JOBLENS_VECTORS_DIR and the four catalog variables set:
  .venv/bin/python evals/match/compare_catalog.py
"""

from __future__ import annotations

import json
import os
import sqlite3
import statistics
import sys
import time
from pathlib import Path

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals" / "match"))
os.environ.setdefault("JOBLENS_LLM_ENABLED", "0")

from eval import _jid, build_inputs, load_items  # noqa: E402

from joblens.catalog.backend import get_backend  # noqa: E402
from joblens.match import feed  # noqa: E402

DB = os.environ["JOBLENS_DB_PATH"]
conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, check_same_thread=False)
conn.row_factory = sqlite3.Row
items = load_items()
K = 10
LIMIT = 50


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(p * len(xs)))], 1) if xs else 0.0


def run_all(catalog) -> tuple[dict[str, list[int]], list[dict]]:
    out, timings = {}, []
    for it in items:
        profile, prefs, _ = build_inputs(it, ROOT / "evals" / "match")
        timing: dict = {}
        t = time.perf_counter()
        res = feed.rank_all(conn, profile, prefs, user_id=None, catalog=catalog, timing=timing)[:LIMIT]
        timing["wall_ms"] = round((time.perf_counter() - t) * 1000, 1)
        out[it["pid"]] = [_jid(r) for r in res]
        timings.append(timing)
    return out, timings


backend = get_backend()
run_all(None)  # warm the SQLite snapshot and the query-vector cache, so neither path pays them below
full, t_full = run_all(None)
run_all(backend)  # warm the Postgres pool connection and plan caches
cat, t_cat = run_all(backend)

rows = []
for pid, f in full.items():
    c = cat[pid]
    f10, c10 = f[:K], c[:K]
    if not f10:
        continue
    rows.append(
        {
            "pid": pid,
            "overlap10": len(set(f10) & set(c10)) / len(f10),
            "top1_in_cat10": f10[0] in c10,
            "top3_in_cat10": sum(1 for j in f10[:3] if j in c10) / min(3, len(f10)),
            "full_n": len(f),
            "cat_n": len(c),
        }
    )
ov = [r["overlap10"] for r in rows]


def lat(ts: list[dict], key: str) -> dict:
    xs = [t[key] for t in ts if t.get(key) is not None]
    return {"p50": pct(xs, 0.5), "p95": pct(xs, 0.95), "max": pct(xs, 1.0)}


report = {
    "queries": len(items),
    "compared": len(rows),
    "catalog_jobs": backend.n_jobs(),
    "sqlite_index_jobs": t_full[0].get("index_jobs") if t_full else None,
    "overlap_at_10_mean": round(statistics.mean(ov), 3) if ov else None,
    "overlap_at_10_median": round(statistics.median(ov), 3) if ov else None,
    "full_top1_kept_in_cat_top10": round(sum(r["top1_in_cat10"] for r in rows) / len(rows), 3)
    if rows
    else None,
    "full_top3_kept_in_cat_top10": round(statistics.mean(r["top3_in_cat10"] for r in rows), 3)
    if rows
    else None,
    "latency_ms": {
        "sqlite_wall": lat(t_full, "wall_ms"),
        "catalog_wall": lat(t_cat, "wall_ms"),
        "catalog_bm25": lat(t_cat, "bm25_ms"),
        "catalog_dense": lat(t_cat, "dense_ms"),
        "catalog_vectors": lat(t_cat, "vectors_ms"),
        "catalog_fetch": lat(t_cat, "fetch_ms"),
    },
    "worst5": sorted(rows, key=lambda r: r["overlap10"])[:5],
}
print(json.dumps(report, indent=2))
