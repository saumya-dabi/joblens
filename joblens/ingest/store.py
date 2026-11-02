"""Upsert normalized jobs: dedupe across sources, keep every source badge, close jobs a source dropped."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from joblens.db import transaction
from joblens.ingest.dedupe import DESC_NEAR_DUP, description_similarity, is_duplicate, normalize_title
from joblens.ingest.models import Job
from joblens.ingest.normalize import fingerprint, norm_key

log = logging.getLogger("joblens.store")

# --- writer discipline -------------------------------------------------------------------------------------------
# SQLite allows one writer at a time. Inside a process, every ingest write goes through WRITE_LOCK (the group runner
# runs several sources on threads, each with its own connection), so those threads queue in Python instead of
# racing in SQLite's busy handler. Across processes (the ats, workday and feeds units, resplit, the API), each write
# transaction is short (WRITE_BATCH jobs) and waits up to BUSY_TIMEOUT_MS for the lock; `retry_locked` retries a
# whole idempotent unit a few more times before a target, never the source, is marked failed.
WRITE_LOCK = threading.RLock()
BUSY_TIMEOUT_MS = 120_000
WRITE_BATCH = 200
LOCK_RETRIES = 3
LOCK_BACKOFF_S = (5.0, 20.0, 60.0)


def configure_writer(conn: sqlite3.Connection) -> sqlite3.Connection:
    """Give a writer connection the ingest busy timeout (db.connect sets 30 s; ingest writers wait longer)."""
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    return conn


def is_locked_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return isinstance(exc, sqlite3.OperationalError) and ("locked" in msg or "busy" in msg)


def retry_locked(conn: sqlite3.Connection, fn, *args, sleep=time.sleep, retries: int = LOCK_RETRIES, **kw):
    """Run fn(*args, **kw) under WRITE_LOCK; on 'database is locked' (another process held the lock past the busy
    timeout) roll back anything left open on `conn`, wait and run it again. fn must be idempotent or roll back on
    failure (transaction() does)."""
    for attempt in range(retries + 1):
        try:
            with WRITE_LOCK:
                return fn(*args, **kw)
        except sqlite3.OperationalError as exc:
            if conn.in_transaction:  # e.g. a COMMIT that failed: never leave the connection mid-transaction
                conn.execute("ROLLBACK")
            if not is_locked_error(exc) or attempt >= retries:
                raise
            wait = LOCK_BACKOFF_S[min(attempt, len(LOCK_BACKOFF_S) - 1)]
            log.warning("database locked; retrying", extra={"attempt": attempt + 1, "wait_s": wait})
            sleep(wait)
    raise AssertionError("unreachable")


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


EARLIEST_POSTED = "2000-01-01T00:00:00Z"


def sane_posted_at(posted_at: str | None, seen_at: str) -> str | None:
    """A posting date in the future (clock skew, scheduled 'valid from' dates) becomes the time we first saw it;
    an implausible one (before 2000) is dropped, so freshness falls back to first_seen_at."""
    if not posted_at:
        return None
    if posted_at < EARLIEST_POSTED:
        return None
    return min(posted_at, seen_at)


def badge_json(job: Job) -> str:
    """job_sources.raw_json: the connector's extras plus `_badge`, this source's own view of the posting (the jobs
    row is the merged record), so merges can be audited offline (evals/dedupe/prod_check.py)."""
    badge = {
        "title": job.title,
        "company_name": job.company_name,
        "location_raw": job.location_raw,
        "city": job.city,
        "region": job.region,  # resplit re-derives it from location_raw for older snapshots, not always the same
        "country_code": job.country_code,
        "workplace": job.workplace,
        "posted_at": job.posted_at,
        "canonical_url": job.canonical_url,
        "desc_len": len(job.description_text or ""),
        "desc_head": (job.description_text or "")[:200],
    }
    extra = dict(job.raw or {})
    while True:
        out = json.dumps({**extra, "_badge": badge})
        if len(out) <= 20000 or not extra:
            return out
        extra.popitem()  # oversized connector extras: drop keys rather than cut the JSON mid-way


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
    if job.company_ats and job.company_ats_slug:
        # The board already has a company under another name. If that name was only the slug (e.g. 'Aavelabs'
        # before company_names.tsv had 'Aave Labs'), rename it: no company holds the new name yet.
        row = conn.execute(
            "SELECT id, name FROM companies WHERE ats = ? AND ats_slug = ?",
            (job.company_ats, job.company_ats_slug),
        ).fetchone()
        if row:
            if norm_key(row["name"]).replace(" ", "") == re.sub(
                r"[^a-z0-9]", "", job.company_ats_slug.lower()
            ):
                conn.execute(
                    "UPDATE companies SET name = ?, normalized_name = ? WHERE id = ?",
                    (job.company_name, key, row["id"]),
                )
            return row["id"]
    cur = conn.execute(
        "INSERT INTO companies(name, normalized_name, ats, ats_slug) VALUES (?, ?, ?, ?)"
        " ON CONFLICT DO NOTHING",
        (job.company_name, key, job.company_ats, job.company_ats_slug),
    )
    if cur.lastrowid and cur.rowcount:
        return cur.lastrowid
    row = conn.execute("SELECT id FROM companies WHERE normalized_name = ?", (key,)).fetchone()
    if row is None:  # lost a race on the (ats, ats_slug) index
        row = conn.execute(
            "SELECT id FROM companies WHERE ats = ? AND ats_slug = ?", (job.company_ats, job.company_ats_slug)
        ).fetchone()
    return row["id"]


# Strong identity signals from is_duplicate; the store's extra vetoes below only apply to fuzzy matches.
_STRONG = ("same source id", "same canonical url", "same ATS job id on two boards")
REQ_KEYS = ("ref_number", "req_id", "requisition_id")  # connector extras that identify a requisition
_NON_LATIN = re.compile(r"[^\W\d_a-zA-Z\u00C0-\u024F]+")


def _non_latin_tokens(title: str | None) -> frozenset[str]:
    """Words outside the Latin script ('梅田', 'Москва'), which normalize_title's ASCII folding drops."""
    return frozenset(_NON_LATIN.findall(unicodedata.normalize("NFKC", title or "")))


