"""Interview prep rows and limits (DR-035, migrations 0023 and 0024).

A pack belongs to a signed-in user and one job. Limits: `user_packs` packs per user for life (queued, running and
done packs count; a fallback or failed pack does not, and opening an existing pack is free) and `monthly_packs` AI
packs site-wide per calendar month (UTC). A company brief is shared by every user and reused for
BRIEF_MAX_AGE_DAYS.

Progress (0024): the user's "practised" tick and note per question, keyed by qkey(question). Each save is one
atomic json_set on the row, so two saves from two tabs cannot overwrite each other's questions.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from joblens.ingest.normalize import norm_key

TS = "%Y-%m-%dT%H:%M:%SZ"
ACTIVE = ("queued", "running")
COUNTED = ("queued", "running", "done")
BRIEF_MAX_AGE_DAYS = 30
APPLYING = ("applied", "interview", "offer")  # tracker stages a pack is offered for
NOTE_MAX = 2000  # characters kept of one question's note
_QKEY = re.compile(r"[0-9a-f]{12}")


def now() -> str:
    return datetime.now(UTC).strftime(TS)


def _loads(raw: str | None, default: Any) -> Any:
    try:
        return json.loads(raw) if raw else default
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------------------------- packs


def get(conn: sqlite3.Connection, pid: str) -> dict[str, Any] | None:
    if not pid or len(pid) > 64:
        return None
    row = conn.execute("SELECT * FROM interview_preps WHERE id = ?", (pid,)).fetchone()
    if row is None:
        return None
    out = dict(row)
    out["result"] = _loads(out.get("result_json"), None)
    out["usage"] = _loads(out.get("usage_json"), {})
    out["progress"] = _progress(out.get("progress_json"))
    return out


def for_job(conn: sqlite3.Connection, user_id: int, job_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id FROM interview_preps WHERE user_id = ? AND job_id = ?", (user_id, job_id)
    ).fetchone()
    return get(conn, row[0]) if row else None


def ids_for_jobs(conn: sqlite3.Connection, user_id: int | None, job_ids: list[int]) -> dict[int, str]:
    """job id -> pack id for the user's packs among these jobs (the tracker's "Open your prep" links)."""
    if user_id is None or not job_ids:
        return {}
    marks = ",".join("?" * len(job_ids))
    rows = conn.execute(
        f"SELECT job_id, id FROM interview_preps WHERE user_id = ? AND job_id IN ({marks})",
        (user_id, *job_ids),
    )
    return {int(r[0]): str(r[1]) for r in rows}


def list_for_user(conn: sqlite3.Connection, user_id: int, limit: int = 50) -> list[dict[str, Any]]:
    """The user's packs, newest first, without their bodies (the /prep index): each carries `total` (questions)
    and `practised` (questions ticked)."""
    rows = conn.execute(
        "SELECT id, job_id, title, company, status, note, created_at, result_json, progress_json"
        " FROM interview_preps WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
        (user_id, int(limit)),
    )
    out = []
    for r in rows:
        d = dict(r)
        questions = (_loads(d.pop("result_json"), None) or {}).get("questions") or []
        marks = _progress(d.pop("progress_json"))
        keys = {qkey(q) for q in questions if isinstance(q, dict)}
        d["total"] = len(keys)
        d["practised"] = sum(1 for k in keys if marks.get(k, {}).get("done"))
        out.append(d)
    return out


def used(conn: sqlite3.Connection, user_id: int) -> int:
    marks = ",".join("?" * len(COUNTED))
    return int(
        conn.execute(
            f"SELECT COUNT(*) FROM interview_preps WHERE user_id = ? AND status IN ({marks})",
            (user_id, *COUNTED),
        ).fetchone()[0]
    )


def month_count(conn: sqlite3.Connection) -> int:
    """AI packs started site-wide this calendar month (UTC)."""
    start = datetime.now(UTC).strftime("%Y-%m-01T00:00:00Z")
    marks = ",".join("?" * len(COUNTED))
    return int(
        conn.execute(
            f"SELECT COUNT(*) FROM interview_preps WHERE created_at >= ? AND status IN ({marks})",
            (start, *COUNTED),
        ).fetchone()[0]
    )


def create(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    job_id: int,
    title: str,
    company: str | None,
    status: str = "queued",
    note: str | None = None,
    result: dict[str, Any] | None = None,
) -> str:
    """Insert the user's pack for the job, or restart it when the earlier one failed or was the rules pack."""
    pid = secrets.token_urlsafe(12)
    done = status not in ACTIVE
    conn.execute(
        "INSERT INTO interview_preps(id, user_id, job_id, status, note, title, company, result_json, created_at,"
        " finished_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(user_id, job_id) DO UPDATE SET status = excluded.status, note = excluded.note,"
        " title = excluded.title, company = excluded.company, result_json = excluded.result_json,"
        " usage_json = NULL, model = NULL, lease_until = NULL, attempts = 0, partial_json = NULL,"
        " progress_json = NULL,"
        " created_at = excluded.created_at, finished_at = excluded.finished_at",
        (
            pid,
            user_id,
            job_id,
            status,
            note,
            (title or "")[:300],
            (company or None) and company[:200],
            json.dumps(result) if result else None,
            now(),
            now() if done else None,
        ),
    )
    row = conn.execute(
        "SELECT id FROM interview_preps WHERE user_id = ? AND job_id = ?", (user_id, job_id)
    ).fetchone()
    return str(row[0])


