"""Hard-constraint checks for ranked feed results (P4 acceptance: zero violations in the top 20).

A result violates a persona's preferences when any of these holds (codes in brackets):

- [not_visible] the job is closed, private to another user, or older than 45 days (the visible_jobs rule:
  COALESCE(posted_at, first_seen_at) within VISIBLE_DAYS), or it no longer exists.
- [country] the persona lists countries and the job is onsite/hybrid in a country outside
  countries + work_authorization; or the job is remote, remote_ok is false and its country is outside the list.
  Onsite jobs with no known country pass (warning `country_unknown`). Remote jobs pass when remote_ok is true;
  a remote job pinned to another country is the soft warning `remote_other_country` (reported, not counted).
- [job_type] the job's employment_type is known and not in prefs.job_types.
- [seniority] the job's seniority is known and more than one level away from every preferred level
  (intern < junior < mid < senior < lead < executive), or it is an internship-level job for a persona who
  wants neither the intern level nor internships.
- [dealbreaker] a dealbreaker keyword appears (case-insensitive, whole word) in the title, company name or
  description.
- [salary] the persona set a salary floor, the job states a maximum in the same currency, and the annualised
  maximum is below the floor.

Pure functions over plain dicts so the harness, the build script and the tests share one definition.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

SENIORITY_ORDER = ("intern", "junior", "mid", "senior", "lead", "executive")
VISIBLE_DAYS = 45
HARD_CODES = ("not_visible", "country", "job_type", "seniority", "dealbreaker", "salary")
SOFT_CODES = ("remote_other_country", "country_unknown")
PERIOD_FACTOR = {"year": 1.0, "month": 12.0, "week": 52.0, "day": 260.0, "hour": 2080.0}

JOB_COLUMNS = (
    "id, fingerprint, canonical_url, title, company_name, location_raw, country_code, workplace, "
    "employment_type, seniority, salary_min, salary_max, salary_currency, salary_period, description_text, "
    "posted_at, first_seen_at, closed_at, owner_user_id"
)


def _prefs_dict(prefs: Any) -> dict[str, Any]:
    if hasattr(prefs, "model_dump"):
        return prefs.model_dump()
    return dict(prefs)


def _parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _level(s: str | None) -> int | None:
    return SENIORITY_ORDER.index(s) if s in SENIORITY_ORDER else None


def dealbreaker_hits(job: Mapping[str, Any], dealbreakers: Iterable[str]) -> list[str]:
    text = " ".join(str(job.get(k) or "") for k in ("title", "company_name", "description_text"))
    hits = []
    for kw in dealbreakers:
        kw = kw.strip()
        if kw and re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", text, re.IGNORECASE):
            hits.append(kw)
    return hits


def check_job(
    job: Mapping[str, Any] | None,
    prefs: Any,
    *,
    now: datetime | None = None,
    user_id: int | None = None,
) -> tuple[list[str], list[str]]:
    """Return (hard violation codes, soft warning codes) for one job row against one Preferences."""
    p = _prefs_dict(prefs)
    if job is None:
        return ["not_visible"], []
    now = now or datetime.now(UTC)
    hard: list[str] = []
    soft: list[str] = []

    fresh = _parse_ts(job.get("posted_at")) or _parse_ts(job.get("first_seen_at"))
    owner = job.get("owner_user_id")
    if (
        job.get("closed_at")
        or (owner is not None and owner != user_id)
        or fresh is None
        or fresh < now - timedelta(days=VISIBLE_DAYS)
    ):
        hard.append("not_visible")

    countries = set(p.get("countries") or [])
    allowed = countries | set(p.get("work_authorization") or [])
    cc = job.get("country_code")
    wp = job.get("workplace") or "unknown"
    if countries:
        if wp == "remote":
            if cc and cc not in allowed:
                if p.get("remote_ok", True):
                    soft.append("remote_other_country")
                else:
                    hard.append("country")
        elif cc is None:
            soft.append("country_unknown")
        elif cc not in allowed:
            hard.append("country")

    et = job.get("employment_type")
    job_types = p.get("job_types") or []
    if et and et != "unknown" and job_types and et not in job_types:
        hard.append("job_type")

    lvl = _level(job.get("seniority"))
    wanted = [x for x in (_level(s) for s in p.get("seniority") or []) if x is not None]
    if lvl is not None and wanted:
        too_far = min(abs(lvl - w) for w in wanted) > 1
        unwanted_intern = lvl == 0 and 0 not in wanted and "internship" not in job_types
        if too_far or unwanted_intern:
            hard.append("seniority")

    if dealbreaker_hits(job, p.get("dealbreakers") or []):
        hard.append("dealbreaker")

    floor = p.get("salary_floor")
    smax = job.get("salary_max") or job.get("salary_min")
    if floor and smax and job.get("salary_currency") == p.get("salary_currency"):
        factor = PERIOD_FACTOR.get(job.get("salary_period") or "year")
        if factor and smax * factor < floor:
            hard.append("salary")
    return hard, soft


def load_jobs(conn: sqlite3.Connection, ids: Iterable[int]) -> dict[int, dict[str, Any]]:
    """Fetch job rows (from jobs, not the view, so hidden jobs are seen and flagged) as dicts."""
    ids = [int(i) for i in ids]
    out: dict[int, dict[str, Any]] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        q = f"SELECT {JOB_COLUMNS} FROM jobs WHERE id IN ({','.join('?' * len(chunk))})"
        cur = conn.execute(q, chunk)
        cols = [d[0] for d in cur.description]
        for row in cur.fetchall():
            d = dict(zip(cols, row, strict=True))
            out[d["id"]] = d
    return out


def check_results(
    conn: sqlite3.Connection,
    job_ids: list[int],
    prefs: Any,
    *,
    now: datetime | None = None,
    user_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check each job id; returns [{job_id, rank, hard: [...], soft: [...]}] for every id (rank is 1-based)."""
    rows = load_jobs(conn, job_ids)
    out = []
    for rank, jid in enumerate(job_ids, 1):
        hard, soft = check_job(rows.get(int(jid)), prefs, now=now, user_id=user_id)
        out.append({"job_id": int(jid), "rank": rank, "hard": hard, "soft": soft})
    return out
