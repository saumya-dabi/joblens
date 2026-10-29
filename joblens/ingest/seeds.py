"""Company board seeds: data/seeds/<ats>.txt, one slug per line (from spike S1 Common Crawl + open lists)."""

from __future__ import annotations

from pathlib import Path

from joblens.config import PROJECT_ROOT

SEED_DIR = PROJECT_ROOT / "data" / "seeds"


def load_seeds(ats: str, seed_dir: Path | None = None) -> list[str]:
    path = (seed_dir or SEED_DIR) / f"{ats}.txt"
    if not path.exists():
        return []
    out, seen = [], set()
    for line in path.read_text(encoding="utf-8").splitlines():
        slug = line.split("#", 1)[0].strip()
        if slug and slug not in seen:
            seen.add(slug)
            out.append(slug)
    return out
