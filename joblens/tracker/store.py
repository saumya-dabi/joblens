"""Saved jobs and the application tracker (P5, flow F3). CONTRACT used by the web pages and the JSON routes:

    STATUSES = ('saved', 'applied', 'interview', 'offer', 'rejected')
    Owner(session_id, user_id)                          frozen dataclass: who owns the rows
    owner_from_request(request) -> Owner | None         from the jl_sid cookie (None: no live session)
    save_job(conn, owner, job_id, status='saved', note=None) -> dict      upsert (status is overwritten)
    update_saved(conn, owner, job_id, *, status=None, note=None, next_step_on=None, next_step=None) -> dict
                                                        None = leave as is; '' clears a note or next step
    unsave(conn, owner, job_id) -> bool
    list_saved(conn, owner, status=None) -> list[dict]  next-step date first (soonest), then newest updated
    saved_status_map(conn, owner, job_ids) -> dict[int, str]
    saved_counts(conn, owner) -> dict[str, int]                           every status, zeros included

Item dicts: job_id, status, note, updated_at, stage_since (when the stage last changed; DR-046), next_step_on
(YYYY-MM-DD or None), next_step, title, company_name, location_raw, country_code, workplace, posted_at, closed_at,
closed (bool), apply_url (apply_url, else the canonical URL).

Errors: ValueError for an unknown status or a note longer than NOTE_MAX; LookupError when the job doesn't exist (or
is someone else's private job) or, for update_saved, when the job isn't saved.

Ownership: a guest's rows are keyed by the session id (sha256 of the cookie token) and go with the 24 h purge and
delete-my-data (DR-008). A signed-in session's rows are keyed by the user id only (session_id NULL), so they
survive signing out and in again (P6).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date
from typing import Any

from starlette.requests import Request

from joblens.catalog.local import ensure_job
from joblens.db import transaction
from joblens.profile import store as profile_store
from joblens.profile.api import COOKIE

STATUSES: tuple[str, ...] = ("saved", "applied", "interview", "offer", "rejected")
NOTE_MAX = 2000
NEXT_STEP_MAX = 140  # DR-046: one short line, e.g. "Call the recruiter back"

_ITEM_SQL = (
    "SELECT s.job_id, s.status, s.note, s.updated_at, COALESCE(s.stage_changed_at, s.updated_at) AS stage_since,"
    " s.next_step_on, s.next_step, j.title, j.company_name, j.location_raw, j.country_code,"
    " j.workplace, j.posted_at, j.closed_at, COALESCE(j.apply_url, j.canonical_url) AS apply_url"
    " FROM saved_jobs s JOIN jobs j ON j.id = s.job_id"
)


@dataclass(frozen=True)
class Owner:
    session_id: str | None
    user_id: int | None

    def where(self, alias: str = "") -> tuple[str, tuple[Any, ...]]:
        """SQL predicate selecting this owner's saved_jobs rows."""
        p = f"{alias}." if alias else ""
        if self.user_id is not None:
            return f"{p}user_id = ?", (self.user_id,)
        if self.session_id:
            return f"{p}session_id = ? AND {p}user_id IS NULL", (self.session_id,)
        raise ValueError("owner has neither a session nor a user")

    def key(self) -> tuple[str | None, int | None]:
        """(session_id, user_id) to store on new rows."""
        if self.user_id is not None:
            return None, self.user_id
        return self.session_id, None


def owner_from_request(request: Request) -> Owner | None:
    """The live session behind the jl_sid cookie (profile.store.session_for_token: hashed, expiry-checked)."""
    conn: sqlite3.Connection = request.app.state.db
    sid = profile_store.session_for_token(conn, request.cookies.get(COOKIE))
    if sid is None:
        return None
    row = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (sid,)).fetchone()
    return Owner(session_id=sid, user_id=row[0] if row else None)


def _check_status(status: str) -> str:
    if status not in STATUSES:
        raise ValueError(f"unknown status {str(status)[:20]!r}; use one of {', '.join(STATUSES)}")
    return status


def _clean_note(note: str | None) -> str | None:
    if note is None:
        return None
    note = note.strip()
    if len(note) > NOTE_MAX:
        raise ValueError(f"note is longer than {NOTE_MAX} characters")
    return note or None


def _clean_next_step(text: str | None) -> str | None:
    if text is None:
        return None
    text = " ".join(text.split())
    if len(text) > NEXT_STEP_MAX:
        raise ValueError(f"next step is longer than {NEXT_STEP_MAX} characters")
    return text or None


def _clean_date(value: str | None) -> str | None:
    """A next-step date as YYYY-MM-DD (what <input type=date> sends), or None for an empty value."""
    if value is None or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip()[:10]).isoformat()
    except ValueError:
        raise ValueError("next-step date must be YYYY-MM-DD") from None