def _req_id(raw: dict | None) -> str | None:
    raw = raw or {}
    return next((str(raw[k]).strip().lower() for k in REQ_KEYS if raw.get(k)), None)


def _badge_req_id(conn: sqlite3.Connection, job_id: int, source_id: str) -> tuple[bool, str | None]:
    """(candidate has a badge from this source, that badge's requisition id)."""
    row = conn.execute(
        "SELECT raw_json FROM job_sources WHERE job_id = ? AND source_id = ? ORDER BY first_seen_at LIMIT 1",
        (job_id, source_id),
    ).fetchone()
    if not row:
        return False, None
    try:
        return True, _req_id(json.loads(row["raw_json"])) if row["raw_json"] else None
    except ValueError:
        return True, None


def merge_veto(conn: sqlite3.Connection, job: Job, cand: sqlite3.Row | dict) -> str | None:
    """Production guards on top of is_duplicate (evals/dedupe/PROD_CHECK.md found these false merges):
    - same country but a different region ('Norfolk, MA' vs 'Norfolk, VA');
    - titles that differ only in non-Latin words (store names such as '梅田|...' vs '心斎橋|...');
    - two postings on one board: a shared company boilerplate inflates text similarity, so they merge only as
      identical listings (text Jaccard >= DESC_NEAR_DUP) or with the same requisition id; without text, postings
      with different requisition ids stay apart;
    - different requisition ids on any of the candidate's badges (any source): a hard blocker, even with
      near-identical text (scorecard S4 found same-board copies of one template, for another place or with their
      own reqs, folded together). Only the identical listing on one board (labelling rule 5) still merges."""
    same_board, cand_req = _badge_req_id(conn, cand["id"], job.source_id)
    return veto_reason(job, cand, same_board, cand_req, _job_req_ids(conn, cand["id"]))


def _job_req_ids(conn: sqlite3.Connection, job_id: int) -> set[str]:
    """Requisition ids of every badge of a job."""
    out = set()
    for row in conn.execute("SELECT raw_json FROM job_sources WHERE job_id = ?", (job_id,)):
        try:
            req = _req_id(json.loads(row["raw_json"])) if row["raw_json"] else None
        except (ValueError, AttributeError):
            req = None
        if req:
            out.add(req)
    return out


