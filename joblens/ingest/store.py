"""Upsert normalized jobs: dedupe across sources, keep every source badge, close jobs a source dropped."""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from joblens.db import transaction
from joblens.ingest.dedupe import is_duplicate, normalize_title
from joblens.ingest.models import Job
from joblens.ingest.normalize import fingerprint, norm_key

log = logging.getLogger("joblens.store")


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class UpsertStats:
    seen: int = 0
    new: int = 0
    merged: int = 0  # matched an existing job from another source
    updated: int = 0
    closed: int = 0


def ensure_source(
    conn: sqlite3.Connection, source_id: str, kind: str, rate_limit_per_min=None, daily_cap=None
):
    conn.execute(
        "INSERT INTO sources(id, kind, rate_limit_per_min, daily_cap) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(id) DO UPDATE SET kind = excluded.kind, rate_limit_per_min = excluded.rate_limit_per_min,"
        " daily_cap = excluded.daily_cap",
        (source_id, kind, rate_limit_per_min, daily_cap),
    )


def _company_id(conn: sqlite3.Connection, job: Job) -> int:
    key = norm_key(job.company_name) or job.company_name.lower()
    row = conn.execute("SELECT id, ats FROM companies WHERE normalized_name = ?", (key,)).fetchone()
    if row:
        if job.company_ats and not row["ats"]:
            conn.execute(
                "UPDATE companies SET ats = ?, ats_slug = ? WHERE id = ? AND NOT EXISTS"
                " (SELECT 1 FROM companies WHERE ats = ? AND ats_slug = ?)",
                (job.company_ats, job.company_ats_slug, row["id"], job.company_ats, job.company_ats_slug),
            )
        return row["id"]
    cur = conn.execute(
        "INSERT INTO companies(name, normalized_name, ats, ats_slug) VALUES (?, ?, ?, ?)"
        " ON CONFLICT DO NOTHING",
        (job.company_name, key, job.company_ats, job.company_ats_slug),
    )
    if cur.lastrowid and cur.rowcount:
        return cur.lastrowid
    return conn.execute("SELECT id FROM companies WHERE normalized_name = ?", (key,)).fetchone()["id"]


def _find_existing(conn: sqlite3.Connection, job: Job, company_id: int, title_key: str) -> sqlite3.Row | None:
    """Same source posting, then same canonical URL, then a same-company/same-title candidate confirmed by
    is_duplicate() (evals/dedupe: precision 1.00, recall 0.93 on 140 labelled pairs)."""
    row = conn.execute(
        "SELECT j.id, j.description_text, j.posted_at FROM job_sources js JOIN jobs j ON j.id = js.job_id"
        " WHERE js.source_id = ? AND js.external_id = ?",
        (job.source_id, job.external_id),
    ).fetchone()
    if row:
        return row
    if job.canonical_url:
        row = conn.execute(
            "SELECT id, description_text, posted_at FROM jobs WHERE canonical_url = ? AND owner_user_id IS NULL",
            (job.canonical_url,),
        ).fetchone()
        if row:
            return row
    candidates = conn.execute(
        "SELECT j.id, j.title, j.company_name, j.city, j.country_code, j.workplace, j.location_raw,"
        " j.canonical_url, j.description_text, j.posted_at,"
        " (SELECT source_id FROM job_sources WHERE job_id = j.id LIMIT 1) AS source_id,"
        " (SELECT external_id FROM job_sources WHERE job_id = j.id LIMIT 1) AS external_id"
        " FROM jobs j WHERE j.company_id = ? AND j.title_key = ? AND j.owner_user_id IS NULL"
        " ORDER BY j.closed_at IS NOT NULL, j.id LIMIT 25",
        (company_id, title_key),
    ).fetchall()
    new = {
        "source_id": job.source_id,
        "external_id": job.external_id,
        "title": job.title,
        "company_name": job.company_name,
        "city": job.city,
        "country_code": job.country_code,
        "workplace": job.workplace,
        "location_raw": job.location_raw,
        "canonical_url": job.canonical_url,
        "description_text": job.description_text,
    }
    for cand in candidates:
        dup, _reason = is_duplicate(new, dict(cand))
        if dup:
            return cand
    return None


