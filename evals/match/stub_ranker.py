"""A trivial BM25 ranker for smoke-testing the match eval harness (`eval.py --ranker stub`).

Same contract as joblens.match.feed.rank: rank(conn, profile, prefs, *, limit=50, user_id=None, now=None)
-> list[RankedJob]. Stage 1 only: an FTS5 OR-query of the profile's title words and skills over title and
description (bm25 weights title 10, description 1), the top CANDIDATES rows, then the eval's own hard-constraint
filter (constraints.check_job), in BM25 order. No embeddings, no scoring model: it is the lexical baseline.
"""

from __future__ import annotations

import re
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from constraints import JOB_COLUMNS, check_job  # noqa: E402

CANDIDATES = 1500
_STOP = {
    "and", "the", "of", "for", "to", "in", "a", "an", "with", "at", "on", "i", "ii", "iii", "sr", "jr",
    "senior", "junior", "lead", "staff", "principal", "head", "associate", "mid",
}  # fmt: skip


@dataclass
class RankedJob:
    job_id: int
    score: float
    components: dict[str, Any] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)
    title: str = ""
    company_name: str = ""
    location: str = ""
    posted_at: str | None = None
    url: str | None = None
    retrieval: dict[str, Any] = field(default_factory=dict)


def _quote(term: str) -> str | None:
    toks = re.findall(r"[a-z0-9]+", term.lower())
    toks = [t for t in toks if t not in _STOP]
    return f'"{" ".join(toks)}"' if toks else None


def build_query(profile: Any) -> str:
    terms: list[str] = []
    for t in (profile.titles or [])[:2]:
        terms += re.findall(r"[a-z0-9]+", t.lower())
    terms = [t for t in terms if t not in _STOP and len(t) > 1]
    parts = [f'"{t}"' for t in dict.fromkeys(terms)]
    for s in (profile.skills or [])[:15]:
        q = _quote(s)
        if q and q not in parts:
            parts.append(q)
    return "{title description_text} : (" + " OR ".join(parts) + ")" if parts else ""


def rank(
    conn: sqlite3.Connection,
    profile: Any,
    prefs: Any,
    *,
    limit: int = 50,
    user_id: int | None = None,
    now: datetime | None = None,
) -> list[RankedJob]:
    q = build_query(profile)
    if not q:
        return []
    now = now or datetime.now(UTC)
    cols = ", ".join(f"j.{c.strip()}" for c in JOB_COLUMNS.split(","))
    cur = conn.execute(
        f"""SELECT {cols}, bm25(jobs_fts, 10.0, 0.0, 0.0, 1.0) AS bm
        FROM jobs_fts JOIN jobs j ON j.id = jobs_fts.rowid
        WHERE jobs_fts MATCH ? ORDER BY bm LIMIT ?""",
        (q, CANDIDATES),
    )
    names = [d[0] for d in cur.description]
    out: list[RankedJob] = []
    best = None
    for row in cur:
        d = dict(zip(names, row, strict=True))
        hard, _ = check_job(d, prefs, now=now, user_id=user_id)
        if hard:
            continue
        best = best if best is not None else d["bm"]
        out.append(
            RankedJob(
                job_id=d["id"],
                score=round(100.0 * d["bm"] / best, 1) if best else 0.0,
                components={"bm25": -d["bm"]},
                title=d["title"],
                company_name=d["company_name"],
                location=d["location_raw"] or "",
                posted_at=d["posted_at"],
                url=d["canonical_url"],
                retrieval={"bm25": -d["bm"], "query": q[:200]},
            )
        )
        if len(out) >= limit:
            break
    return out
