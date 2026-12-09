"""Daily AI trial attempts for guests and site-wide daily AI budget (INBOX 2026-10-30).

Rules:
1. Guests (no account): 3 AI fit checks and 3 AI resume reads per UTC day per guest
   session, with a looser backstop of 10 per client IP (main.client_ip) so clearing
   cookies can't reset it forever but guests sharing one network (an office, a campus,
   a phone carrier's NAT) don't spend each other's checks (DR-038). Signed-in users:
   no per-user limit.
2. Site-wide daily AI budget (config JOBLENS_LLM_DAILY_CALLS, default 600 calls)
   shared by everyone. When spent or every free model in cooldown, all AI features
   fall back to normal non-AI match score with a clear note; nothing errors.
   The resume falls back to the rules parser.
3. Remove omniroute from JobLens's default LLM chain (Gemini + OpenRouter :free only).
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Literal

GUEST_DAILY_LIMIT = 3
# DR-038: per-IP backstop. A network shared by several guests keeps 3 each until 10 are spent there.
IP_DAILY_LIMIT = 10
DEFAULT_DAILY_AI_BUDGET = 600

TrialKind = Literal["deep_check", "resume_read", "first_check"]
# DR-044: the automatic fit check on a guest's first feed is free: it has its own allowance of 1 per session, under the
# same per-IP backstop, so it never spends one of the 3 fit checks the guest chooses to run.
SESSION_LIMITS: dict[str, int] = {"first_check": 1}


def today_utc(now: datetime | None = None) -> str:
    """Current UTC date formatted as YYYY-MM-DD."""
    d = now or datetime.now(UTC)
    return d.strftime("%Y-%m-%d")


def get_guest_usage(
    conn: sqlite3.Connection,
    kind: TrialKind,
    session_id: str | None,
    ip: str | None,
    now: datetime | None = None,
) -> tuple[int, int]:
    """Return (used, remaining) for a guest on the current UTC date.

    remaining is what both limits still allow (DR-038): GUEST_DAILY_LIMIT per session and IP_DAILY_LIMIT per IP.
    used is GUEST_DAILY_LIMIT - remaining, so a session the IP backstop has stopped reads as fully used.
    """
    dt = today_utc(now)
    sess_hits = 0
    ip_hits = 0
    if session_id:
        row = conn.execute(
            "SELECT count FROM ai_usage WHERE utc_date = ? AND kind = ? AND entity_type = 'session' AND entity_id = ?",
            (dt, kind, session_id),
        ).fetchone()
        if row:
            sess_hits = int(row[0])
    if ip:
        row = conn.execute(
            "SELECT count FROM ai_usage WHERE utc_date = ? AND kind = ? AND entity_type = 'ip' AND entity_id = ?",
            (dt, kind, ip),
        ).fetchone()
        if row:
            ip_hits = int(row[0])
    limit = SESSION_LIMITS.get(kind, GUEST_DAILY_LIMIT)
    remaining = max(0, min(limit - sess_hits, IP_DAILY_LIMIT - ip_hits))
    return limit - remaining, remaining


def check_guest_trial(
    conn: sqlite3.Connection,
    kind: TrialKind,
    session_id: str | None,
    ip: str | None,
    now: datetime | None = None,
) -> tuple[bool, int]:
    """Check if guest can use an AI feature. Returns (allowed, remaining)."""
    used, remaining = get_guest_usage(conn, kind, session_id, ip, now)
    return remaining > 0, remaining


def record_guest_trial(
    conn: sqlite3.Connection,
    kind: TrialKind,
    session_id: str | None,
    ip: str | None,
    now: datetime | None = None,
) -> None:
    """Increment the usage counters for session_id and ip."""
    dt = today_utc(now)
    if session_id:
        conn.execute(
            """INSERT INTO ai_usage(utc_date, kind, entity_type, entity_id, count)
               VALUES (?, ?, 'session', ?, 1)
               ON CONFLICT(utc_date, kind, entity_type, entity_id)
               DO UPDATE SET count = count + 1""",
            (dt, kind, session_id),
        )
    if ip:
        conn.execute(
            """INSERT INTO ai_usage(utc_date, kind, entity_type, entity_id, count)
               VALUES (?, ?, 'ip', ?, 1)
               ON CONFLICT(utc_date, kind, entity_type, entity_id)
               DO UPDATE SET count = count + 1""",
            (dt, kind, ip),
        )


def get_global_ai_calls(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """Current number of site-wide AI calls made on the current UTC date."""
    dt = today_utc(now)
    row = conn.execute(
        "SELECT count FROM ai_usage WHERE utc_date = ? AND kind = 'llm_call' AND entity_type = 'global' AND entity_id = 'global'",
        (dt,),
    ).fetchone()
    return int(row[0]) if row else 0


def check_global_budget(
    conn: sqlite3.Connection,
    daily_cap: int = DEFAULT_DAILY_AI_BUDGET,
    now: datetime | None = None,
) -> bool:
    """True if global daily budget is not exhausted."""
    return get_global_ai_calls(conn, now) < daily_cap


def record_global_ai_call(conn: sqlite3.Connection, count: int = 1, now: datetime | None = None) -> int:
    """Increment site-wide AI call counter."""
    dt = today_utc(now)
    conn.execute(
        """INSERT INTO ai_usage(utc_date, kind, entity_type, entity_id, count)
           VALUES (?, 'llm_call', 'global', 'global', ?)
           ON CONFLICT(utc_date, kind, entity_type, entity_id)
           DO UPDATE SET count = count + ?""",
        (dt, count, count),
    )
    return get_global_ai_calls(conn, now)


def purge_old_usage(conn: sqlite3.Connection, keep_days: int = 7, now: datetime | None = None) -> int:
    """Delete usage rows older than keep_days UTC days."""
    d = now or datetime.now(UTC)
    cutoff = (d - timedelta(days=keep_days)).strftime("%Y-%m-%d")
    cur = conn.execute("DELETE FROM ai_usage WHERE utc_date < ?", (cutoff,))
    return cur.rowcount
