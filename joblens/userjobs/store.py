"""Per-user jobs (P6): jobs a user brings in through Gmail job alerts, the browser extension or a pasted link.

Every P6 channel funnels through `add_user_job`:
  1. normalize the RawJob with the ingest normalizer;
  2. if an open public job has the same canonical URL, link the user to that public row (no copy);
  3. else reuse this owner's own private row with the same canonical URL or fingerprint;
  4. else insert a private row (owner columns set, see migration 0008) with a `user_<via>` source badge;
  5. record the link in `user_jobs` (idempotent).

Ownership: signed-in owners own private rows through `owner_user_id`; guests through `owner_session_id` with
`owner_user_id = 0` (a sentinel user), so every public filter (`owner_user_id IS NULL`) keeps excluding them and the
guest purge cascades to them.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from typing import Any

from joblens.catalog.local import next_private_id, public_id_for_url
from joblens.db import transaction
from joblens.ingest.dedupe import normalize_title
from joblens.ingest.models import RawJob
from joblens.ingest.normalize import fingerprint, normalize
from joblens.ingest.store import _company_id, ensure_source, now_iso, sane_posted_at

GUEST_OWNER_USER_ID = 0
VIA = ("gmail", "extension", "paste", "email")  # 0021 added email (alerts inbox)


@dataclass(frozen=True)
class Owner:
    """Who brought a job in. Exactly one of the two is the effective owner: user_id wins when set."""

    session_id: str | None = None
    user_id: int | None = None

    def __post_init__(self) -> None:
        if self.session_id is None and self.user_id is None:
            raise ValueError("owner needs a session or a user")

    @property
    def key(self) -> str:
        return f"u{self.user_id}" if self.user_id is not None else f"s{self.session_id}"

    def job_owner_columns(self) -> tuple[int, str | None]:
        """(owner_user_id, owner_session_id) for a private jobs row."""
        if self.user_id is not None:
            return self.user_id, None
        return GUEST_OWNER_USER_ID, self.session_id

    def link_columns(self) -> tuple[str | None, int | None]:
        """(session_id, user_id) for user_jobs / sync_runs rows."""
        if self.user_id is not None:
            return None, self.user_id
        return self.session_id, None


@dataclass
class AddResult:
    job_id: int
    created: bool  # a new private row was inserted
    public: bool  # linked to an existing public job
    new_link: bool  # the user_jobs link is new for this owner


def _owner_where(owner: Owner, alias: str = "j") -> tuple[str, tuple[Any, ...]]:
    if owner.user_id is not None:
        return f"{alias}.owner_user_id = ?", (owner.user_id,)
    return f"({alias}.owner_user_id = 0 AND {alias}.owner_session_id = ?)", (owner.session_id,)


def _ext_id(owner: Owner, raw: RawJob) -> str:
    base = raw.external_id or raw.apply_url or raw.source_url or f"{raw.company_name}|{raw.title}"
    return f"{owner.key}:" + hashlib.sha256(base.encode("utf-8")).hexdigest()[:24]


def add_user_job(
    conn: sqlite3.Connection,
    owner: Owner,
    raw: RawJob,
    via: str,
    platform: str | None = None,
    external_ref: str | None = None,
) -> AddResult:
    """Add one job for an owner. `raw.source_id` is ignored and replaced by `user_<via>`. Idempotent."""
    prepared = _prepare(owner, raw, via)
    with transaction(conn):
        return _link(conn, owner, prepared, via, platform, external_ref)


def add_user_job_in_tx(
    conn: sqlite3.Connection,
    owner: Owner,
    raw: RawJob,
    via: str,
    platform: str | None = None,
    external_ref: str | None = None,
) -> AddResult:
    """`add_user_job` for a caller that already holds `transaction(conn)` (the alerts inbox writes a whole message's
    jobs, its sync_runs row and its counters in one transaction). Same rules, same result."""
    return _link(conn, owner, _prepare(owner, raw, via), via, platform, external_ref)


def _prepare(owner: Owner, raw: RawJob, via: str) -> tuple[Any, str, str]:
    if via not in VIA:
        raise ValueError(f"via must be one of {VIA}")
    if not (raw.title or "").strip() or not (raw.company_name or "").strip():
        raise ValueError("a job needs a title and a company")
    source_id = f"user_{via}"
    raw.source_id = source_id
    raw.external_id = _ext_id(owner, raw)
    job = normalize(raw)
    seen_at = now_iso()
    job.posted_at = sane_posted_at(job.posted_at, seen_at)
    return job, source_id, seen_at


def _link(
    conn: sqlite3.Connection,
    owner: Owner,
    prepared: tuple[Any, str, str],
    via: str,
    platform: str | None,
    external_ref: str | None,
) -> AddResult:
    job, source_id, seen_at = prepared
    sess, uid = owner.link_columns()
    # the caller holds transaction(conn)
    ensure_source(conn, source_id, "user")
    created = public = False
    row = None
    if job.canonical_url:
        row = conn.execute(
            "SELECT id FROM jobs WHERE canonical_url = ? AND owner_user_id IS NULL AND closed_at IS NULL"
            " ORDER BY id LIMIT 1",
            (job.canonical_url,),
        ).fetchone()
        if row is None and (pid := public_id_for_url(conn, job.canonical_url)) is not None:
            row = (pid,)  # catalog mode: the public twin, copied in (DR-033)
        public = row is not None
    fp = fingerprint(job.company_name, job.title, job.city, job.country_code, job.workplace)
    priv_fp = f"{fp}:{owner.key}"
    if row is None:
        where, args = _owner_where(owner)
        row = conn.execute(
            f"SELECT j.id FROM jobs j WHERE {where} AND (j.fingerprint = ?"
            + (" OR j.canonical_url = ?" if job.canonical_url else "")
            + ") LIMIT 1",
            (*args, priv_fp, *((job.canonical_url,) if job.canonical_url else ())),
        ).fetchone()
    if row is None:
        owner_uid, owner_sid = owner.job_owner_columns()
        cid = _company_id(conn, job)
        cur = conn.execute(
            "INSERT INTO jobs(id, fingerprint, canonical_url, title, company_id, company_name, location_raw,"
            " city, region, country_code, workplace, employment_type, seniority, salary_min, salary_max,"
            " salary_currency, salary_period, description_text, apply_url, posted_at, first_seen_at,"
            " last_seen_at, applicant_count, title_key, owner_user_id, owner_session_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                next_private_id(conn),  # NULL: SQLite assigns it; catalog mode: the private range (DR-033)
                priv_fp,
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
                normalize_title(job.title),
                owner_uid,
                owner_sid,
            ),
        )
        job_id = int(cur.lastrowid)
        created = True
        conn.execute(
            "INSERT INTO job_sources(job_id, source_id, external_id, source_url, first_seen_at, last_seen_at)"
            " VALUES (?,?,?,?,?,?) ON CONFLICT(source_id, external_id) DO UPDATE SET job_id = excluded.job_id,"
            " last_seen_at = excluded.last_seen_at",
            (job_id, source_id, job.external_id, job.source_url or job.apply_url, seen_at, seen_at),
        )
    else:
        job_id = int(row[0])
        if not public:
            # A richer description from a later sync wins; the job is seen again.
            conn.execute(
                "UPDATE jobs SET last_seen_at = ?, description_text = CASE WHEN length(COALESCE(?, '')) >"
                " length(COALESCE(description_text, '')) THEN ? ELSE description_text END WHERE id = ?",
                (seen_at, job.description_text, job.description_text, job_id),
            )
    cur = conn.execute(
        "INSERT OR IGNORE INTO user_jobs(session_id, user_id, job_id, via, platform, external_ref, added_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (sess, uid, job_id, via, platform, external_ref, seen_at),
    )
    new_link = cur.rowcount > 0
    return AddResult(job_id=job_id, created=created, public=public, new_link=new_link)


def list_user_jobs(conn: sqlite3.Connection, owner: Owner, limit: int = 500) -> list[dict[str, Any]]:
    """The owner's brought-in jobs, newest first: [{job_id, via, platform, external_ref, added_at}]."""
    sess, uid = owner.link_columns()
    if uid is not None:
        where, args = "uj.user_id = ?", (uid,)
    else:
        where, args = "uj.session_id = ? AND uj.user_id IS NULL", (sess,)
    rows = conn.execute(
        "SELECT uj.job_id, uj.via, uj.platform, uj.external_ref, uj.added_at FROM user_jobs uj"
        f" WHERE {where} ORDER BY uj.added_at DESC, uj.id DESC LIMIT ?",
        (*args, limit),
    ).fetchall()
    return [dict(job_id=r[0], via=r[1], platform=r[2], external_ref=r[3], added_at=r[4]) for r in rows]


