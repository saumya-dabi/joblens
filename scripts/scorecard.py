"""P9 judge: measure every scorecard row (docs/PLAN.md "P9 Iterate to launch quality") and write the scorecard.

    .venv/bin/python scripts/scorecard.py                       # all rows S1-S13
    .venv/bin/python scripts/scorecard.py --rows S1,S12         # re-measure some rows, keep the others
    .venv/bin/python scripts/scorecard.py --base-url https://getjoblens.vercel.app

Writes evals/scorecard.json (one object per row: id, metric, value, target, pass, command, details, measured_at,
data), evals/SCORECARD.md (table + timestamp + git HEAD) and appends one summary line to
evals/scorecard_history.jsonl. With --rows, the other rows keep their previous values and their own measured_at.

Design:
- Each row is measured in its own child process (`--_measure SN`) with a hard timeout; the whole process group is
  killed on timeout. A row that can't be measured (timeout, exception, missing file) FAILS with the error in its
  details; nothing passes by default.
- Measuring (scripts/scorecard_measure.py, network/DB/subprocesses) is separate from judging: `judge_sN(measurement)
  -> (pass, value_str)` below are pure functions over the measurement dict, so tests/test_scorecard.py feeds each a
  known-bad and a known-good input without network or database.
- Targets are fixed by PLAN.md. Never lower them here.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EVALS = ROOT / "evals"
JSON_OUT = EVALS / "scorecard.json"
MD_OUT = EVALS / "SCORECARD.md"
HISTORY = EVALS / "scorecard_history.jsonl"
WORK = ROOT / ".cache" / "scorecard"
DEFAULT_BASE = "https://getjoblens.vercel.app"
MARK = "@@SCORECARD@@"
S1_BASELINE_TESTS = 612  # pytest count measured at the start of run 6, before the scorecard existed

Measurement = dict[str, Any]
Verdict = tuple[bool, str]


# ------------------------------------------------------------------------------------------------ shared parsing


FINDING_HEADER = ("id", "severity", "status", "finding", "evidence")
SEVERITIES = ("high", "medium", "low", "info")
STATUSES = ("open", "fixed", "accepted")


def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in re.split(r"(?<!\\)\|", s)]


def parse_findings(md: str) -> dict[str, Any]:
    """Parse every findings table (header `| ID | Severity | Status | Finding | Evidence |`) in a QA.md /
    SECURITY.md text. Returns {tables, rows: [{id, severity, status, finding, evidence}], bad_rows}. Rows whose
    severity or status is outside the contract are reported in bad_rows (and judged as open findings)."""
    rows: list[dict[str, str]] = []
    bad: list[str] = []
    tables = 0
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        head = [c.lower() for c in _cells(lines[i])] if lines[i].strip().startswith("|") else []
        if tuple(head[:5]) == FINDING_HEADER:
            tables += 1
            i += 1
            if i < len(lines) and re.fullmatch(r"\|?[\s:\-|]+\|?", lines[i].strip()):
                i += 1
            while i < len(lines) and lines[i].strip().startswith("|"):
                c = _cells(lines[i])
                c += [""] * (5 - len(c))
                row: dict[str, str] = dict(zip(FINDING_HEADER, c[:5], strict=True))
                sev = re.sub(r"[*_`]", "", row["severity"]).strip().lower()
                st = re.sub(r"[*_`]", "", row["status"]).strip().lower()
                row["severity"], row["status"] = sev, st
                if sev not in SEVERITIES or st not in STATUSES:
                    bad.append(lines[i].strip()[:160])
                rows.append(row)
                i += 1
            continue
        i += 1
    return {"tables": tables, "rows": rows, "bad_rows": bad}


def open_high_medium(rows: list[dict[str, str]]) -> list[str]:
    """IDs of findings that block a pass: High/Medium and Open, plus any row with an unknown severity/status
    (an unparseable row can't be proven closed)."""
    out = []
    for r in rows:
        unknown = r["severity"] not in SEVERITIES or r["status"] not in STATUSES
        if unknown or (r["severity"] in ("high", "medium") and r["status"] == "open"):
            out.append(r["id"] or "?")
    return out


def p95(values: Sequence[float]) -> float | None:
    """Nearest-rank 95th percentile."""
    if not values:
        return None
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


def _err(m: Measurement) -> str | None:
    if not isinstance(m, dict):
        return "no measurement"
    return m.get("error")


# ------------------------------------------------------------------------------------------------ judges (pure)


def judge_s1(m: Measurement) -> Verdict:
    """make check green and the pytest count >= the previous run's."""
    if e := _err(m):
        return False, f"not measured: {e}"
    passed, failed, errors = m.get("passed"), m.get("failed", 0), m.get("errors", 0)
    prev = m.get("prev_count") or S1_BASELINE_TESTS
    if not isinstance(passed, int):
        return False, f"no pytest summary (exit {m.get('returncode')})"
    ok = m.get("returncode") == 0 and m.get("lint_ok", False) and not failed and not errors and passed >= prev
    bits = [f"{passed} passed"]
    if failed:
        bits.append(f"{failed} failed")
    if errors:
        bits.append(f"{errors} errors")
    if not m.get("lint_ok", False):
        bits.append("lint/format FAILED")
    bits.append(f"prev {prev}")
    return ok, f"exit {m.get('returncode')}; " + ", ".join(bits)


def judge_s2(m: Measurement) -> Verdict:
    """Known-item match eval, HELD-OUT split: R@10 >= 0.90, MRR >= 0.70, 0 constraint violations."""
    if e := _err(m):
        return False, f"not measured: {e}"
    n = m.get("evaluated") or 0
    r10, mrr = m.get("recall@10"), m.get("mrr")
    viol, leaks = m.get("violations_top20"), m.get("hard_negative_leaks")
    if not n or r10 is None or mrr is None or viol is None or leaks is None:
        return False, f"incomplete eval output (evaluated={n})"
    ok = r10 >= 0.90 and mrr >= 0.70 and viol == 0 and leaks == 0
    return ok, (
        f"R@10 {r10:.4f}, MRR {mrr:.4f}, violations {viol}, neg leaks {leaks} (held n={n}, stale {m.get('stale', 0)})"
    )


def _frac(s: Any) -> tuple[int, int] | None:
    mm = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", str(s or ""))
    return (int(mm.group(1)), int(mm.group(2))) if mm else None


def judge_s3(m: Measurement) -> Verdict:
    """JD Fit eval --fresh: >= 9/10 band accuracy, 0 credit without evidence, 0 fallbacks."""
    if e := _err(m):
        return False, f"not measured: {e}"
    acc = _frac(m.get("band_accuracy"))
    cwe, fb = m.get("credit_without_evidence"), m.get("fallbacks")
    if acc is None or cwe is None or fb is None:
        return False, "incomplete eval output"
    good, total = acc
    ok = total >= 10 and good >= math.ceil(0.9 * total) and cwe == 0 and fb == 0
    return ok, f"band {good}/{total}, credit w/o evidence {cwe}, fallbacks {fb}"


def judge_s4(m: Measurement) -> Verdict:
    """Fresh 50-job production sample: <= 1 false merge in 50 (deterministic rule; >= 40 jobs judgeable)."""
    if e := _err(m):
        return False, f"not measured: {e}"
    sampled, judged = m.get("sampled", 0), m.get("judged", 0)
    fm = m.get("false_merges")
    if fm is None:
        return False, "no verdicts"
    n_fm = len(fm)
    if sampled < 50:
        return False, f"only {sampled} merged jobs sampled (need 50); {n_fm} false merges"
    if judged < 40:
        return False, f"{n_fm} false merges but only {judged}/{sampled} jobs had >= 2 badge snapshots"
    return n_fm <= 1, f"{n_fm} false merges in {sampled} ({judged} judged)"


def judge_s5(m: Measurement) -> Verdict:
    """Public URL: feed p95 < 1.0 s over >= 20 requests; first feed after upload < 10 s."""
    if e := _err(m):
        return False, f"not measured: {e}"
    times = [t for t in (m.get("feed_s") or []) if isinstance(t, int | float)]
    first = m.get("first_feed_s")
    if len(times) < 20 or first is None:
        return False, f"{len(times)} feed timings (need 20), first feed {first}"
    q = p95(times)
    assert q is not None
    ok = q < 1.0 and first < 10.0 and not m.get("feed_errors")
    extra = f", {len(m['feed_errors'])} non-200" if m.get("feed_errors") else ""
    return ok, f"p95 {q:.3f} s (n={len(times)}), first feed {first:.2f} s{extra}"


LH_TARGETS = {"performance": 90, "accessibility": 95, "best-practices": 95, "seo": 95}
LH_SHORT = {"performance": "P", "accessibility": "A11y", "best-practices": "BP", "seo": "SEO"}


# Owner decision U6 (2026-10-31, DECISIONS.md): private feeds send `x-robots-tag: none` on purpose. Their SEO
# score is waived only when `is-crawlable` is the sole failing SEO audit; feed SEO is judged on /jobs/sample.
NOINDEX_ONLY = ["is-crawlable"]


def judge_s6(m: Measurement) -> Verdict:
    """Lighthouse mobile: landing and public sample feed all four >= target; private feed Perf/A11y/BP >= target
    and SEO >= target unless its only SEO failure is the deliberate noindex (`is-crawlable`)."""
    if e := _err(m):
        return False, f"not measured: {e}"
    pages = m.get("pages") or {}
    ok = True
    parts = []
    feed = pages.get("feed")
    if isinstance(feed, dict) and not feed.get("error"):
        seo = feed.get("seo")
        # waive only the deliberate noindex: any other failing SEO audit still fails the row
        if (
            isinstance(seo, int | float)
            and seo < LH_TARGETS["seo"]
            and feed.get("failing_seo_audits") == NOINDEX_ONLY
        ):
            pages = {**pages, "feed": {**feed, "seo": LH_TARGETS["seo"], "_seo_waived": seo}}
    for page in ("landing", "sample_feed", "feed"):
        sc = pages.get(page)
        if not isinstance(sc, dict) or sc.get("error"):
            ok = False
            parts.append(f"{page}: {sc.get('error') if isinstance(sc, dict) else 'missing'}")
            continue
        bits = []
        for cat, tgt in LH_TARGETS.items():
            v = sc.get(cat)
            if not isinstance(v, int | float) or v < tgt:
                ok = False
                bits.append(f"{LH_SHORT[cat]} {v}!")
            else:
                bits.append(f"{LH_SHORT[cat]} {v}")
        if page == "feed" and sc.get("_seo_waived") is not None:
            bits[-1] = f"SEO {sc['_seo_waived']} (noindex by design, waived)"
        parts.append(f"{page}: " + " ".join(bits))
    return ok, "; ".join(parts)


def judge_s7(m: Measurement) -> Verdict:
    """CDP walkthrough desktop + mobile with 0 console errors; QA.md with 0 open High/Medium findings."""
    if e := _err(m):
        return False, f"not measured: {e}"
    ok = True
    parts = []
    for vp in ("desktop", "mobile"):
        w = m.get(vp)
        if not isinstance(w, dict):
            ok = False
            parts.append(f"{vp}: not run")
            continue
        errs = len(w.get("console_errors") or [])
        done = w.get("completed") is True and not w.get("error")
        ok = ok and done and errs == 0
        parts.append(
            f"{vp}: {'flow ok' if done else 'flow FAILED at ' + str(w.get('failed_step'))}, {errs} console errors"
        )
    qa = m.get("qa") or {}
    if not qa.get("exists"):
        ok = False
        parts.append("evals/QA.md missing")
    elif not qa.get("tables"):
        ok = False
        parts.append("QA.md has no findings table")
    else:
        n_open = len(qa.get("open_high_medium") or [])
        ok = ok and n_open == 0
        parts.append(f"QA.md {n_open} open high/medium of {qa.get('rows', 0)}")
    return ok, "; ".join(parts)


def judge_s8(m: Measurement) -> Verdict:
    """SECURITY.md exists with 0 open High/Medium; every bandit -ll issue and every pip-audit vuln with a fix is 0
    or listed by id in a Fixed/Accepted SECURITY.md row."""
    if e := _err(m):
        return False, f"not measured: {e}"
    sec = m.get("security_md") or {}
    pa = m.get("pip_audit") or {}
    bd = m.get("bandit") or {}
    parts = []
    ok = True
    if pa.get("error") or bd.get("error"):
        ok = False
        parts.append(f"tool error: {pa.get('error') or bd.get('error')}")
    vulns = pa.get("vulns") or []
    fixable = [v for v in vulns if v.get("fix_versions")]
    issues = bd.get("issues") or []
    if not sec.get("exists"):
        ok = False
        parts.append("evals/SECURITY.md missing")
        closed_text = ""
    elif not sec.get("tables"):
        ok = False
        parts.append("SECURITY.md has no findings table")
        closed_text = ""
    else:
        n_open = len(sec.get("open_high_medium") or [])
        ok = ok and n_open == 0
        parts.append(f"SECURITY.md {n_open} open high/medium of {sec.get('rows', 0)}")
        closed_text = sec.get("closed_text", "")
    ids = sorted({i["test_id"] for i in issues})
    unlisted = [t for t in ids if not re.search(rf"\b{re.escape(t)}\b", closed_text)]
    vuln_unlisted = [v["id"] for v in fixable if v["id"] not in closed_text]
    ok = ok and not unlisted and not vuln_unlisted
    parts.append(
        f"bandit -ll {len(issues)} issues ({', '.join(ids) or 'none'}; unlisted: {', '.join(unlisted) or 'none'})"
    )
    parts.append(
        f"pip-audit {len(vulns)} vulns, {len(fixable)} fixable (unlisted: {', '.join(vuln_unlisted) or 'none'})"
    )
    return ok, "; ".join(parts)


def judge_s9(m: Measurement) -> Verdict:
    """Trailing 24 h of public uptime checks >= 99.5% ok (missed 5-minute slots count as failures)."""
    if e := _err(m):
        return False, f"not measured: {e}"
    checks, ok_n, missed = m.get("checks", 0), m.get("ok", 0), m.get("missed_slots", 0)
    if not checks:
        return False, "no uptime checks in the window"
    denom = checks + missed
    pct = 100.0 * ok_n / denom
    stale = m.get("last_age_min") is not None and m["last_age_min"] > 30
    passed = pct >= 99.5 and not stale
    note = f" (log covers {m.get('covered_h', 0):.1f} h of 24)" if m.get("covered_h", 24) < 23.9 else ""
    stale_note = f"; last check {m['last_age_min']:.0f} min ago (stale)" if stale else ""
    return passed, f"{pct:.2f}% ({ok_n}/{checks} ok, {missed} missed slots){note}{stale_note}"


def judge_s10(m: Measurement) -> Verdict:
    """Every live scheduled source fetched in its group's last completed run (not stale); failed targets < 5%."""
    if e := _err(m):
        return False, f"not measured: {e}"
    groups = m.get("groups") or {}
    live = m.get("live_sources") or []
    if not live or not groups:
        return False, "no live scheduled sources / no group runs found"
    problems = []
    tot = err = 0
    for g, gr in sorted(groups.items()):
        if gr.get("error"):
            problems.append(f"{g}: {gr['error']}")
            continue
        if gr.get("stale"):
            problems.append(f"{g}: last run stale ({gr.get('start')})")
        if gr.get("result") not in ("success", None):
            problems.append(f"{g}: unit result {gr.get('result')}")
        sums = gr.get("summaries") or {}
        for sid in gr.get("live", []):
            s = sums.get(sid)
            if s is None:
                problems.append(f"{sid}: not in last {g} run")
                continue
            if s.get("error") or s.get("blocked") or not s.get("ok_targets"):
                problems.append(
                    f"{sid}: not fetched ({s.get('error') or ('blocked' if s.get('blocked') else '0 ok')})"
                )
            tot += int(s.get("targets") or 0)
            err += int(s.get("error_targets") or 0)
    covered = {sid for gr in groups.values() for sid in gr.get("live", [])}
    for sid in live:
        if sid not in covered:
            problems.append(f"{sid}: in no scheduled group")
    if not tot:
        return False, "; ".join(problems + ["0 targets in the last runs"])
    rate = 100.0 * err / tot
    if rate >= 5.0:
        problems.append(f"failed targets {rate:.2f}%")
    head = f"{len(live)} live sources, failed targets {err}/{tot} = {rate:.2f}%"
    return not problems, head + (f"; problems: {'; '.join(problems[:6])}" if problems else "")


def judge_s11(m: Measurement) -> Verdict:
    """New hand-labelled hold-outs (tests/fixtures/alerts/holdout_p9_*): >= 90% of fields correct."""
    if e := _err(m):
        return False, f"not measured: {e}"
    files, total, correct = m.get("files", 0), m.get("fields", 0), m.get("correct", 0)
    if not files:
        return False, "no new holdouts (tests/fixtures/alerts/holdout_p9_*.eml)"
    if not total:
        return False, f"{files} holdouts but 0 expected fields"
    pct = 100.0 * correct / total
    return pct >= 90.0, f"{pct:.1f}% fields ({correct}/{total}) over {files} holdouts"


S12_CHECKS = (
    "og_meta",
    "og_image_1200x630_png",
    "demo_link",
    "demo_feed",
    "privacy",
    "terms",
    "favicon",
    "not_found_page",
    "robots_sitemap_line",
    "sitemap_xml",
)


def judge_s12(m: Measurement) -> Verdict:
    """Every launch-readiness sub-check passes."""
    if e := _err(m):
        return False, f"not measured: {e}"
    checks = m.get("checks") or {}
    failing = [c for c in S12_CHECKS if not (checks.get(c) or {}).get("ok")]
    good = len(S12_CHECKS) - len(failing)
    return not failing, f"{good}/{len(S12_CHECKS)} ok" + (
        f"; failing: {', '.join(failing)}" if failing else ""
    )


def judge_s13(m: Measurement) -> Verdict:
    """Every enabled OAuth provider has >= 1 real identity in the live DB and its login handshake works."""
    if e := _err(m):
        return False, f"not measured: {e}"
    provs = m.get("providers") or []
    enabled = [p for p in provs if p.get("enabled")]
    if not enabled:
        return False, "no OAuth provider enabled"
    parts, ok = [], True
    for p in enabled:
        n = int(p.get("identities") or 0)
        hs = bool((p.get("handshake") or {}).get("ok"))
        ok = ok and n >= 1 and hs
        parts.append(f"{p['id']}: {n} identities, handshake {'ok' if hs else 'FAILED'}")
    disabled = [p["id"] for p in provs if not p.get("enabled")]
    if disabled:
        parts.append("disabled: " + ", ".join(disabled))
    return ok, "; ".join(parts)


# ------------------------------------------------------------------------------------------------ row registry


@dataclass(frozen=True)
class Row:
    id: str
    metric: str
    target: str
    command: str
    judge: Callable[[Measurement], Verdict]
    timeout: int


ROWS: dict[str, Row] = {
    r.id: r
    for r in (
        Row(
            "S1",
            "`make check`",
            "green; test count never below the previous run's",
            "make lint && make test (= make check)",
            judge_s1,
            900,
        ),
        Row(
            "S2",
            "Known-item match eval, HELD-OUT split",
            "R@10 >= 0.90, MRR >= 0.70, 0 constraint violations",
            ".venv/bin/python evals/match/eval.py --split held --no-readme --out .cache/scorecard/match_held.json",
            judge_s2,
            900,
        ),
        Row(
            "S3",
            "JD Fit eval (`--fresh`)",
            ">= 9/10 band accuracy, 0 credit without evidence, fallbacks 0",
            ".venv/bin/python -m evals.jdfit.eval --fresh",
            judge_s3,
            1200,
        ),
        Row(
            "S4",
            "Dedupe production spot-check (fresh 50-job sample)",
            "<= 1 false merge in 50",
            "scorecard_measure.measure_s4 (live DB read-only; deterministic false-merge rule)",
            judge_s4,
            300,
        ),
        Row(
            "S5",
            "Feed latency via the public URL",
            "p95 < 1.0 s; first feed after resume upload < 10 s",
            "POST {base}/start (fictional resume) -> poll GET /p/{id}/feed -> 20x GET /p/{id}/feed?offset=0..80 -> DELETE /api/me",
            judge_s5,
            420,
        ),
        Row(
            "S6",
            "Lighthouse on the public URL (mobile: landing, public sample feed, private feed)",
            "Perf >= 90, A11y >= 95, Best Practices >= 95, SEO >= 95 (private feed SEO: noindex-only waiver, DR-017)",
            "npx -y lighthouse {url} --form-factor=mobile (landing; /jobs/sample; feed with a fresh guest cookie)",
            judge_s6,
            600,
        ),
        Row(
            "S7",
            "Browser QA (desktop + mobile, guest flow upload/feed/detail/save/track)",
            "0 console errors, 0 open high/medium findings in `evals/QA.md`",
            "scripts/scorecard_cdp.py walkthrough (1440x900, 375x812) + parse evals/QA.md",
            judge_s7,
            600,
        ),
        Row(
            "S8",
            "Security review (`pip-audit`, `bandit -ll`, `evals/SECURITY.md`)",
            "0 open high/medium findings in `evals/SECURITY.md`",
            ".venv/bin/pip-audit -f json; .venv/bin/bandit -ll -r joblens -f json; parse evals/SECURITY.md",
            judge_s8,
            300,
        ),
        Row(
            "S9",
            "Uptime from `joblens-uptime` logs, trailing 24 h",
            ">= 99.5%",
            "parse logs/uptime.jsonl (public.ok, trailing 24 h)",
            judge_s9,
            60,
        ),
        Row(
            "S10",
            "Ingest health",
            "every live source fetched in its last scheduled run; failed targets < 5%",
            "joblens sources --json; journalctl -u joblens-ingest@{feeds,ats,workday} -o json",
            judge_s10,
            180,
        ),
        Row(
            "S11",
            "Alert-parser hold-out accuracy (new hand-labelled holdouts)",
            ">= 90% of fields",
            "parse_alert_email over tests/fixtures/alerts/holdout_p9_*.eml vs .json",
            judge_s11,
            120,
        ),
        Row(
            "S12",
            "Launch readiness",
            "OG/Twitter meta + 1200x630 image, demo with no upload, privacy, terms, favicon, 404, robots.txt, sitemap.xml",
            "HTTP checks against {base}",
            judge_s12,
            240,
        ),
        Row(
            "S13",
            "OAuth",
            "every provider whose keys exist completes a real sign-in end to end",
            "GET {base}/api/auth/providers; identities table (live DB, read-only); GET {base}/auth/login/{p}",
            judge_s13,
            120,
        ),
    )
}


def row_sort_key(rid: str) -> int:
    return int(rid[1:])


# ------------------------------------------------------------------------------------------------ orchestration


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_head() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10
        )
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True, timeout=30
        )
        return out.stdout.strip() + (" (+uncommitted changes)" if dirty.stdout.strip() else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def load_previous(path: Path | None = None) -> dict[str, dict[str, Any]]:
    path = path or JSON_OUT
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    rows = data.get("rows", data) if isinstance(data, dict) else data
    return {r["id"]: r for r in rows if isinstance(r, dict) and "id" in r}


def details_text(m: Measurement) -> str:
    if not isinstance(m, dict):
        return "no measurement"
    parts = []
    if m.get("error"):
        parts.append(f"ERROR: {m['error']}")
    if m.get("notes"):
        parts.append(str(m["notes"]))
    return " | ".join(parts)


def build_row(rid: str, m: Measurement, measured_at: str, base: str) -> dict[str, Any]:
    row = ROWS[rid]
    try:
        passed, value = row.judge(m)
    except Exception as exc:  # a judge crash is a failure, never a pass
        passed, value = False, f"judge error: {exc!r}"
    return {
        "id": rid,
        "metric": row.metric,
        "value": value,
        "target": row.target,
        "pass": bool(passed),
        "command": row.command.replace("{base}", base),
        "details": details_text(m),
        "measured_at": measured_at,
        "data": m,
    }


def measure_in_child(rid: str, base: str, log_dir: Path) -> Measurement:
    """Run `--_measure rid` in its own process group with the row's timeout; parse the marked JSON line."""
    row = ROWS[rid]
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{rid}.log"
    cmd = [sys.executable, str(Path(__file__).resolve()), "--_measure", rid, "--base-url", base]
    env = {k: v for k, v in os.environ.items() if k != "JOBLENS_DB_PATH"}
    env["PYTHONUNBUFFERED"] = "1"
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(
            cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=log, text=True, start_new_session=True
        )
        try:
            out, _ = proc.communicate(timeout=row.timeout)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            return {"error": f"timed out after {row.timeout} s (log {log_path.relative_to(ROOT)})"}
        log.write("\n--- stdout ---\n" + out)
    for line in reversed(out.splitlines()):
        if line.startswith(MARK):
            try:
                return json.loads(line[len(MARK) :])
            except ValueError as exc:
                return {"error": f"bad measurement JSON: {exc}"}
    return {
        "error": f"measurement exited {proc.returncode} without a result (log {log_path.relative_to(ROOT)})"
    }


def render_md(rows: list[dict[str, Any]], head: str, generated: str, base: str) -> str:
    n_pass = sum(1 for r in rows if r["pass"])
    lines = [
        "# JobLens scorecard (P9)",
        "",
        f"Generated {generated} by `scripts/scorecard.py` against {base}, git HEAD `{head}`.",
        f"**{n_pass}/{len(rows)} rows pass.** Targets are fixed by docs/PLAN.md P9; `evals/scorecard.json` has the"
        " raw measurements.",
        "",
        "| # | Metric | Target | Value | Pass | Measured at |",
        "|---|---|---|---|---|---|",
    ]

    def esc(s: str) -> str:
        return str(s).replace("|", "\\|").replace("\n", " ")

    for r in rows:
        lines.append(
            f"| {r['id']} | {esc(r['metric'])} | {esc(r['target'])} | {esc(r['value'])} | "
            f"{'PASS' if r['pass'] else '**FAIL**'} | {r['measured_at']} |"
        )
    lines += ["", "## Details and commands", ""]
    for r in rows:
        lines.append(
            f"- **{r['id']}** `{esc(r['command'])}`" + (f": {esc(r['details'])}" if r["details"] else "")
        )
    lines += [
        "",
        "## How rows are judged",
        "",
        "Each row is measured in a child process with a timeout; a timeout or error is a FAIL with the error in the"
        " details. Judges are pure functions (`judge_sN` in `scripts/scorecard.py`); `tests/test_scorecard.py` checks"
        " that each one fails on a known-bad input. Notes on definitions:",
        "",
        "- S1: `make check` exit 0, lint and format clean, 0 failed/errored tests, passed count >= the previous"
        f" scorecard's S1 count (baseline {S1_BASELINE_TESTS}).",
        "- S2: held-out half (odd pids) of evals/match; violations = hard-constraint violations in the top 20 plus"
        " hard-negative leaks. Stale pairs are excluded by the eval itself and reported.",
        "- S3: band accuracy accepts any label in a JD's band list (the eval's `band_ok`). The eval's own"
        " results.json/REPORT.md are restored afterwards; the fresh copy is kept in .cache/scorecard/.",
        "- S4: automated, deterministic rule (no human labels): a fresh, date-seeded sample of 25 cross-source + 25"
        " same-source merged public jobs (excluding the frozen evals/dedupe sample). A job is a false merge when two"
        " of its badges' stored snapshots differ in: requisition id (unless the same listing: same source, same"
        " text head and length), country (unless one side is remote and its location list names the other's"
        " country: labelling rule 3), region (same country), city (same country, neither remote), non-Latin"
        " title words, or seniority/level words in the title. Jobs with < 2 snapshots are not judgeable; >= 40 must be.",
        "- S5: wall-clock time of GET /p/{id}/feed (full HTML page) through the public URL; p95 is nearest-rank over"
        " 20 warm requests (offsets 0-80, as when scrolling); first feed = upload start until the feed page has a job card. The guest is deleted.",
        "- S7: console errors = console.error, uncaught exceptions and Log errors (incl. failed network loads).",
        "- S8: bandit -ll medium/high issues and pip-audit vulnerabilities with a fix version must each be 0 or named"
        " (test id / vuln id) in a Fixed or Accepted row of SECURITY.md.",
        "- S9: ok = `public.ok` of each joblens-uptime check; a gap > 15 min between checks (or since the last one)"
        " adds its missed 5-minute slots as failures. If the log covers < 24 h, the value says so.",
        "- S10: live sources = `joblens sources --json` live and in a scheduled ingest group (feeds/ats/workday);"
        " last run = the group unit's last completed invocation in the journal; fetched = its summary line has"
        " ok_targets > 0, not blocked, no error; stale = started more than 2 timer periods ago; failed targets ="
        " sum(error_targets)/sum(targets) over those runs.",
        "- S11: fields = per expected job: external_id, title, company, location, url, salary, posted_text,"
        " posted_at, plus the platform per email; jobs matched by external_id; missing and extra jobs count as wrong.",
        "- S13: an enabled provider passes with >= 1 row in `identities` (a real completed sign-in) and a working"
        " login redirect (302 to the provider, provider sign-in page 200). No provider enabled = fail.",
        "",
    ]
    return "\n".join(lines)


def run(rows: list[str], base: str) -> list[dict[str, Any]]:
    prev = load_previous()
    log_dir = WORK / "logs"
    results: dict[str, dict[str, Any]] = dict(prev)
    for rid in rows:
        t0 = time.time()
        print(
            f"[{now_iso()}] {rid} {ROWS[rid].metric}: measuring (timeout {ROWS[rid].timeout} s) ...",
            flush=True,
        )
        try:
            m = measure_in_child(rid, base, log_dir)
        except Exception as exc:
            m = {"error": f"orchestrator: {exc!r}"}
        row = build_row(rid, m, now_iso(), base)
        results[rid] = row
        print(
            f"[{now_iso()}] {rid} {'PASS' if row['pass'] else 'FAIL'} in {time.time() - t0:.0f} s: {row['value']}",
            flush=True,
        )
    ordered = [results[k] for k in sorted(results, key=row_sort_key) if k in ROWS]
    generated = now_iso()
    head = git_head()
    JSON_OUT.write_text(json.dumps(ordered, indent=1, default=str) + "\n", encoding="utf-8")
    MD_OUT.write_text(render_md(ordered, head, generated, base), encoding="utf-8")
    s1 = results.get("S1", {}).get("data", {}) or {}
    summary = {
        "ts": generated,
        "git": head,
        "base": base,
        "measured": rows,
        "pass": sum(1 for r in ordered if r["pass"]),
        "total": len(ordered),
        "rows": {r["id"]: {"pass": r["pass"], "value": r["value"]} for r in ordered},
        "s1_passed": s1.get("passed"),
    }
    with HISTORY.open("a", encoding="utf-8") as f:
        f.write(json.dumps(summary, default=str) + "\n")
    return ordered


def parse_rows(spec: str | None) -> list[str]:
    if not spec:
        return sorted(ROWS, key=row_sort_key)
    out = []
    for part in spec.split(","):
        rid = part.strip().upper()
        if not rid:
            continue
        if rid not in ROWS:
            raise SystemExit(f"unknown row {rid!r}; known: {', '.join(sorted(ROWS, key=row_sort_key))}")
        if rid not in out:
            out.append(rid)
    return sorted(out, key=row_sort_key)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rows", help="comma-separated row ids, e.g. S1,S12 (default: all)")
    ap.add_argument("--base-url", default=os.environ.get("SCORECARD_BASE_URL", DEFAULT_BASE))
    ap.add_argument("--_measure", dest="measure", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    base = args.base_url.rstrip("/")
    if args.measure:  # child mode: measure one row, print the marked JSON line
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import scorecard_measure  # noqa: PLC0415 - heavy imports only in the child

        prev = load_previous()
        try:
            m = scorecard_measure.MEASURES[args.measure](base=base, prev=prev)
        except Exception as exc:
            import traceback

            traceback.print_exc()
            m = {"error": f"{type(exc).__name__}: {exc}"[:500]}
        print(MARK + json.dumps(m, default=str), flush=True)
        return 0
    rows = parse_rows(args.rows)
    t0 = time.time()
    ordered = run(rows, base)
    n_pass = sum(1 for r in ordered if r["pass"])
    print(
        f"\n{n_pass}/{len(ordered)} rows pass ({time.time() - t0:.0f} s). Wrote {MD_OUT.relative_to(ROOT)}."
    )
    for r in ordered:
        print(f"  {r['id']:<4} {'PASS' if r['pass'] else 'FAIL'}  {r['value']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
