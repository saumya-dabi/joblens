"""Guest sessions and profile rows (DR-008).

Sessions: the cookie `jl_sid` carries a random 256-bit token; the sessions table stores only sha256(token) as its
id, so a database leak doesn't hand out live sessions. Guest sessions expire 24 h after creation (no sliding
renewal), and the retention purge deletes them with their profiles and saved jobs.

Profiles: one per guest session (a new upload replaces the previous one). Rows hold the file's sha256 and the
parsed profile JSON, never the file or its text.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from joblens.db import transaction
from joblens.profile.models import Preferences, Profile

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
) -> int:
    with transaction(conn):
        old = [r[0] for r in conn.execute("SELECT id FROM profiles WHERE session_id = ?", (session_id,))]
        _drop_profile_cache(conn, old)
        conn.execute("DELETE FROM profiles WHERE session_id = ?", (session_id,))
        cur = conn.execute(
            "INSERT INTO profiles(session_id, resume_sha256, profile_json, preferences_json, parser, llm_status)"
            " VALUES (?, ?, ?, ?, 'rules', ?)",
            (session_id, resume_sha256, profile.model_dump_json(), preferences.model_dump_json(), llm_status),
        )
        return int(cur.lastrowid)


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


def _drop_profile_cache(conn: sqlite3.Connection, profile_ids: list[int]) -> int:
    """Delete the cached LLM parses that belong to these profiles (they contain parsed personal data)."""
    n = 0
    for pid in profile_ids:
        row = conn.execute("SELECT llm_meta_json FROM profiles WHERE id = ?", (pid,)).fetchone()
        key = json.loads(row[0] or "{}").get("cache_key") if row else None
        if key:
            n += conn.execute("DELETE FROM llm_cache WHERE key = ? AND kind = 'profile'", (key,)).rowcount
    return n


def delete_session_data(conn: sqlite3.Connection, session_id: str) -> dict[str, int]:
    """Delete-my-data: the session's profiles (and their cached LLM parses), saved jobs and the session."""
    with transaction(conn):
        pids = [r[0] for r in conn.execute("SELECT id FROM profiles WHERE session_id = ?", (session_id,))]
        cache = _drop_profile_cache(conn, pids)
        profiles = conn.execute("DELETE FROM profiles WHERE session_id = ?", (session_id,)).rowcount
        saved = conn.execute("DELETE FROM saved_jobs WHERE session_id = ?", (session_id,)).rowcount
        sessions = conn.execute(
            "DELETE FROM sessions WHERE id = ? AND user_id IS NULL", (session_id,)
        ).rowcount
    return {"profiles": profiles, "saved_jobs": saved, "sessions": sessions, "llm_cache": cache}
