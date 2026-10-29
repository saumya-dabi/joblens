"""Known-item retrieval eval for the P4 feed (PLAN P4: Recall@10 >= 0.85, MRR >= 0.6, zero hard-constraint
violations in the top 20).

    .venv/bin/python evals/match/eval.py [--ranker feed|stub] [--limit N] [--only p001,p002]
                                         [--depth 50] [--out evals/match/results.json] [--no-readme] [--llm]

For every pair in known_items.jsonl: parse the synthetic resume with the real rules parser (what a user gets with
the LLM disabled), build Preferences from the persona's stated preferences, call
rank(conn, profile, prefs, limit=depth) and score:

- hit: the target job, or any job that is the same posting (same fingerprint or canonical_url, or now holding one
  of the target's recorded (source, external id) pairs, i.e. it was merged or re-ingested), at rank <= 10. A result
  whose evidence["also_ids"] (same company + same title collapsed by the feed) contains the target also counts.
- stale: no member of that set is visible any more (closed, or older than 45 days); excluded from Recall/MRR and
  counted. MRR is the mean reciprocal rank of the first hit within the returned top `depth` (0 when absent).
- hard-negative leaks: a recorded hard negative (by id or fingerprint) in the top 20.
- constraint violations: every top-20 result is checked by constraints.check_job against the persona's prefs.

The live DB is opened read-only; the LLM is disabled (JOBLENS_LLM_ENABLED=0) unless --llm. Results go to
--out as JSON, and a run summary is appended to evals/match/README.md (Run log).
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sqlite3
import statistics
import sys
import time
import traceback
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from constraints import HARD_CODES, check_results  # noqa: E402

ITEMS = HERE / "known_items.jsonl"
README = HERE / "README.md"
TOP_K = 10
CHECK_K = 20
TARGETS = {"recall@10": 0.85, "mrr": 0.6, "violations_top20": 0}


def load_items(path: Path = ITEMS) -> list[dict]:
    return [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]


def open_live_ro() -> sqlite3.Connection:
    os.environ.pop("JOBLENS_DB_PATH", None)
    conn = sqlite3.connect(f"file:{ROOT / 'data' / 'joblens.db'}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def get_ranker(name: str) -> Callable[..., list[Any]]:
    if name == "stub":
        import stub_ranker

        return stub_ranker.rank
    try:
        mod = importlib.import_module("joblens.match.feed")
    except Exception as exc:  # ImportError, or the module failing at import time
        sys.exit(
            f"eval: cannot import joblens.match.feed ({type(exc).__name__}: {exc}).\n"
            "The P4 feed isn't built yet (or is broken). Run with --ranker stub for the BM25 baseline."
        )
    if not hasattr(mod, "rank"):
        sys.exit(
            "eval: joblens.match.feed has no rank(); expected rank(conn, profile, prefs, *, limit, ...)."
        )
    return mod.rank


def _visible_ids(conn: sqlite3.Connection, ids: set[int]) -> set[int]:
    if not ids:
        return set()
    q = f"SELECT id FROM visible_jobs WHERE owner_user_id IS NULL AND id IN ({','.join('?' * len(ids))})"
    return {r[0] for r in conn.execute(q, list(ids))}


def same_posting_ids(
    conn: sqlite3.Connection, job_id: int, fingerprint: str | None, url: str | None, sources: list
) -> set[int]:
    ids = {int(job_id)}
    if fingerprint:
        ids |= {r[0] for r in conn.execute("SELECT id FROM jobs WHERE fingerprint = ?", (fingerprint,))}
    if url:
        ids |= {r[0] for r in conn.execute("SELECT id FROM jobs WHERE canonical_url = ?", (url,))}
    for src, ext in sources or []:
        ids |= {
            r[0]
            for r in conn.execute(
                "SELECT job_id FROM job_sources WHERE source_id = ? AND external_id = ?", (src, ext)
            )
        }
    return ids


def resolve_target(conn: sqlite3.Connection, item: dict) -> tuple[set[int], str]:
    """(visible ids that count as the target, status): status is 'ok', 'moved' (only an alias is visible) or
    'stale' (nothing visible)."""
    ids = same_posting_ids(
        conn, item["job_id"], item.get("fingerprint"), item.get("canonical_url"), item.get("sources") or []
    )
    vis = _visible_ids(conn, ids)
    if not vis:
        return set(), "stale"
    return vis, "ok" if item["job_id"] in vis else "moved"


def _jid(r: Any) -> int:
    if isinstance(r, dict):
        return int(r["job_id"])
    return int(r.job_id)


def _also(r: Any) -> list[int]:
    """Ids the result stands for besides its own: the feed collapses same-company same-title postings (the same
    job in several cities) into one entry and lists the others in evidence["also_ids"]."""
    ev = r.get("evidence") if isinstance(r, dict) else getattr(r, "evidence", None)
    return [int(x) for x in ((ev or {}).get("also_ids") or [])]


def build_inputs(item: dict, base: Path) -> tuple[Any, Any, str]:
    from joblens.profile.models import Preferences
    from joblens.profile.rules import parse_text

    text = (base / item["resume"]).read_text()
    return parse_text(text), Preferences(**item["prefs"]), text


def evaluate(
    conn: sqlite3.Connection,
    items: list[dict],
    rank_fn: Callable[..., list[Any]],
    *,
    base: Path = HERE,
    depth: int = 50,
    now: datetime | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    depth = max(depth, CHECK_K)
    per: list[dict[str, Any]] = []
    for it in items:
        rec: dict[str, Any] = {"pid": it["pid"], "industry": it["industry"], "job_id": it["job_id"]}
        rec["country"] = it.get("country")
        rec["workplace"] = it.get("workplace")
        targets, status = resolve_target(conn, it)
        rec["target_status"] = status
        try:
            profile, prefs, _ = build_inputs(it, base)
            rec["parsed_title"] = (profile.titles or [""])[0]
            t0 = time.perf_counter()
            results = rank_fn(conn, profile, prefs, limit=depth, user_id=None, now=now)
            rec["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            ids = [_jid(r) for r in results]
            also = [_also(r) for r in results]
        except Exception as exc:  # a crash is a miss, reported
            rec["error"] = f"{type(exc).__name__}: {exc}"
            rec["traceback"] = traceback.format_exc(limit=4)
            ids, also = [], []
            prefs = None
        rec["returned"] = len(ids)
        # a hit is the target itself, or a collapsed entry whose also_ids contain it (the same posting)
        rank = next(
            (
                i
                for i, (j, more) in enumerate(zip(ids, also, strict=True), 1)
                if j in targets or targets & set(more)
            ),
            None,
        )
        if rank is not None and ids[rank - 1] not in targets:
            rec["hit_via_also_ids"] = True
        rec["rank"] = rank
        rec["hit@10"] = bool(rank and rank <= TOP_K)
        rec["hit@20"] = bool(rank and rank <= CHECK_K)
        rec["rr"] = 1.0 / rank if rank else 0.0
        top = ids[:CHECK_K]
        neg_ids = {n["job_id"] for n in it.get("hard_negatives") or []}
        neg_fps = {n.get("fingerprint") for n in it.get("hard_negatives") or []} - {None}
        checks = check_results(conn, top, prefs, now=now) if prefs is not None and top else []
        fp_of = {}
        if neg_fps and top:
            q = f"SELECT id, fingerprint FROM jobs WHERE id IN ({','.join('?' * len(top))})"
            fp_of = {r[0]: r[1] for r in conn.execute(q, top)}
        rec["n_hard_negatives"] = len(neg_ids)
        rec["hard_negative_leaks"] = [
            {"job_id": j, "rank": i}
            for i, j in enumerate(top, 1)
            if j in neg_ids or fp_of.get(j) in neg_fps or neg_ids & set(also[i - 1])
        ]
        rec["violations"] = [c for c in checks if c["hard"]]
        rec["soft_warnings"] = Counter(s for c in checks for s in c["soft"])
        rec["top5"] = ids[:5]
        per.append(rec)
        mark = "HIT " if rec["hit@10"] else ("STALE" if status == "stale" else "miss")
        log(
            f"{it['pid']} {mark:<5} rank={rank!s:<4} {rec.get('latency_ms', '-')!s:>8} ms "
            f"viol={len(rec['violations'])} leaks={len(rec['hard_negative_leaks'])} "
            f"{it['industry']:<26} {it['title'][:48]}"
            + (f"  ERROR {rec['error'][:80]}" if "error" in rec else "")
        )
    return {"summary": summarise(per), "items": per}


def _pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = max(0, min(len(xs) - 1, round(q * (len(xs) - 1))))
    return round(xs[k], 1)


def split_of(pid: str) -> str:
    """DEV = even pair number, HELD = odd. Tune on DEV only; HELD is the honest measurement."""
    return "dev" if int(pid.lstrip("p")) % 2 == 0 else "held"


def _split_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    live = [r for r in rows if r["target_status"] != "stale"]
    n = len(live)
    return {
        "evaluated": n,
        "recall@10": round(sum(r["hit@10"] for r in live) / n, 4) if n else None,
        "recall@20": round(sum(r["hit@20"] for r in live) / n, 4) if n else None,
        "mrr": round(sum(r["rr"] for r in live) / n, 4) if n else None,
        "violations_top20": sum(len(r["violations"]) for r in rows),
        "hard_negative_leaks": sum(len(r["hard_negative_leaks"]) for r in rows),
    }


def summarise(per: list[dict[str, Any]]) -> dict[str, Any]:
    live = [r for r in per if r["target_status"] != "stale"]
    n = len(live)
    by_ind: dict[str, list[bool]] = defaultdict(list)
    by_country: dict[str, list[bool]] = defaultdict(list)
    for r in live:
        by_ind[r["industry"]].append(r["hit@10"])
        key = "remote" if r.get("workplace") == "remote" else (r.get("country") or "?")
        by_country[key].append(r["hit@10"])
    viol = Counter(code for r in per for v in r["violations"] for code in v["hard"])
    soft: Counter = Counter()
    for r in per:
        soft.update(r["soft_warnings"])
    lat = [r["latency_ms"] for r in per if "latency_ms" in r]
    s = {
        "pairs": len(per),
        "evaluated": n,
        "stale": len(per) - n,
        "moved": sum(1 for r in per if r["target_status"] == "moved"),
        "errors": sum(1 for r in per if "error" in r),
        "recall@10": round(sum(r["hit@10"] for r in live) / n, 4) if n else None,
        "recall@20": round(sum(r["hit@20"] for r in live) / n, 4) if n else None,
        "mrr": round(sum(r["rr"] for r in live) / n, 4) if n else None,
        "per_industry_recall@10": {k: round(sum(v) / len(v), 3) for k, v in sorted(by_ind.items())},
        "per_industry_n": {k: len(v) for k, v in sorted(by_ind.items())},
        "per_country_recall@10": {k: round(sum(v) / len(v), 3) for k, v in sorted(by_country.items())},
        "hard_negative_personas": sum(1 for r in per if r.get("n_hard_negatives")),
        "hard_negatives": sum(r.get("n_hard_negatives", 0) for r in per),
        "hard_negative_leaks": sum(len(r["hard_negative_leaks"]) for r in per),
        "violations_top20": sum(len(r["violations"]) for r in per),
        "violations_by_code": {c: viol.get(c, 0) for c in HARD_CODES},
        "queries_with_violations": sum(1 for r in per if r["violations"]),
        "soft_warnings_top20": dict(soft),
        "latency_ms": {
            "mean": round(statistics.fmean(lat), 1) if lat else None,
            "p50": _pct(lat, 0.5),
            "p95": _pct(lat, 0.95),
            "max": round(max(lat), 1) if lat else None,
        },
    }
    s["by_split"] = {
        sp: _split_metrics([r for r in per if split_of(r["pid"]) == sp])
        for sp in ("dev", "held")
        if any(split_of(r["pid"]) == sp for r in per)
    }
    s["pass"] = {
        "recall@10": s["recall@10"] is not None and s["recall@10"] >= TARGETS["recall@10"],
        "mrr": s["mrr"] is not None and s["mrr"] >= TARGETS["mrr"],
        "violations_top20": s["violations_top20"] == 0 and s["hard_negative_leaks"] == 0,
    }
    return s


def print_summary(s: dict[str, Any], ranker: str) -> None:
    ok = lambda b: "PASS" if b else "FAIL"  # noqa: E731
    print(f"\n== match eval ({ranker}) ==")
    print(
        f"pairs {s['pairs']}  evaluated {s['evaluated']}  stale {s['stale']}  moved {s['moved']}  errors {s['errors']}"
    )
    print(f"Recall@10 {s['recall@10']}  [{ok(s['pass']['recall@10'])} >= {TARGETS['recall@10']}]")
    print(f"Recall@20 {s['recall@20']}")
    print(f"MRR       {s['mrr']}  [{ok(s['pass']['mrr'])} >= {TARGETS['mrr']}]")
    print(
        f"top-20 hard-constraint violations {s['violations_top20']} {s['violations_by_code']}; "
        f"hard-negative leaks {s['hard_negative_leaks']}  [{ok(s['pass']['violations_top20'])} == 0]"
    )
    print(f"soft warnings in top 20: {s['soft_warnings_top20']}")
    lat = s["latency_ms"]
    print(f"latency per query ms: mean {lat['mean']}  p50 {lat['p50']}  p95 {lat['p95']}  max {lat['max']}")
    for sp, m in s.get("by_split", {}).items():
        print(
            f"{sp:<5} n={m['evaluated']}  R@10 {m['recall@10']}  R@20 {m['recall@20']}  MRR {m['mrr']}  "
            f"viol {m['violations_top20']}  leaks {m['hard_negative_leaks']}"
        )
    print("per-industry Recall@10:")
    for k, v in s["per_industry_recall@10"].items():
        print(f"  {k:<26} {v:.2f}  (n={s['per_industry_n'][k]})")
    print(
        "per-country Recall@10: " + ", ".join(f"{k} {v:.2f}" for k, v in s["per_country_recall@10"].items())
    )


def append_readme(s: dict[str, Any], ranker: str, out: Path, path: Path = README) -> None:
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lat = s["latency_ms"]
    worst = sorted(s["per_industry_recall@10"].items(), key=lambda kv: kv[1])[:3]
    line = (
        f"| {stamp} | {ranker} | {s['pairs']} | {s['evaluated']} | {s['stale']} | {s['recall@10']} | "
        f"{s['recall@20']} | {s['mrr']} | {s['violations_top20']} | {s['hard_negative_leaks']} | "
        f"{lat['p50']} / {lat['p95']} | {s['errors']} | "
        + ", ".join(f"{k} {v:.2f}" for k, v in worst)
        + f" | `{out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}` |\n"
    )
    text = path.read_text() if path.exists() else ""
    head = "## Run log\n"
    cols = (
        "| when | ranker | pairs | evaluated | stale | R@10 | R@20 | MRR | viol@20 | neg leaks | ms p50 / p95 "
        "| errors | weakest industries | results |\n|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|---|---|\n"
    )
    if head not in text:
        text = text.rstrip("\n") + "\n\n" + head + "\n" + cols
    path.write_text(text.rstrip("\n") + "\n" + line)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ranker", choices=["feed", "stub"], default="feed")
    ap.add_argument("--limit", type=int, help="evaluate only the first N pairs")
    ap.add_argument("--only", help="comma-separated pids")
    ap.add_argument("--split", choices=["dev", "held"], help="only the DEV (even) or HELD-OUT (odd) pairs")
    ap.add_argument("--depth", type=int, default=50, help="results requested per query (MRR cut-off)")
    ap.add_argument("--items", type=Path, default=ITEMS)
    ap.add_argument("--out", type=Path, default=HERE / "results.json")
    ap.add_argument("--no-readme", action="store_true", help="don't append the run to README.md")
    ap.add_argument(
        "--llm", action="store_true", help="leave the LLM enabled (default: JOBLENS_LLM_ENABLED=0)"
    )
    args = ap.parse_args()
    if not args.llm:
        os.environ["JOBLENS_LLM_ENABLED"] = "0"
    rank_fn = get_ranker(args.ranker)
    items = load_items(args.items)
    if args.only:
        keep = set(args.only.split(","))
        items = [it for it in items if it["pid"] in keep]
    if args.split:
        items = [it for it in items if split_of(it["pid"]) == args.split]
    if args.limit:
        items = items[: args.limit]
    conn = open_live_ro()
    t0 = time.perf_counter()
    res = evaluate(conn, items, rank_fn, base=args.items.parent, depth=args.depth)
    res["summary"]["ranker"] = args.ranker
    res["summary"]["wall_s"] = round(time.perf_counter() - t0, 1)
    res["summary"]["run_at"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    print_summary(res["summary"], args.ranker)
    args.out.write_text(json.dumps(res, indent=1, default=str))
    print(f"\nwrote {args.out}")
    if not args.no_readme:
        append_readme(res["summary"], args.ranker, args.out.resolve())
        print(f"appended run summary to {README}")


if __name__ == "__main__":
    main()
