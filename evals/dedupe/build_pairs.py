"""Sample 100 candidate duplicate pairs from the live index (read-only) for the dedupe eval.

    .venv/bin/python evals/dedupe/build_pairs.py [--db data/joblens.db] [--extra data/dev-feeds.db ...] [--fetch]

Mix (see README.md): 40 same-company / similar-title pairs (cross-source, same-board repeats that the fingerprint
already merged, near-miss titles), 30 same-company same-title different-location pairs, 30 near-duplicate
description pairs (MinHash LSH). Each side keeps its key fields, the first 300 characters of the description and a
MinHash signature of the full description so eval.py can re-run `is_duplicate` offline.

Labels live in labels.jsonl (pair_id -> is_dup + rationale, written by a human reviewer) and are merged into
pairs.jsonl. `--fetch` downloads the individual postings of fingerprint-merged Greenhouse pairs (the index keeps one
description per merged job) from the public Greenhouse board API, cached under .cache/dedupe/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from joblens.ingest.dedupe import (  # noqa: E402
    candidate_pairs,
    desc_signature,
    title_similarity,
    title_tokens,
)
from joblens.ingest.normalize import canonical_url, clean_text, norm_key  # noqa: E402

HERE = Path(__file__).resolve().parent
CACHE = ROOT / ".cache" / "dedupe"


def ro(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


SQL = """
SELECT j.id, js.source_id, js.external_id, js.source_url, j.title, j.company_name, j.location_raw, j.workplace,
       j.canonical_url, j.description_text