def _item(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["closed"] = d.get("closed_at") is not None
    return d


def _get(conn: sqlite3.Connection, owner: Owner, job_id: int) -> dict[str, Any] | None:
    pred, args = owner.where("s")
    row = conn.execute(f"{_ITEM_SQL} WHERE {pred} AND s.job_id = ?", (*args, job_id)).fetchone()
    return _item(row) if row else None


def _check_job(conn: sqlite3.Connection, owner: Owner, job_id: int) -> None:
    from joblens.userjobs.store import (
        can_view_job,
    )  # private jobs: guest (sentinel 0 + session) or user owner

    if not can_view_job(conn, job_id, owner.session_id, owner.user_id):
        raise LookupError(f"job {job_id} not found")


def save_job(
    conn: sqlite3.Connection, owner: Owner, job_id: int, status: str = "saved", note: str | None = None
) -> dict[str, Any]:
    """Save a job (or set the status of an already saved one). The note is only changed when given."""
    _check_status(status)
    note = _clean_note(note)
    pred, args = owner.where()
    ensure_job(conn, job_id)  # catalog mode: the saved row references a local copy (DR-033)
    with transaction(conn):
        _check_job(conn, owner, job_id)
        existing = conn.execute(
            f"SELECT id FROM saved_jobs WHERE {pred} AND job_id = ?", (*args, job_id)
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE saved_jobs SET stage_changed_at = CASE WHEN status != ?"
                " THEN strftime('%Y-%m-%dT%H:%M:%fZ','now') ELSE stage_changed_at END,"
                " status = ?, note = COALESCE(?, note),"
                " updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id = ?",
                (status, status, note, existing[0]),
            )
        else:
            sid, uid = owner.key()
            conn.execute(
                "INSERT INTO saved_jobs(session_id, user_id, job_id, status, note, updated_at, stage_changed_at)"
                " VALUES (?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ','now'), strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
                (sid, uid, job_id, status, note),
            )
        # read back inside the transaction: after it, an unsave from another request could delete the row first
        # (sweep 2026-11-05: `assert item is not None` -> 500 in 328 of 3,000 concurrent save/unsave pairs)
        item = _get(conn, owner, job_id)
    assert item is not None
    return item


def update_saved(
    conn: sqlite3.Connection,
    owner: Owner,
    job_id: int,
    *,
    status: str | None = None,
    note: str | None = None,
    next_step_on: str | None = None,
    next_step: str | None = None,
) -> dict[str, Any]:
    """Change the status, note or next step of a saved job (None leaves a field alone; '' clears it). A real stage
    change stamps stage_changed_at (DR-046)."""
    if status is not None:
        _check_status(status)
    clear_note = note is not None and not note.strip()
    note = _clean_note(note)
    pred, args = owner.where()
    sets: list[str] = []
    params: list[Any] = []
    if status is not None:
        sets.append(
            "stage_changed_at = CASE WHEN status != ? THEN strftime('%Y-%m-%dT%H:%M:%fZ','now')"
            " ELSE stage_changed_at END"
        )
        params.append(status)
        sets.append("status = ?")
        params.append(status)
    if note is not None or clear_note:
        sets.append("note = ?")
        params.append(note)
    if next_step_on is not None:
        sets.append("next_step_on = ?")
        params.append(_clean_date(next_step_on))
    if next_step is not None:
        sets.append("next_step = ?")
        params.append(_clean_next_step(next_step))
    with transaction(conn):
        row = conn.execute(
            f"SELECT id FROM saved_jobs WHERE {pred} AND job_id = ?", (*args, job_id)
        ).fetchone()
        if row is None:
            raise LookupError(f"job {job_id} is not saved")
        if sets:
            conn.execute(
                f"UPDATE saved_jobs SET {', '.join(sets)}, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')"
                " WHERE id = ?",
                (*params, row[0]),
            )
        item = _get(conn, owner, job_id)  # inside the transaction, as save_job
    if item is None:
        raise LookupError(f"job {job_id} is not saved")
    return item


def unsave(conn: sqlite3.Connection, owner: Owner, job_id: int) -> bool:
    pred, args = owner.where()
    cur = conn.execute(f"DELETE FROM saved_jobs WHERE {pred} AND job_id = ?", (*args, job_id))
    return cur.rowcount > 0


def list_saved(conn: sqlite3.Connection, owner: Owner, status: str | None = None) -> list[dict[str, Any]]:
    pred, args = owner.where("s")
    sql = f"{_ITEM_SQL} WHERE {pred}"
    if status is not None:
        _check_status(status)
        sql += " AND s.status = ?"
        args = (*args, status)
    # DR-046: rows with a next-step date come first, soonest first; then the most recently updated
    sql += " ORDER BY s.next_step_on IS NULL, s.next_step_on, s.updated_at DESC, s.id DESC"
    return [_item(r) for r in conn.execute(sql, args)]


def saved_status_map(conn: sqlite3.Connection, owner: Owner, job_ids: list[int]) -> dict[int, str]:
    """job id -> status for the given ids that this owner saved (feed cards, job detail)."""
    ids = [int(j) for j in job_ids]
    if not ids:
        return {}
    pred, args = owner.where()
    rows = conn.execute(
        f"SELECT job_id, status FROM saved_jobs WHERE {pred} AND job_id IN (SELECT value FROM json_each(?))",
        (*args, json.dumps(ids)),
    )
    return {int(r[0]): r[1] for r in rows}


def saved_counts(conn: sqlite3.Connection, owner: Owner) -> dict[str, int]:
    """Rows per status (tracker tabs); every status is present."""
    pred, args = owner.where()
    out = dict.fromkeys(STATUSES, 0)
    for st, n in conn.execute(f"SELECT status, COUNT(*) FROM saved_jobs WHERE {pred} GROUP BY status", args):
        if st in out:
            out[st] = int(n)
    return out
