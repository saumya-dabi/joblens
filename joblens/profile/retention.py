"""Guest data retention (DR-008, DR-013): guest sessions, their profiles and saved jobs live at most 24 h.

purge_expired() deletes, in one transaction:
- guest sessions whose expires_at has passed (and their profiles and saved jobs, explicitly, not only through
  ON DELETE CASCADE);
- any guest profile older than 24 h, even if its session row was somehow extended. A profile row carries the
  extracted resume text (DR-013), so the text goes with it, together with the profile's rerank status, its
  match_cache rerank rows (unless a surviving profile has the same text) and the llm_cache rows its parse and
  reranks wrote;
- llm_cache rows of kind 'profile' older than 24 h (cached LLM parses and rerank match prompts contain personal
  data);
- match_cache rerank rows older than 24 h that no live profile's text hash owns any more (stragglers written by a
  background rerank that finished after its profile was deleted).
Run it from cron/systemd (`joblens purge`) hourly; the API also calls it opportunistically on upload.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime

from joblens.db import transaction
from joblens.profile.store import GUEST_TTL, _drop_profile_cache, now_utc, ts


def purge_expired(conn: sqlite3.Connection, now: datetime | None = None) -> dict[str, int]:
    now = now or now_utc()
    now_s, cutoff = ts(now), ts(now - GUEST_TTL)
    with transaction(conn):
        expired = "SELECT id FROM sessions WHERE user_id IS NULL AND expires_at <= ?"
        doomed = f"user_id IS NULL AND (session_id IN ({expired}) OR created_at <= ?)"
        pids = [r[0] for r in conn.execute(f"SELECT id FROM profiles WHERE {doomed}", (now_s, cutoff))]
        llm_rows, rerank_rows = _drop_profile_cache(conn, pids)
        saved = conn.execute(f"DELETE FROM saved_jobs WHERE session_id IN ({expired})", (now_s,)).rowcount
        profiles = conn.execute(f"DELETE FROM profiles WHERE {doomed}", (now_s, cutoff)).rowcount
        sessions = conn.execute(
            "DELETE FROM sessions WHERE user_id IS NULL AND expires_at <= ?", (now_s,)
        ).rowcount
        cache = conn.execute(
            "DELETE FROM llm_cache WHERE kind = 'profile' AND created_at <= ?", (cutoff,)
        ).rowcount
        orphans = conn.execute(
            "DELETE FROM match_cache WHERE stage = 'rerank' AND created_at <= ? AND resume_sha256 NOT IN"
            " (SELECT resume_text_sha256 FROM profiles WHERE resume_text_sha256 IS NOT NULL)",
            (cutoff,),
        ).rowcount
        try:
            from joblens.trial import purge_old_usage

            purge_old_usage(conn, keep_days=7, now=now)
        except Exception:
            pass
    return {
        "sessions": sessions,
        "profiles": profiles,
        "saved_jobs": saved,
        "llm_cache": cache + llm_rows,
        "rerank_cache": rerank_rows + orphans,
    }