FROM jobs j JOIN job_sources js ON js.job_id = j.id
WHERE j.closed_at IS NULL AND j.owner_user_id IS NULL
"""


def load(path: str, tag: str) -> list[dict]:
    out = []
    for r in ro(path).execute(SQL):
        d = dict(r)
        d["db"] = tag
        out.append(d)
    return out


def side(r: dict) -> dict:
    desc = r.get("description_text") or ""
    return {
        "source_id": r["source_id"],
        "external_id": r["external_id"],
        "title": r["title"],
        "company_name": r["company_name"],
        "location_raw": r["location_raw"],
        "workplace": r["workplace"],
        "url": r.get("source_url") or r.get("canonical_url"),
        "canonical_url": canonical_url(r.get("source_url")) or r.get("canonical_url"),
        "desc_300": desc[:300],
        "desc_len": len(desc),
        "desc_sig": desc_signature(desc).to_hex() if desc else None,
    }


def pair_id(a: dict, b: dict) -> str:
    keys = sorted([f"{a['source_id']}:{a['external_id']}", f"{b['source_id']}:{b['external_id']}"])
    return hashlib.sha1("|".join(keys).encode()).hexdigest()[:12]


def fetch_greenhouse(slug: str, gid: str) -> dict | None:
    import httpx

    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"gh_{slug}_{gid}.json"
    if path.exists():
        data = json.loads(path.read_text())
        return data or None
    try:
        resp = httpx.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{gid}", timeout=20)
        data = resp.json() if resp.status_code == 200 else {}
    except Exception:
        data = {}
    path.write_text(json.dumps(data))
    time.sleep(0.3)
    return data or None


TARGETS = {
    "A_cross_source": 24,
    "A_fingerprint_merged": 10,
    "A_similar_title": 6,
    "B_same_title_other_location": 30,
    "C_near_duplicate_text": 30,
}
C_MIN_JACCARD = 0.8


def c_ok(rec: dict) -> bool:
    """A near-duplicate-text pair must really have near-duplicate text (estimated Jaccard >= 0.8)."""
    from joblens.ingest.dedupe import DescSig, sig_similarity

    a, b = rec["a"].get("desc_sig"), rec["b"].get("desc_sig")
    return bool(a and b) and sig_similarity(DescSig.from_hex(a), DescSig.from_hex(b))[0] >= C_MIN_JACCARD


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data" / "joblens.db"))
    ap.add_argument(
        "--extra", nargs="*", default=[str(ROOT / "data" / "dev-feeds.db"), str(ROOT / "data" / "dev-ats.db")]
    )
    ap.add_argument("--seed", type=int, default=29)
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument(
        "--fresh", action="store_true", help="ignore the existing pairs.jsonl instead of topping it up"
    )
    ap.add_argument("--out", default=str(HERE / "pairs.jsonl"))
    ap.add_argument(
        "--scale", type=float, default=1.0, help="shrink the per-kind targets (e.g. 0.4 for a holdout)"
    )
    ap.add_argument("--exclude", nargs="*", default=[], help="pairs files whose pairs must not be re-sampled")
    args = ap.parse_args()
    rng = random.Random(args.seed)
    targets = {k: max(1, round(v * args.scale)) for k, v in TARGETS.items()}

    # The labelled set is frozen: keep existing pairs (up to each category's target) and only top up.
    records: list[dict] = []
    seen: set[str] = set()
    for path in args.exclude:
        for line in Path(path).read_text(encoding="utf-8").split("\n"):
            if line.strip():
                seen.add(json.loads(line)["pair_id"])
    count = dict.fromkeys(TARGETS, 0)
    out_path = Path(args.out)
    if out_path.exists() and not args.fresh:
        for line in out_path.read_text().split("\n"):
            if not line.strip():
                continue
            rec = json.loads(line)
            kind = rec["kind"]
            if kind not in targets or count[kind] >= targets[kind]:
                continue
            if kind == "C_near_duplicate_text" and not c_ok(rec):
                continue
            records.append(rec)
            seen.add(rec["pair_id"])
            count[kind] += 1

    main_rows = load(args.db, "main")
    extra_rows = [r for p in args.extra if Path(p).exists() for r in load(p, Path(p).stem)]
    print(f"loaded {len(main_rows)} main + {len(extra_rows)} extra postings", file=sys.stderr)

    def add(kind: str, a: dict, b: dict) -> bool:
        pid = pair_id(a, b)
        if count[kind] >= targets[kind] or pid in seen:
            return False
        if (a["source_id"], a["external_id"]) == (b["source_id"], b["external_id"]):
            return False
        rec = {"pair_id": pid, "kind": kind, "a": side(a), "b": side(b)}
        if kind == "C_near_duplicate_text" and not c_ok(rec):
            return False
        seen.add(pid)
        records.append(rec)
        count[kind] += 1
        return True

    by_company: dict[str, list[dict]] = {}
    for r in main_rows:
        by_company.setdefault(norm_key(r["company_name"]), []).append(r)

    # A1: cross-source, same company, similar title (at most 2 per company).
    cross = []
    for r in extra_rows:
        for m in by_company.get(norm_key(r["company_name"]), []):
            if title_similarity(r["title"], m["title"]) >= 0.6:
                cross.append((m, r))
    rng.shuffle(cross)
    cross.sort(key=lambda p: -title_similarity(p[0]["title"], p[1]["title"]))  # exact-title matches first
    per_company: dict[str, int] = {}
    for rec in records:
        if rec["kind"] == "A_cross_source":
            k = norm_key(rec["a"]["company_name"])
            per_company[k] = per_company.get(k, 0) + 1
    for m, r in cross:
        k = norm_key(m["company_name"])
        if per_company.get(k, 0) < 2 and add("A_cross_source", m, r):
            per_company[k] = per_company.get(k, 0) + 1

    # A2: same-board repeats the fingerprint already merged into one job (two source rows).
    merged: dict[int, list[dict]] = {}
    for r in main_rows:
        merged.setdefault(r["id"], []).append(r)
    groups = [g for g in merged.values() if len(g) >= 2 and g[0]["source_id"] == "greenhouse"]
    rng.shuffle(groups)
    for g in groups:
        if count["A_fingerprint_merged"] >= targets["A_fingerprint_merged"]:
            break
        a, b = g[0], g[1]
        if args.fetch:
            got = []
            for r in (a, b):
                slug, _, gid = r["external_id"].partition(":")
                data = fetch_greenhouse(slug, gid)
                if not data:
                    break
                got.append(
                    dict(r, title=data.get("title") or r["title"],
                         location_raw=(data.get("location") or {}).get("name") or r["location_raw"],
                         description_text=clean_text(data.get("content")))
                )  # fmt: skip
            if len(got) < 2:
                continue
            a, b = got
        add("A_fingerprint_merged", a, b)

    # A3: same company, similar but not identical titles.
    companies = [c for c, rows in by_company.items() if len(rows) >= 2]
    rng.shuffle(companies)
    for c in companies * 3:
        if count["A_similar_title"] >= targets["A_similar_title"]:
            break
        a, b = rng.sample(by_company[c], 2)
        if 0.6 <= title_similarity(a["title"], b["title"]) < 1.0:
            add("A_similar_title", a, b)

    # B: same company, same title, different location.
    same_title: dict[tuple[str, frozenset], list[dict]] = {}
    for r in main_rows:
        same_title.setdefault((norm_key(r["company_name"]), title_tokens(r["title"])), []).append(r)
    groups_b = [g for g in same_title.values() if len({x["location_raw"] for x in g}) >= 2]
    rng.shuffle(groups_b)
    for g in groups_b:
        if count["B_same_title_other_location"] >= targets["B_same_title_other_location"]:
            break
        a, b = rng.sample(g, 2)
        if a["location_raw"] != b["location_raw"]:
            add("B_same_title_other_location", a, b)

    # C: near-duplicate descriptions (MinHash LSH on a sample, then estimated Jaccard >= 0.8), one pair per company.
    pool = [r for r in main_rows + extra_rows if len(r.get("description_text") or "") > 600]
    rng.shuffle(pool)
    pool = pool[:12000]
    sigs = [{"desc_sig": desc_signature(r["description_text"])} for r in pool]
    cands = sorted(candidate_pairs(sigs))
    rng.shuffle(cands)
    used_company = {norm_key(r["a"]["company_name"]) for r in records if r["kind"] == "C_near_duplicate_text"}
    for i, j in cands:
        if count["C_near_duplicate_text"] >= targets["C_near_duplicate_text"]:
            break
        a, b = pool[i], pool[j]
        k = norm_key(a["company_name"])
        if k not in used_company and add("C_near_duplicate_text", a, b):
            used_company.add(k)

    labels = {}
    lpath = HERE / "labels.jsonl"
    if lpath.exists():
        for line in lpath.read_text().split("\n"):
            if line.strip():
                d = json.loads(line)
                labels[d["pair_id"]] = d
    order = list(TARGETS)
    records.sort(key=lambda r: order.index(r["kind"]))
    with open(args.out, "w") as fh:
        for rec in records:
            lab = labels.get(rec["pair_id"], {})
            rec["is_dup"], rec["rationale"] = lab.get("is_dup"), lab.get("rationale")
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    unlabelled = sum(1 for r in records if r["is_dup"] is None)
    print(f"wrote {len(records)} pairs to {args.out}: {count}; unlabelled {unlabelled}")


if __name__ == "__main__":
    main()
