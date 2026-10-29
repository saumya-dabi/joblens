"""Merge the free open job-board directory into data/seeds/<ats>.txt.

Source: https://kalebconfer-sys.github.io/job-board-directory/ (CSV: job-board-directory.csv; repo
kalebconfer-sys/job-board-directory). The site publishes the dataset under CC0 1.0 (public domain dedication,
declared in the page's schema.org Dataset "license" field); the repo itself has no LICENSE file.

Usage: .venv/bin/python scripts/seed_merge.py [--include-empty] [--dry-run]

Existing seeds are always kept. Slugs are deduplicated case-insensitively (exactly for Workday, whose site path is
case-sensitive), written sorted, under a one-line provenance header (lines starting with # are ignored by
load_seeds). Boards the directory observed with zero open roles are skipped unless --include-empty.
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path

CSV_URL = "https://kalebconfer-sys.github.io/job-board-directory/job-board-directory.csv"
SEED_DIR = Path(__file__).resolve().parent.parent / "data" / "seeds"
UA = "JobLensBot/0.1 (+https://getjoblens.vercel.app)"
HEADER = (
    "# Seeds: spike S1 (Common Crawl + open lists) merged with the open job board directory "
    "https://kalebconfer-sys.github.io/job-board-directory/ (CC0 1.0 per its dataset metadata) "
    "by scripts/seed_merge.py"
)
PLATFORMS = ("greenhouse", "ashby", "workable", "workday", "recruitee", "personio", "rippling", "lever")
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
WORKDAY_RE = re.compile(r"^(wd\d+)/([A-Za-z0-9_-]+)/([A-Za-z0-9_.-]+)$")


def to_seed(platform: str, token: str) -> str | None:
    token = token.strip()
    if platform == "workday":
        # Directory token 'wd1/3m/Search' -> our format '3m.wd1/Search' (tenant.wdN/site).
        m = WORKDAY_RE.match(token)
        return f"{m.group(2).lower()}.{m.group(1)}/{m.group(3)}" if m else None
    return token if SLUG_RE.match(token) else None


def key(platform: str, seed: str) -> str:
    return seed if platform == "workday" else seed.lower()


def read_seed_file(path: Path) -> list[str]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.split("#", 1)[0].strip()
        if s:
            out.append(s)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--include-empty", action="store_true", help="also add boards observed with 0 open roles")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    req = urllib.request.Request(CSV_URL, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        text = resp.read().decode("utf-8")
    rows = list(csv.DictReader(io.StringIO(text)))
    print(f"directory rows: {len(rows)}")

    incoming: dict[str, list[str]] = {p: [] for p in PLATFORMS}
    skipped = Counter()
    for r in rows:
        platform = (r.get("platform") or "").strip().lower()
        if platform not in incoming:
            skipped["unknown platform"] += 1
            continue
        if not args.include_empty and (r.get("open_roles") or "").strip() == "0":
            skipped["zero open roles"] += 1
            continue
        seed = to_seed(platform, r.get("token") or "")
        if not seed:
            skipped["bad token"] += 1
            continue
        incoming[platform].append(seed)
    if skipped:
        print("skipped:", dict(skipped))

    print(f"{'ats':<12}{'before':>8}{'directory':>11}{'added':>8}{'after':>8}")
    for platform in PLATFORMS:
        path = SEED_DIR / f"{platform}.txt"
        existing = read_seed_file(path)
        merged: dict[str, str] = {}
        for s in existing:  # existing spellings win
            merged.setdefault(key(platform, s), s)
        before = len(merged)
        for s in incoming[platform]:
            merged.setdefault(key(platform, s), s)
        after = sorted(merged.values(), key=lambda s: (s.lower(), s))
        print(
            f"{platform:<12}{before:>8}{len(incoming[platform]):>11}{len(after) - before:>8}{len(after):>8}"
        )
        if not args.dry_run:
            path.write_text(HEADER + "\n" + "\n".join(after) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