def _ws(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip().casefold()


def _field(r, key: str):
    if isinstance(r, dict | sqlite3.Row):
        names = r.keys()  # sqlite3.Row: `in` tests values, not column names
        return r[key] if key in names else None
    return getattr(r, key, None)


def identical_listing(a, b) -> bool:
    """Same title, location string and full text (whitespace/case aside): labelling rule 5's identical posting,
    which stays one job even when each copy carries its own requisition id (headcount, not openings)."""
    ta, tb = _field(a, "description_text"), _field(b, "description_text")
    return (
        bool(ta and tb)
        and _ws(ta) == _ws(tb)
        and _ws(_field(a, "title")) == _ws(_field(b, "title"))
        and _ws(_field(a, "location_raw")) == _ws(_field(b, "location_raw"))
    )


def req_conflict(req: str | None, others: Iterable[str | None]) -> bool:
    """True when `req` and the other side's requisition ids are both known and `req` is not among them."""
    known = {r for r in others if r}
    return bool(req and known and req not in known)


def veto_reason(
    job, cand, same_board: bool, cand_req: str | None, cand_reqs: Iterable[str] = ()
) -> str | None:
    """Pure part of merge_veto (also used by evals/dedupe/prod_check.py). `job` is a Job (or has its fields),
    `cand` a mapping with title, region, country_code and description_text; `cand_req` is the requisition id of the
    candidate's badge from job's source, `cand_reqs` those of all its badges."""
    req = _req_id(getattr(job, "raw", None))
    if req_conflict(req, (cand_req, *cand_reqs)) and not (same_board and identical_listing(job, cand)):
        return "different requisition id"
    cc, rg = cand["country_code"], cand["region"]
    if job.country_code and job.country_code == cc and job.region and rg and job.region.lower() != rg.lower():
        return "different region"
    ta, tb = _non_latin_tokens(job.title), _non_latin_tokens(cand["title"])
    if (ta or tb) and ta != tb:
        return "different non-Latin title words"
    if same_board:
        if req and req == cand_req:
            return None
        sim = description_similarity(job, dict(cand))
        if sim is not None:
            return f"same board, text not identical (J={sim[0]:.2f})" if sim[0] < DESC_NEAR_DUP else None
    return None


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
        "SELECT j.id, j.title, j.company_name, j.city, j.region, j.country_code, j.workplace, j.location_raw,"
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
        dup, reason = is_duplicate(new, dict(cand))
        if not dup:
            continue
        if reason in _STRONG or (merge_veto(conn, job, cand) is None and _joins_badges(conn, job, cand)):
            return cand
    return None


def _joins_badges(conn: sqlite3.Connection, job: Job, cand: sqlite3.Row) -> bool:
    """resplit's rule at ingest time: the merged row keeps the place its first posting had when it was created, so
    a posting can match the row yet differ from the badges it would join (their place changed since, or the row was
    a vaguer copy). Judge it against every badge's own view, as `joblens resplit` does, so ingest never makes a merge
    resplit would undo (scorecard S4)."""
    # Imported here: resplit imports this module.
    from joblens.ingest.resplit import ingest_view, job_badge_views, joins_group

    members = job_badge_views(conn, cand)
    if not members:
        return True
    view = ingest_view(job)
    view["company_name"] = cand["company_name"]  # one company per merged row, as in resplit's views
    ok, why = joins_group(view, members)
    if not ok:
        log.debug("merge refused by badge views", extra={"job_id": cand["id"], "why": why})
    return ok


def upsert_jobs(conn: sqlite3.Connection, jobs: list[Job], seen_at: str | None = None) -> UpsertStats:
    stats = UpsertStats()
    seen_at = seen_at or now_iso()
    with transaction(conn):
        for job in jobs:
            stats.seen += 1
            job.posted_at = sane_posted_at(job.posted_at, seen_at)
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
                    # A job only this source knows follows the source's (possibly corrected) company name.
                    only_this = not conn.execute(
                        "SELECT 1 FROM job_sources WHERE job_id = ? AND source_id != ?",
                        (job_id, job.source_id),
                    ).fetchone()
                    if only_this:
                        conn.execute(
                            "UPDATE jobs SET company_name = ?, company_id = ? WHERE id = ? AND company_name != ?",
                            (job.company_name, cid, job_id, job.company_name),
                        )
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
                " last_seen_at = excluded.last_seen_at, gone_at = NULL, source_url = excluded.source_url,"
                " raw_json = excluded.raw_json",
                (job_id, job.source_id, job.external_id, job.source_url, seen_at, seen_at, badge_json(job)),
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
