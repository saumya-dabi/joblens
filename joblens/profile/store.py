"""Guest sessions and profile rows (DR-008).

Sessions: the cookie `jl_sid` carries a random 256-bit token; the sessions table stores only sha256(token) as its
id, so a database leak doesn't hand out live sessions. Guest sessions expire 24 h after creation (no sliding
renewal), and the retention purge deletes them with their profiles and saved jobs.

Profiles: one per guest session (a new upload replaces the previous one). Rows hold the file's sha256, the parsed
profile JSON and (DR-013) the extracted resume text for the Stage 3 rerank, never the file. The text is not kept when
the user opted out of the LLM. Deleting a profile (re-upload, delete-my-data, the 24 h purge) also deletes its rerank
status, its match_cache rerank rows (unless another live profile has the same text) and the llm_cache 'profile' rows
its parse and reranks wrote.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from joblens.db import transaction
from joblens.match.jdfit.lines import resume_sha256 as text_sha256
from joblens.match.jdfit.rerank import purge_rerank_cache
from joblens.profile.models import SENIORITIES, Preferences, Profile

GUEST_TTL = timedelta(hours=24)
TS = "%Y-%m-%dT%H:%M:%SZ"


def now_utc() -> datetime:
    return datetime.now(UTC)


def ts(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime(TS)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_guest_session(conn: sqlite3.Connection, now: datetime | None = None) -> tuple[str, str]:
    """Create a guest session. Returns (token for the cookie, session id = sha256(token))."""
    now = now or now_utc()
    token = secrets.token_urlsafe(32)
    sid = token_hash(token)
    conn.execute(
        "INSERT INTO sessions(id, user_id, created_at, expires_at) VALUES (?, NULL, ?, ?)",
        (sid, ts(now), ts(now + GUEST_TTL)),
    )
    return token, sid


def session_for_token(conn: sqlite3.Connection, token: str | None, now: datetime | None = None) -> str | None:
    """The live session id for a cookie token, or None (missing, unknown or expired)."""
    if not token or len(token) > 200:
        return None
    sid = token_hash(token)
    row = conn.execute(
        "SELECT id FROM sessions WHERE id = ? AND expires_at > ?", (sid, ts(now or now_utc()))
    ).fetchone()
    return row[0] if row else None


def insert_profile(
    conn: sqlite3.Connection,
    session_id: str,
    resume_sha256: str,
    profile: Profile,
    preferences: Preferences,
    llm_status: str,
    resume_text: str | None = None,
    use_llm: bool = True,
) -> int:
    """Store a new profile for the session, replacing (and purging) its previous one. `resume_text` is kept only
    when the user allows the LLM (DR-013); without it the rerank serves Stage 2 fallbacks."""
    text = resume_text if (use_llm and resume_text and resume_text.strip()) else None
    tsha = text_sha256(text) if text else None
    with transaction(conn):
        old = [r[0] for r in conn.execute("SELECT id FROM profiles WHERE session_id = ?", (session_id,))]
        _drop_profile_cache(conn, old, keep_shas={tsha} if tsha else set())
        conn.execute("DELETE FROM profiles WHERE session_id = ?", (session_id,))
        # user_id: a signed-in session's profile belongs to the user (P6), so the guest purge leaves it alone.
        cur = conn.execute(
            "INSERT INTO profiles(session_id, user_id, resume_sha256, profile_json, preferences_json, parser,"
            " llm_status, resume_text, resume_text_sha256, use_llm)"
            " VALUES (?, (SELECT user_id FROM sessions WHERE id = ?), ?, ?, ?, 'rules', ?, ?, ?, ?)",
            (
                session_id,
                session_id,
                resume_sha256,
                profile.model_dump_json(),
                preferences.model_dump_json(),
                llm_status,
                text,
                tsha,
                1 if use_llm else 0,
            ),
        )
        return int(cur.lastrowid)


def get_rerank_inputs(conn: sqlite3.Connection, profile_id: int) -> sqlite3.Row | None:
    """The fields the background rerank needs (resume text included). No session check: callers check first."""
    return conn.execute(
        "SELECT id, session_id, user_id, profile_json, preferences_json, resume_text, resume_text_sha256, use_llm,"
        " updated_at FROM profiles WHERE id = ?",
        (profile_id,),
    ).fetchone()


def get_profile_row(conn: sqlite3.Connection, profile_id: int, session_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, profile_json, preferences_json, parser, llm_status, preferences_user_set, created_at,"
        " updated_at FROM profiles WHERE id = ? AND session_id = ?",
        (profile_id, session_id),
    ).fetchone()


def row_payload(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "profile_id": row["id"],
        "profile": json.loads(row["profile_json"]),
        "preferences": json.loads(row["preferences_json"]),
        "status": row["parser"],
        "llm": row["llm_status"],
        "updated_at": row["updated_at"],
    }


def update_preferences(
    conn: sqlite3.Connection, profile_id: int, session_id: str, prefs: Preferences
) -> bool:
    cur = conn.execute(
        "UPDATE profiles SET preferences_json = ?, preferences_user_set = 1,"
        " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id = ? AND session_id = ?",
        (prefs.model_dump_json(), profile_id, session_id),
    )
    return cur.rowcount > 0


PROFILE_EDIT_FIELDS = ("titles", "total_years", "seniority", "skills")
MAX_EDIT_TITLES = 20
MAX_EDIT_SKILLS = 80
_UNSET: Any = object()


class ProfileEditError(ValueError):
    """Invalid profile edit; `errors` maps a field name to a message for the user."""

    def __init__(self, errors: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in errors.items()))
        self.errors = errors


class ProfileBusy(RuntimeError):
    """The background LLM merge is still writing this profile (llm_status = 'pending')."""


def _edit_list(value: Any, field: str, limit: int, errors: dict[str, str]) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list | tuple) or not all(isinstance(v, str) for v in value):
        errors[field] = "Use a list of text values."
        return None
    if len(value) > limit:
        errors[field] = f"Keep it to {limit} or fewer."
        return None
    return list(value)


def validate_profile_edit(
    *, titles: Any = _UNSET, total_years: Any = _UNSET, seniority: Any = _UNSET, skills: Any = _UNSET
) -> dict[str, Any]:
    """The validated changes for update_profile_fields (only the given fields). Raises ProfileEditError."""
    errors: dict[str, str] = {}
    changes: dict[str, Any] = {}
    if titles is not _UNSET:
        v = _edit_list(titles, "titles", MAX_EDIT_TITLES, errors)
        if v is not None:
            changes["titles"] = v
    if skills is not _UNSET:
        v = _edit_list(skills, "skills", MAX_EDIT_SKILLS, errors)
        if v is not None:
            changes["skills"] = v
    if total_years is not _UNSET:
        try:
            years = float("nan") if isinstance(total_years, bool) else float(total_years or 0)
        except (TypeError, ValueError):
            years = float("nan")
        if not 0 <= years <= 60:  # also rejects NaN
            errors["total_years"] = "Use a number of years from 0 to 60, for example 6 or 6.5."
        else:
            changes["total_years"] = years
    if seniority is not _UNSET:
        s = str(seniority or "").strip().lower() or None
        if s is not None and s not in SENIORITIES:
            errors["seniority"] = f"Use one of {', '.join(SENIORITIES)}."
        else:
            changes["seniority"] = s
    if errors:
        raise ProfileEditError(errors)
    return changes


def update_profile_fields(
    conn: sqlite3.Connection,
    profile_id: int,
    session_id: str,
    *,
    titles: Any = _UNSET,
    total_years: Any = _UNSET,
    seniority: Any = _UNSET,
    skills: Any = _UNSET,
) -> Profile | None:
    """Edit the user-editable profile fields (titles, total_years, seniority, skills); the others are kept.

    Only the given fields change. Returns the saved Profile, or None when the session doesn't own the profile.
    Raises ProfileEditError (field -> message) on invalid input and ProfileBusy while the background LLM merge
    may still write the row (the write is also guarded in SQL, so the merge can't be overwritten). The caller
    drops cached feeds for the profile (match.api.invalidate_profile)."""
    changes = validate_profile_edit(
        titles=titles, total_years=total_years, seniority=seniority, skills=skills
    )
    with transaction(conn):
        row = conn.execute(
            "SELECT profile_json, llm_status FROM profiles WHERE id = ? AND session_id = ?",
            (profile_id, session_id),
        ).fetchone()
        if row is None:
            return None
        if row[1] == "pending":
            raise ProfileBusy("the profile is still being read")
        data = json.loads(row[0])
        data.update(changes)
        profile = Profile.model_validate(data)
        conn.execute(
            "UPDATE profiles SET profile_json = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now')"
            " WHERE id = ? AND session_id = ? AND llm_status != 'pending'",
            (profile.model_dump_json(), profile_id, session_id),
        )
    return profile


def finish_llm_merge(
    conn: sqlite3.Connection,
    profile_id: int,
    merged: Profile | None,
    default_prefs: Preferences | None,
    meta: dict[str, Any],
) -> bool:
    """Write the background result. Returns False when the profile was deleted meanwhile."""
    meta_json = json.dumps({k: v for k, v in meta.items() if k != "text"})
    with transaction(conn):
        row = conn.execute("SELECT preferences_user_set FROM profiles WHERE id = ?", (profile_id,)).fetchone()
        if row is None:
            return False
        if merged is None:
            conn.execute(
                "UPDATE profiles SET llm_status = 'failed', llm_meta_json = ?,"
                " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id = ?",
                (meta_json, profile_id),
            )
            return True
        conn.execute(
            "UPDATE profiles SET profile_json = ?, parser = 'hybrid', llm_status = 'done', llm_meta_json = ?,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id = ?",
            (merged.model_dump_json(), meta_json, profile_id),
        )
        if not row[0] and default_prefs is not None:
            conn.execute(
                "UPDATE profiles SET preferences_json = ? WHERE id = ?",
                (default_prefs.model_dump_json(), profile_id),
            )
        return True


def _drop_profile_cache(
    conn: sqlite3.Connection, profile_ids: list[int], keep_shas: set[str] | None = None
) -> tuple[int, int]:
    """Delete what these (about to be deleted) profiles left in the caches: the cached LLM parse and the llm_cache
    'profile' rows their reranks wrote (both hold personal data), their rerank status rows, and their match_cache
    rerank rows unless another surviving profile (or `keep_shas`) has the same resume text.
    Returns (llm_cache rows, match_cache rerank rows) deleted. Call inside the deleting transaction."""
    if not profile_ids:
        return 0, 0
    keys: set[str] = set()
    shas: set[str] = set()
    marks = ",".join("?" * len(profile_ids))
    for row in conn.execute(
        f"SELECT llm_meta_json, resume_text_sha256 FROM profiles WHERE id IN ({marks})", profile_ids
    ):
        key = json.loads(row[0] or "{}").get("cache_key")
        if key:
            keys.add(key)
        if row[1]:
            shas.add(row[1])
    for row in conn.execute(
        f"SELECT llm_keys_json, resume_text_sha256 FROM rerank_jobs WHERE profile_id IN ({marks})",
        profile_ids,
    ):
        keys.update(k for k in json.loads(row[0] or "[]") if isinstance(k, str))
        if row[1]:
            shas.add(row[1])
    n_llm = 0
    for key in keys:
        n_llm += conn.execute("DELETE FROM llm_cache WHERE key = ? AND kind = 'profile'", (key,)).rowcount
    conn.execute(f"DELETE FROM rerank_jobs WHERE profile_id IN ({marks})", profile_ids)
    still_used = {
        r[0]
        for r in conn.execute(
            f"SELECT DISTINCT resume_text_sha256 FROM profiles WHERE id NOT IN ({marks})"
            " AND resume_text_sha256 IS NOT NULL",
            profile_ids,
        )
    } | (keep_shas or set())
    n_rerank = purge_rerank_cache(conn, sorted(shas - still_used))
    return n_llm, n_rerank


def delete_session_data(conn: sqlite3.Connection, session_id: str) -> dict[str, int]:
    """Delete-my-data: the session's profiles (with their resume text, cached LLM parses and reranks, rerank
    status), saved jobs and the session."""
    with transaction(conn):
        pids = [r[0] for r in conn.execute("SELECT id FROM profiles WHERE session_id = ?", (session_id,))]
        cache, rerank = _drop_profile_cache(conn, pids)
        profiles = conn.execute("DELETE FROM profiles WHERE session_id = ?", (session_id,)).rowcount
        saved = conn.execute("DELETE FROM saved_jobs WHERE session_id = ?", (session_id,)).rowcount
        sessions = conn.execute(
            "DELETE FROM sessions WHERE id = ? AND user_id IS NULL", (session_id,)
        ).rowcount
    return {
        "profiles": profiles,
        "saved_jobs": saved,
        "sessions": sessions,
        "llm_cache": cache,
        "rerank_cache": rerank,
    }