def finish(
    conn: sqlite3.Connection,
    pid: str,
    status: str,
    note: str | None,
    result: dict[str, Any] | None,
    usage: dict[str, Any] | None = None,
    model: str | None = None,
) -> None:
    conn.execute(
        "UPDATE interview_preps SET status = ?, note = ?, result_json = ?, usage_json = ?, model = ?,"
        " finished_at = ?, partial_json = NULL, lease_until = NULL WHERE id = ?",
        (
            status,
            note,
            json.dumps(result) if result else None,
            json.dumps(usage) if usage else None,
            model,
            now(),
            pid,
        ),
    )


# ---------------------------------------------------------------------------------------------- progress


def qkey(q: dict[str, Any]) -> str:
    """The stable key of one question inside its pack (its group and its text): it does not change when the
    questions are re-ordered, and the same wording in two groups is two questions."""
    text = " ".join(str(q.get("question", "")).lower().split())
    return hashlib.sha256(f"{q.get('group', '')}\n{text}".encode()).hexdigest()[:12]


def _progress(raw: str | None) -> dict[str, dict[str, Any]]:
    data = _loads(raw, {})
    if not isinstance(data, dict):
        return {}
    return {
        k: {"done": bool(v.get("done")), "note": str(v.get("note") or "")[:NOTE_MAX]}
        for k, v in data.items()
        if isinstance(v, dict) and _QKEY.fullmatch(str(k))
    }


def set_progress(conn: sqlite3.Connection, pid: str, key: str, *, done: bool, note: str) -> dict[str, Any]:
    """Save one question's tick and note; an entry with neither is removed. Returns what was kept."""
    if not _QKEY.fullmatch(key):
        raise ValueError("not a question key")
    entry = {"done": bool(done), "note": note.replace("\r\n", "\n").strip()[:NOTE_MAX]}
    path = f'$."{key}"'
    if entry["done"] or entry["note"]:
        conn.execute(
            "UPDATE interview_preps SET progress_json = json_set(COALESCE(progress_json, '{}'), ?, json(?))"
            " WHERE id = ?",
            (path, json.dumps(entry), pid),
        )
    else:
        conn.execute(
            "UPDATE interview_preps SET progress_json = json_remove(progress_json, ?)"
            " WHERE id = ? AND progress_json IS NOT NULL",
            (path, pid),
        )
    return entry


# ---------------------------------------------------------------------------------------------- company briefs


def company_key(name: str | None) -> str:
    return norm_key(name or "")[:200]


def get_brief(
    conn: sqlite3.Connection, name: str | None, *, fresh_only: bool = True
) -> dict[str, Any] | None:
    key = company_key(name)
    if not key:
        return None
    row = conn.execute("SELECT * FROM company_profiles WHERE norm_key = ?", (key,)).fetchone()
    if row is None:
        return None
    if fresh_only:
        cutoff = (datetime.now(UTC) - timedelta(days=BRIEF_MAX_AGE_DAYS)).strftime(TS)
        if row["fetched_at"] < cutoff:
            return None
    return {
        "name": row["name"],
        "sections": _loads(row["brief_json"], []),
        "sources": _loads(row["sources_json"], []),
        "fetched_at": row["fetched_at"],
        "model": row["model"],
    }


def put_brief(
    conn: sqlite3.Connection,
    name: str,
    sections: list[dict[str, str]],
    sources: list[dict[str, str]],
    model: str | None,
) -> None:
    key = company_key(name)
    if not key:
        return
    conn.execute(
        "INSERT INTO company_profiles(norm_key, name, brief_json, sources_json, model, fetched_at)"
        " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(norm_key) DO UPDATE SET name = excluded.name,"
        " brief_json = excluded.brief_json, sources_json = excluded.sources_json, model = excluded.model,"
        " fetched_at = excluded.fetched_at",
        (key, name[:200], json.dumps(sections), json.dumps(sources), model, now()),
    )
