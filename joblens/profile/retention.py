"""Guest data retention (DR-008): guest sessions, their profiles and saved jobs live at most 24 h.

purge_expired() deletes, in one transaction:
- guest sessions whose expires_at has passed (and their profiles and saved jobs, explicitly, not only through
  ON DELETE CASCADE);
- any guest profile older than 24 h, even if its session row was somehow extended;
- llm_cache rows of kind 'profile' older than 24 h (cached LLM parses contain personal data).
Run it from cron/systemd (`joblens purge`) hourly; the API also calls it opportunistically on upload.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from joblens.db import transaction
from joblens.profile.store import GUEST_TTL, now_utc, ts


def purge_expired(conn: sqlite3.Connection, now: datetime | None = None) -> dict[str, int]:
    now = now or now_utc()
    now_s, cutoff = ts(now), ts(now - GUEST_TTL)
    with transaction(conn):
        expired = "SELECT id FROM sessions WHERE user_id IS NULL AND expires_at <= ?"
        saved = conn.execute(f"DELETE FROM saved_jobs WHERE session_id IN ({expired})", (now_s,)).rowcount
        profiles = conn.execute(
            f"DELETE FROM profiles WHERE user_id IS NULL AND (session_id IN ({expired}) OR created_at <= ?)",
            (now_s, cutoff),
        ).rowcount
        sessions = conn.execute(
            "DELETE FROM sessions WHERE user_id IS NULL AND expires_at <= ?", (now_s,)
        ).rowcount
        cache = conn.execute(
            "DELETE FROM llm_cache WHERE kind = 'profile' AND created_at <= ?", (cutoff,)
        ).rowcount
    return {"sessions": sessions, "profiles": profiles, "saved_jobs": saved, "llm_cache": cache}