def can_view_job(conn: sqlite3.Connection, job_id: int, session_id: str | None, user_id: int | None) -> bool:
    """Public jobs are visible to everyone; private jobs only to their owner."""
    row = conn.execute("SELECT owner_user_id, owner_session_id FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        return False
    owner_uid, owner_sid = row[0], row[1]
    if owner_uid is None:
        return True
    if owner_uid == GUEST_OWNER_USER_ID:
        return session_id is not None and owner_sid == session_id
    return user_id is not None and owner_uid == user_id


def start_sync_run(conn: sqlite3.Connection, owner: Owner, via: str, platform: str | None = None) -> int:
    sess, uid = owner.link_columns()
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO sync_runs(session_id, user_id, via, platform) VALUES (?,?,?,?)",
            (sess, uid, via, platform),
        )
    return int(cur.lastrowid)


def finish_sync_run(
    conn: sqlite3.Connection, run_id: int, seen: int, new: int, error: str | None = None
) -> None:
    with transaction(conn):
        conn.execute(
            "UPDATE sync_runs SET finished_at = ?, status = ?, items_seen = ?, items_new = ?, error = ? WHERE id = ?",
            (now_iso(), "error" if error else "ok", seen, new, (error or None) and error[:500], run_id),
        )


def record_sync_run_in_tx(
    conn: sqlite3.Connection, owner: Owner, via: str, platform: str | None, seen: int, new: int
) -> int:
    """A finished ('ok') sync_runs row in one statement, for a caller that already holds `transaction(conn)` (the
    alerts inbox records each message with its jobs, so a rollback takes both)."""
    sess, uid = owner.link_columns()
    cur = conn.execute(
        "INSERT INTO sync_runs(session_id, user_id, via, platform, finished_at, status, items_seen, items_new)"
        " VALUES (?,?,?,?,?,'ok',?,?)",
        (sess, uid, via, platform, now_iso(), int(seen), int(new)),
    )
    return int(cur.lastrowid)


def owner_from_request(request) -> Owner | None:
    """The P6 owner behind the jl_sid cookie (signed-in user wins over the guest session), or None."""
    from joblens.tracker.store import owner_from_request as _tracker_owner

    t = _tracker_owner(request)
    if t is None:
        return None
    return Owner(session_id=t.session_id, user_id=t.user_id)
