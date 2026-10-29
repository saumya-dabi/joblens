"""Feed latency for P4 stages 1+2 on the LIVE index (read-only).

Runs feed.rank_all() for 10 fictional personas from different industries, 5 times each, against data/joblens.db
opened read-only and the vectors in data/vectors/, and writes p50/p95 to evals/match/LATENCY.md.

One warm-up call (a separate persona) loads the ONNX query model, the vector index and the job-metadata snapshot
first; that cold cost is reported separately. Each persona's first measured run includes embedding its query
texts (later runs hit the per-text vector cache, as repeated feed requests would).

    unset JOBLENS_DB_PATH; .venv/bin/python evals/match/latency.py [--runs 5] [--out evals/match/LATENCY.md]
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from joblens.match.embed import connect_ro  # noqa: E402
from joblens.match.feed import rank_all  # noqa: E402
from joblens.match.vectors import get_index  # noqa: E402
from joblens.profile.models import Preferences, Profile  # noqa: E402

# All personas are FICTIONAL.
PERSONAS: dict[str, tuple[Profile, Preferences]] = {
    "backend_engineer_us": (
        Profile(titles=["Senior Backend Engineer", "Software Engineer"], total_years=8, seniority="senior",
                skills=["Python", "Go", "PostgreSQL", "Kubernetes", "AWS", "Kafka", "Docker", "gRPC", "Redis"],
                locations=["Austin, TX, USA"], summary="Backend engineer building distributed payment services."),
        Preferences(target_titles=["Backend Engineer", "Software Engineer"], countries=["US"], remote_ok=True,
                    seniority=["senior"], salary_floor=140000, salary_currency="USD"),
    ),
    "registered_nurse_us": (
        Profile(titles=["Registered Nurse"], total_years=5, seniority="mid",
                skills=["Patient care", "ICU", "BLS", "ACLS", "Epic", "Medication administration", "Triage"],
                locations=["Phoenix, AZ, USA"], industries=["Healthcare"]),
        Preferences(target_titles=["Registered Nurse", "ICU Nurse"], countries=["US"], remote_ok=False,
                    job_types=["full_time", "part_time"]),
    ),
    "accountant_gb": (
        Profile(titles=["Senior Accountant"], total_years=7, seniority="senior",
                skills=["IFRS", "Month-end close", "Reconciliations", "Excel", "Xero", "VAT", "Management accounts"],
                locations=["London, UK"], industries=["Finance"]),
        Preferences(target_titles=["Senior Accountant", "Financial Accountant"], countries=["GB"], remote_ok=True),
    ),
    "ux_designer_de": (
        Profile(titles=["UX Designer", "Product Designer"], total_years=4, seniority="mid",
                skills=["Figma", "User research", "Prototyping", "Design systems", "Usability testing"],
                locations=["Berlin, Germany"]),
        Preferences(target_titles=["UX Designer", "Product Designer"], countries=["DE"], remote_ok=True),
    ),
    "sales_ae_remote": (
        Profile(titles=["Account Executive"], total_years=6, seniority="mid",
                skills=["Salesforce", "SaaS", "Pipeline management", "Negotiation", "Outbound prospecting"],
                locations=["Denver, CO, USA"], industries=["Software"]),
        Preferences(target_titles=["Account Executive", "Enterprise Account Executive"], countries=["US"],
                    remote_ok=True, dealbreakers=["commission only"]),
    ),
    "data_scientist_in": (
        Profile(titles=["Data Scientist"], total_years=3, seniority="mid",
                skills=["Python", "SQL", "Machine learning", "Pandas", "scikit-learn", "Statistics", "PyTorch"],
                locations=["Bengaluru, India"]),
        Preferences(target_titles=["Data Scientist", "Machine Learning Engineer"], countries=["IN"], remote_ok=True),
    ),
    "mechanical_engineer_ca": (
        Profile(titles=["Mechanical Engineer"], total_years=6, seniority="mid",
                skills=["SolidWorks", "GD&T", "FEA", "AutoCAD", "Product design", "DFM"],
                locations=["Toronto, ON, Canada"], industries=["Manufacturing"]),
        Preferences(target_titles=["Mechanical Engineer", "Design Engineer"], countries=["CA"], remote_ok=False),
    ),
    "teacher_au": (
        Profile(titles=["Secondary School Teacher"], total_years=9, seniority="senior",
                skills=["Curriculum design", "Classroom management", "Mathematics", "Student assessment"],
                locations=["Sydney, Australia"], industries=["Education"]),
        Preferences(target_titles=["Teacher", "Mathematics Teacher"], countries=["AU"], remote_ok=True),
    ),
    "marketing_manager_us": (
        Profile(titles=["Marketing Manager"], total_years=10, seniority="senior",
                skills=["Demand generation", "HubSpot", "SEO", "Content marketing", "Marketing automation"],
                locations=["Chicago, IL, USA"]),
        Preferences(target_titles=["Marketing Manager", "Demand Generation Manager"], countries=["US"],
                    remote_ok=True, seniority=["senior", "lead"], salary_floor=110000, salary_currency="USD"),
    ),
    "logistics_supervisor_us": (
        Profile(titles=["Warehouse Supervisor"], total_years=7, seniority="mid",
                skills=["Inventory management", "WMS", "Forklift", "OSHA", "Shipping and receiving", "Team leadership"],
                locations=["Columbus, OH, USA"], industries=["Logistics"]),
        Preferences(target_titles=["Warehouse Supervisor", "Operations Supervisor"], countries=["US"],
                    remote_ok=False),
    ),
}  # fmt: skip
WARMUP = (
    Profile(titles=["Paralegal"], skills=["Legal research", "Litigation"], locations=["Miami, FL, USA"]),
    Preferences(target_titles=["Paralegal"], countries=["US"]),
)  # fictional


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--db", default=str(ROOT / "data" / "joblens.db"))
    ap.add_argument("--out", default=str(ROOT / "evals" / "match" / "LATENCY.md"))
    ap.add_argument("--samples", default="backend_engineer_us,registered_nurse_us")
    args = ap.parse_args()

    conn = connect_ro(args.db)
    t = time.perf_counter()
    index = get_index()
    cold: dict = {}
    rank_all(conn, *WARMUP, timing=cold)
    cold_ms = round((time.perf_counter() - t) * 1000, 1)

    per: dict[str, list[float]] = {}
    stages: dict[str, list[float]] = {}
    samples: dict[str, list] = {}
    for name, (profile, prefs) in PERSONAS.items():
        for run in range(args.runs):
            timing: dict = {}
            t = time.perf_counter()
            out = rank_all(conn, profile, prefs, timing=timing)
            ms = (time.perf_counter() - t) * 1000
            per.setdefault(name, []).append(ms)
            for k, v in timing.items():
                if k.endswith("_ms"):
                    stages.setdefault(k, []).append(v)
            if run == 0:
                samples[name] = out[:10]
                per.setdefault(name + "#first", []).append(ms)
                print(json.dumps({"persona": name, "ms": round(ms, 1), **timing}), flush=True)
    all_ms = [x for k, v in per.items() if "#" not in k for x in v]
    first_ms = [v[0] for k, v in per.items() if k.endswith("#first")]
    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024

    lines = [
        "# Feed latency: P4 stages 1+2 on the live index",
        "",
        f"Generated {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')} by `evals/match/latency.py` "
        f"({len(PERSONAS)} fictional personas x {args.runs} runs, read-only live DB, {platform.machine()}, "
        f"{os.cpu_count()} cores shared with ingest timers and the body-embedding backfill).",
        "",
        f"Index: {index.n_jobs:,} jobs with a title vector ({sum(s.shape[0] for s in index.title_segs):,} unique "
        f"titles), {index.n_bodies:,} with a body vector; {cold.get('allowed', '?')} jobs allowed for the warm-up "
        "persona.",
        "",
        "| metric | ms |",
        "|---|---:|",
        f"| **p50, all {len(all_ms)} runs** | **{pct(all_ms, 0.5):.0f}** |",
        f"| **p95, all {len(all_ms)} runs** | **{pct(all_ms, 0.95):.0f}** |",
        f"| max | {max(all_ms):.0f} |",
        f"| p50 / p95, first run per persona (includes query embedding) | {pct(first_ms, 0.5):.0f} / "
        f"{pct(first_ms, 0.95):.0f} |",
        f"| cold first call in a fresh process (model + index + metadata snapshot load) | {cold_ms:.0f} |",
        "",
        f"Target: p95 < 2000 ms. **{'PASS' if pct(all_ms, 0.95) < 2000 else 'FAIL'}**. Peak RSS of the eval "
        f"process: {rss_mb:.0f} MB.",
        "",
        "Per stage (all runs): " + ", ".join(
            f"{k[:-3]} p50 {pct(v, 0.5):.0f} / p95 {pct(v, 0.95):.0f}" for k, v in stages.items()
        ) + " (ms).",
        "",
        "| persona | p50 ms | p95 ms | first run ms |",
        "|---|---:|---:|---:|",
    ]  # fmt: skip
    for name in PERSONAS:
        v = per[name]
        lines.append(f"| {name} | {pct(v, 0.5):.0f} | {pct(v, 0.95):.0f} | {v[0]:.0f} |")
    for name in [s for s in args.samples.split(",") if s in samples]:
        lines += ["", f"## Sample top 10: {name}", "", "| # | score | title @ company | location | components |",
                  "|---:|---:|---|---|---|"]  # fmt: skip
        for i, r in enumerate(samples[name], 1):
            comps = " ".join(f"{k[:4]} {v:.2f}" for k, v in r.components.items())
            lines.append(
                f"| {i} | {r.score:.1f} | {r.title} @ {r.company_name} | {r.location[:40]} | {comps} |"
            )
    Path(args.out).write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
