"""Company board seeds: data/seeds/<ats>.txt, one slug per line (from spike S1 Common Crawl + open lists), and the
company display names for boards whose API carries none: data/seeds/company_names.tsv (ats<TAB>slug<TAB>name, built
by scripts/build_company_names.py from the boards' own hosted pages)."""

from __future__ import annotations

import re
import threading
from pathlib import Path

from joblens.config import PROJECT_ROOT

SEED_DIR = PROJECT_ROOT / "data" / "seeds"
NAMES_FILE = "company_names.tsv"
DEAD_DIR = "dead"  # data/seeds/dead/<ats>.tsv: slug<TAB>marked_at<TAB>reason, written by the ingest runner


def load_seeds(ats: str, seed_dir: Path | None = None, include_dead: bool = False) -> list[str]:
    """Board slugs for an ATS, without the ones on its dead list (boards that answered 404/410 on two consecutive
    runs; see run.prune_dead_targets) unless include_dead."""
    path = (seed_dir or SEED_DIR) / f"{ats}.txt"
    if not path.exists():
        return []
    dead = set() if include_dead else load_dead(ats, seed_dir)
    out, seen = [], set()
    for line in path.read_text(encoding="utf-8").splitlines():
        slug = line.split("#", 1)[0].strip()
        if slug and slug not in seen and slug not in dead:
            seen.add(slug)
            out.append(slug)
    return out


# --- dead boards ---------------------------------------------------------------------------------------------

_dead_lock = threading.Lock()


def dead_path(ats: str, seed_dir: Path | None = None) -> Path:
    return (seed_dir or SEED_DIR) / DEAD_DIR / f"{ats}.tsv"


def load_dead(ats: str, seed_dir: Path | None = None) -> set[str]:
    path = dead_path(ats, seed_dir)
    if not path.exists():
        return set()
    out = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        slug = line.split("\t", 1)[0].strip()
        if slug and not slug.startswith("#"):
            out.add(slug)
    return out


def mark_dead(ats: str, entries: dict[str, str], marked_at: str, seed_dir: Path | None = None) -> int:
    """Append {slug: reason} to the ATS's dead list (only for ATSs with a seed file). Returns how many were new."""
    if not entries or not ((seed_dir or SEED_DIR) / f"{ats}.txt").exists():
        return 0
    path = dead_path(ats, seed_dir)
    with _dead_lock:
        known = load_dead(ats, seed_dir)
        new = {s: r for s, r in entries.items() if s not in known}
        if not new:
            return 0
        path.parent.mkdir(parents=True, exist_ok=True)
        header = "" if path.exists() else "# slug\tmarked_at\treason (404/410 on two consecutive runs)\n"
        with path.open("a", encoding="utf-8") as f:
            f.write(header + "".join(f"{s}\t{marked_at}\t{r}\n" for s, r in sorted(new.items())))
        return len(new)


# --- company names -------------------------------------------------------------------------------------------

# Words kept upper-case when a slug is prettified ('acme-ai' -> 'Acme AI').
ACRONYMS = {
    "ai", "ml", "io", "hq", "api", "aws", "b2b", "b2c", "bi", "cx", "crm", "erp", "hr", "it", "iot", "llc", "nyc",
    "sf", "uk", "us", "usa", "eu", "vr", "ar", "xr", "3d", "qa", "ux", "ui", "gpu", "saas", "dao", "nft", "abc",
    "ibm", "sap", "gm", "bp", "ey", "kpmg", "pwc", "nasa", "idt", "xm", "seb", "dx", "tv", "fm", "rx", "md",
}  # fmt: skip
_SPLIT = re.compile(r"[-_.\s]+")
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
_TLD = re.compile(r"\.(ai|io|co|com|app|dev|xyz|tech|so|net|org)$", re.I)

_lock = threading.Lock()
_names: dict[Path, dict[tuple[str, str], str]] = {}


def prettify_slug(slug: str) -> str:
    """Best-effort display name from a board slug: split kebab/snake/dot/camel case, title-case lower-case words,
    keep known acronyms upper-case and mixed-case words as given. A trailing TLD ('backflip.ai') becomes a word."""
    s = (slug or "").strip()
    if not s:
        return slug
    tld = None
    if m := _TLD.search(s):
        tld, s = m.group(1), s[: m.start()]
    words = [w for part in _SPLIT.split(s) for w in _CAMEL.split(part) if w]
    if tld:
        words.append(tld)
    out = []
    for w in words:
        if w.lower() in ACRONYMS:
            out.append(w.upper())
        elif w.islower() or w.isdigit():
            out.append(w[:1].upper() + w[1:])
        else:
            out.append(w)
    return " ".join(out) or slug


def load_company_names(seed_dir: Path | None = None) -> dict[tuple[str, str], str]:
    """{(ats, lower(slug)): name}; cached per directory."""
    path = (seed_dir or SEED_DIR) / NAMES_FILE
    with _lock:
        if path in _names:
            return _names[path]
        out: dict[tuple[str, str], str] = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip() or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 3 and parts[2].strip():
                    out[(parts[0].strip().lower(), parts[1].strip().lower())] = parts[2].strip()
        _names[path] = out
        return out


def clear_company_names_cache() -> None:
    with _lock:
        _names.clear()


def company_name(ats: str, slug: str, default: str | None = None, seed_dir: Path | None = None) -> str:
    """The company's display name for an ATS board: the curated TSV, else `default`, else the prettified slug."""
    name = load_company_names(seed_dir).get((ats.lower(), (slug or "").lower()))
    return name or default or prettify_slug(slug)