def upsert_jobs(conn: sqlite3.Connection, jobs: list[Job], seen_at: str | None = None) -> UpsertStats:
    stats = UpsertStats()
    seen_at = seen_at or now_iso()
    with transaction(conn):
        for job in jobs:
            stats.seen += 1
            fp = fingerprint(job.company_name, job.title, job.city, job.country_code, job.workplace)
            cid = _company_id(conn, job)
            title_key = normalize_title(job.title)
            existing = _find_existing(conn, job, cid, title_key)
            if existing is None:
                if conn.execute("SELECT 1 FROM jobs WHERE fingerprint = ?", (fp,)).fetchone():
                    # Same coarse fingerprint but is_duplicate() said it's a different opening.
                    fp = f"{fp}:{job.source_id}:{job.external_id}"
                cur = conn.execute(
                    "INSERT INTO jobs(fingerprint, canonical_url, title, company_id, company_name, location_raw,"
                    " city, region, country_code, workplace, employment_type, seniority, salary_min, salary_max,"
                    " salary_currency, salary_period, description_text, apply_url, posted_at, first_seen_at,"
                    " last_seen_at, applicant_count, title_key)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        fp,
                        job.canonical_url,
                        job.title,
                        cid,
                        job.company_name,
                        job.location_raw,
                        job.city,
                        job.region,
                        job.country_code,
                        job.workplace,
                        job.employment_type,
                        job.seniority,
                        job.salary_min,
                        job.salary_max,
                        job.salary_currency,
                        job.salary_period,
                        job.description_text,
                        job.apply_url,
                        job.posted_at,
                        seen_at,
                        seen_at,
                        job.applicant_count,
                        title_key,
                    ),
                )
                job_id = cur.lastrowid
                stats.new += 1
            else:
                job_id = existing["id"]
                same_source = conn.execute(
                    "SELECT 1 FROM job_sources WHERE job_id = ? AND source_id = ?", (job_id, job.source_id)
                ).fetchone()
                if not same_source:
                    stats.merged += 1
                else:
                    stats.updated += 1
                # Keep the richest description and the earliest posting date; reopen if it was closed.
                longer = len(job.description_text or "") > len(existing["description_text"] or "")
                conn.execute(
                    "UPDATE jobs SET last_seen_at = ?, closed_at = NULL,"
                    " description_text = CASE WHEN ? THEN ? ELSE description_text END,"
                    " posted_at = CASE WHEN posted_at IS NULL OR (? IS NOT NULL AND ? < posted_at) THEN ?"
                    "   ELSE posted_at END,"
                    " salary_min = COALESCE(salary_min, ?), salary_max = COALESCE(salary_max, ?),"
                    " salary_currency = COALESCE(salary_currency, ?), salary_period = COALESCE(salary_period, ?),"
                    " applicant_count = COALESCE(?, applicant_count),"
                    " canonical_url = COALESCE(canonical_url, ?)"
                    " WHERE id = ?",
                    (
                        seen_at,
                        longer,
                        job.description_text,
                        job.posted_at,
                        job.posted_at,
                        job.posted_at,
                        job.salary_min,
                        job.salary_max,
                        job.salary_currency,
                        job.salary_period,
                        job.applicant_count,
                        job.canonical_url,
                        job_id,
                    ),
                )
            conn.execute(
                "INSERT INTO job_sources(job_id, source_id, external_id, source_url, first_seen_at, last_seen_at,"
                " raw_json) VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT(source_id, external_id) DO UPDATE SET job_id = excluded.job_id,"
                " last_seen_at = excluded.last_seen_at, gone_at = NULL, source_url = excluded.source_url",
                (
                    job_id,
                    job.source_id,
                    job.external_id,
                    job.source_url,
                    seen_at,
                    seen_at,
                    json.dumps(job.raw)[:20000] if job.raw else None,
                ),
            )
    return stats


def mark_gone(
    conn: sqlite3.Connection,
    source_id: str,
    seen_external_ids: set[str],
    scope_prefix: str | None,
    seen_at: str,
) -> int:
    """After a complete fetch of one target, mark that source's postings that weren't seen as gone, and close jobs
    with no live source left. `scope_prefix` limits this to one board (external ids are '<slug>:<id>')."""
    prefix = f"{scope_prefix}:" if scope_prefix else ""
    rows = conn.execute(
        "SELECT external_id, job_id FROM job_sources WHERE source_id = ? AND gone_at IS NULL"
        " AND substr(external_id, 1, ?) = ?",
        (source_id, len(prefix), prefix),
    ).fetchall()
    gone = [(r["external_id"], r["job_id"]) for r in rows if r["external_id"] not in seen_external_ids]
    closed = 0
    with transaction(conn):
        for ext, job_id in gone:
            conn.execute(
                "UPDATE job_sources SET gone_at = ? WHERE source_id = ? AND external_id = ?",
                (seen_at, source_id, ext),
            )
            live = conn.execute(
                "SELECT 1 FROM job_sources WHERE job_id = ? AND gone_at IS NULL", (job_id,)
            ).fetchone()
            if not live:
                closed += conn.execute(
                    "UPDATE jobs SET closed_at = ? WHERE id = ? AND closed_at IS NULL", (seen_at, job_id)
                ).rowcount
    return closed
