"""P5 acceptance: "the first feed in under 60 s from upload", measured against a running JobLens server.

    .venv/bin/python evals/web/first_feed.py --base http://127.0.0.1:8721 [--no-llm] [--md evals/web/FIRST_FEED.md]

For each of 5 fictional resumes from evals/match/resumes/ (5 different industries) it:
1. starts a clock and uploads the resume (POST /api/profile, multipart, as a new guest),
2. polls GET /api/feed/{profile_id}?limit=20 until it returns 200 with at least one item, and stops the clock
   (the time a user waits from pressing upload until the feed has jobs in it),
3. waits (outside the timing) for the background LLM profile merge to finish, so nothing writes after cleanup,
4. deletes the guest's data with DELETE /api/me.

The jl_sid cookie is Secure, so over plain http it is sent by hand. Uploads go one after the other; the first one
also pays the server's cold start (vector index, metadata snapshot and query-model load). Exit code 1 when any
resume misses the 60 s budget or never gets a feed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
RESUMES = ROOT / "evals" / "match" / "resumes"
DEFAULT_RESUMES = (
    "001_software_engineering.txt",
    "036_healthcare_nursing.txt",
    "032_finance_accounting.txt",
    "026_sales.txt",
    "060_hospitality_retail.txt",
)
BUDGET_S = 60.0
FEED_TIMEOUT_S = 120.0
LLM_WAIT_S = 120.0


def run_one(base: str, path: Path, use_llm: bool) -> dict:
    out: dict = {"resume": path.name}
    with httpx.Client(base_url=base, timeout=130.0) as c:
        t0 = time.perf_counter()
        r = c.post(
            "/api/profile",
            files={"file": (path.name, path.read_bytes(), "text/plain")},
            data={"use_llm": "1" if use_llm else "0"},
        )
        out["upload_s"] = round(time.perf_counter() - t0, 2)
        if r.status_code != 201:
            out["error"] = f"upload HTTP {r.status_code}: {r.text[:200]}"
            return out
        body = r.json()
        token = r.cookies.get("jl_sid")
        pid = body["profile_id"]
        out["llm"] = body.get("llm")
        headers = {"Cookie": f"jl_sid={token}"}
        polls, feed = 0, None
        while time.perf_counter() - t0 < FEED_TIMEOUT_S:
            polls += 1
            fr = c.get(f"/api/feed/{pid}", params={"limit": 20}, headers=headers)
            if fr.status_code == 200 and fr.json().get("items"):
                feed = fr.json()
                break
            time.sleep(0.25)
        out["first_feed_s"] = round(time.perf_counter() - t0, 2)
        out["polls"] = polls
        if feed is None:
            out["error"] = "no non-empty feed within the timeout"
        else:
            out["total"] = feed["total"]
            out["server_rank_ms"] = feed.get("timing_ms", {}).get("total_ms")
            out["server_request_ms"] = feed.get("timing_ms", {}).get("request_ms")
            out["top3"] = [
                f"{it['title']} @ {it['company_name']} ({it['score']})" for it in feed["items"][:3]
            ]
        # outside the timing: let the background LLM merge finish before deleting the data
        t1 = time.perf_counter()
        status = out.get("llm")
        while status == "pending" and time.perf_counter() - t1 < LLM_WAIT_S:
            time.sleep(1.0)
            status = c.get(f"/api/profile/{pid}", headers=headers).json().get("llm")
        out["llm_final"] = status
        out["llm_done_s"] = round(time.perf_counter() - t0, 1) if out.get("llm") == "pending" else None
        d = c.delete("/api/me", headers=headers)
        out["deleted"] = d.json().get("deleted") if d.status_code == 200 else f"HTTP {d.status_code}"
    return out


def markdown(results: list[dict], base: str, use_llm: bool) -> str:
    ok = [r for r in results if "error" not in r]
    worst = max((r["first_feed_s"] for r in ok), default=None)
    passed = len(ok) == len(results) and worst is not None and worst < BUDGET_S
    lines = [
        "# First feed from upload (P5 acceptance)",
        "",
        f"Run {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')} by `evals/web/first_feed.py` against a local server "
        f"({base}) on the live database; LLM profile merge {'on' if use_llm else 'off'} (it runs in the background "
        "and the feed doesn't wait for it). The clock runs from sending the upload until GET /api/feed returns a "
        "non-empty page. Uploads run one after another, so the first one includes the server's cold start.",
        "",
        "| # | resume (fictional) | upload s | first feed s | polls | feed total | server rank ms | LLM merge (from upload, 1 s polls) |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for i, r in enumerate(results, 1):
        if "error" in r:
            lines.append(f"| {i} | {r['resume']} | {r.get('upload_s', '')} | ERROR | | | | {r['error']} |")
            continue
        llm = r.get("llm_final") or ""
        if r.get("llm_done_s") is not None:
            llm += f" (done by {r['llm_done_s']} s)"
        lines.append(
            f"| {i} | {r['resume']} | {r['upload_s']} | {r['first_feed_s']} | {r['polls']} | {r['total']} | "
            f"{r.get('server_rank_ms')} | {llm} |"
        )
    lines += [
        "",
        f"**Max first feed: {worst} s** (budget {BUDGET_S:.0f} s) -> **{'PASS' if passed else 'FAIL'}**.",
        "",
        "Top results per resume (sanity check):",
        "",
    ]
    for r in ok:
        lines.append(f"- {r['resume']}: " + "; ".join(r.get("top3", [])))
    lines += ["", "Cleanup: every guest session was deleted with DELETE /api/me:", ""]
    for r in results:
        lines.append(f"- {r['resume']}: {json.dumps(r.get('deleted'))}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True, help="server URL, e.g. http://127.0.0.1:8721")
    ap.add_argument("--no-llm", action="store_true", help="upload with use_llm=0 (no background LLM merge)")
    ap.add_argument("--resumes", nargs="*", default=list(DEFAULT_RESUMES))
    ap.add_argument("--md", type=Path, help="write the markdown report here")
    ap.add_argument("--json", type=Path, help="write the raw results here")
    args = ap.parse_args(argv)
    base = args.base.rstrip("/")
    results = []
    for name in args.resumes:
        res = run_one(base, RESUMES / name, use_llm=not args.no_llm)
        print(json.dumps(res), flush=True)
        results.append(res)
    report = markdown(results, base, not args.no_llm)
    print(report)
    if args.md:
        args.md.write_text(report, encoding="utf-8")
    if args.json:
        args.json.write_text(json.dumps(results, indent=2), encoding="utf-8")
    ok = all("error" not in r and r["first_feed_s"] < BUDGET_S for r in results)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
