"""Measure the alert parser on the P9 hold-out (or DEV) fixtures with the scorecard's S11 scoring.

    .venv/bin/python evals/alerts/holdout_report.py                 # hold-out (holdout_p9_*), summary
    .venv/bin/python evals/alerts/holdout_report.py --set dev       # DEV (dev_p9_*)
    .venv/bin/python evals/alerts/holdout_report.py --diff          # also print every wrong field
    .venv/bin/python evals/alerts/holdout_report.py --out FILE.json # save the per-file result

Scoring is `score_alert` from scripts/scorecard_measure.py (platform per email + 8 fields per expected job, matched
by external_id; missing and extra jobs count as wrong), so this prints the same number as `scorecard.py --rows S11`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from scorecard_measure import ALERT_KEYS, alert_job_dict, score_alert  # noqa: E402

from joblens.alerts.parse import parse_alert_email  # noqa: E402

FIX = ROOT / "tests" / "fixtures" / "alerts"


def measure(prefix: str) -> dict:
    files = sorted(FIX.glob(f"{prefix}*.eml"))
    out = {"set": prefix, "files": [], "correct": 0, "fields": 0}
    for f in files:
        exp = json.loads(f.with_suffix(".json").read_text(encoding="utf-8"))
        got = parse_alert_email(f.read_bytes())
        gj = [alert_job_dict(j) for j in got.jobs]
        c, t = score_alert(exp, got.platform, gj)
        wrong = []
        if got.platform != exp["platform"]:
            wrong.append({"field": "platform", "expected": exp["platform"], "got": got.platform})
        by_id = {j["external_id"]: j for j in gj}
        for ej in exp["jobs"]:
            g = by_id.get(ej["external_id"])
            for k in ALERT_KEYS:
                if g is None or g.get(k) != ej[k]:
                    wrong.append(
                        {
                            "job": ej["external_id"],
                            "field": k,
                            "expected": ej[k],
                            "got": None if g else "<missing>",
                        }
                        | ({"got": g.get(k)} if g else {})
                    )
        exp_ids = {ej["external_id"] for ej in exp["jobs"]}
        for g in gj:
            if g["external_id"] not in exp_ids:
                wrong.append({"job": g["external_id"], "field": "<extra job>", "got": g})
        out["files"].append({"file": f.name, "correct": c, "fields": t, "wrong": wrong})
        out["correct"] += c
        out["fields"] += t
    out["accuracy"] = round(out["correct"] / out["fields"], 4) if out["fields"] else None
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=("holdout", "dev"), default="holdout")
    ap.add_argument("--diff", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    res = measure("holdout_p9_" if a.set == "holdout" else "dev_p9_")
    for f in res["files"]:
        print(f"{f['file']:<48} {f['correct']:>3}/{f['fields']:<3}")
        if a.diff:
            for w in f["wrong"]:
                print("    ", json.dumps(w, ensure_ascii=False))
    print(f"TOTAL {res['correct']}/{res['fields']} = {res['accuracy']:.1%}")
    if a.out:
        Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
