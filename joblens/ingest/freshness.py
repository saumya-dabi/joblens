"""Freshness and visibility rules shared by the `visible_jobs` view (migration 0005), stats and expiry.

- A job's freshness date is its posting date, or when we first saw it if the source gives none (FRESH_AT).
  Future posting dates are clamped to first sight by the store (store.sane_posted_at).
- Visible by default: open, and fresh within VISIBLE_DAYS (45).
- Search/feed sources (kind 'search' or 'aggregator') never give a full snapshot, so their postings expire when not
  seen for STALE_DAYS (21); see joblens.ingest.expire.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

VISIBLE_DAYS = 45
STALE_DAYS = 21
FRESH_DAYS = 30  # P2 acceptance: share of open jobs posted in the last 30 days
FRESH_AT = "COALESCE(posted_at, first_seen_at)"
FEED_KINDS = ("search", "aggregator")


def iso_days_ago(days: float, now: datetime | None = None) -> str:
    return ((now or datetime.now(UTC)) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def visible_where(alias: str = "", days: int = VISIBLE_DAYS) -> tuple[str, tuple[str]]:
    """SQL predicate (and its parameter) equivalent to the visible_jobs view, for an arbitrary cut-off."""
    p = f"{alias}." if alias else ""
    return (
        f"{p}closed_at IS NULL AND COALESCE({p}posted_at, {p}first_seen_at) >= ?",
        (iso_days_ago(days),),
    )
