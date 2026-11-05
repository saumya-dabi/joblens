"""The PostHog deletion queue (spec 2026-11-05 section 5.1).

"Delete my data" for a signed-in user calls `queue(conn, "u_<uid>")` before the users row goes: the id joins the
in-memory deny set (no new event is sent for it) and a row in `analytics_deletions` (migration 0020). The hourly
`joblens purge` calls `process`, which asks PostHog to delete that person and their events
(`POST /api/projects/{id}/persons/bulk_delete/`, a personal API key with only `person:write`):

- a row younger than 15 minutes waits, so events still in flight have landed;
- 202 with `persons_found >= 1`: `found_at` is set; the first run at least an hour later sends once more (for
  stragglers) and, on a 202, deletes the row;
- 202 with `persons_found == 0`: retried every run until 24 h after `requested_at`, then the row is dropped (nothing
  of that id reached PostHog);
- any other answer, or no answer: `attempts` goes up, the status is kept (0 = no answer) and the row stays, however
  long PostHog is down;
- no `JOBLENS_POSTHOG_DELETE_KEY`: nothing is sent.

Guests (`g_`, `v_`) have no PostHog person and are never queued. The key is never logged.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime, timedelta

import httpx

from joblens import analytics
from joblens.config import Settings

log = logging.getLogger("joblens.analytics.deletions")

API_HOST = "https://us.posthog.com"  # PostHog's app/API host (the ingestion host is us.i.posthog.com)
WAIT = timedelta(minutes=15)
SECOND_PASS_AFTER = timedelta(hours=1)
GIVE_UP_NOT_FOUND = timedelta(hours=24)
TIMEOUT_S = 10.0
BATCH = 200
TS = "%Y-%m-%dT%H:%M:%SZ"
NO_ANSWER = 0  # last_status when the request raised (DNS, timeout, connection refused)

TRANSPORT: httpx.BaseTransport | None = None  # tests: an httpx.MockTransport for `joblens purge`


def _now(now: datetime | None) -> datetime:
    return (now or datetime.now(UTC)).astimezone(UTC)


def _ts(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime(TS)


def _parse(value: str) -> datetime:
    return datetime.strptime(value, TS).replace(tzinfo=UTC)


def queue(conn: sqlite3.Connection, distinct_id: str, now: datetime | None = None) -> None:
    """Forget the id in this process and queue its PostHog deletion. A second request for the same id keeps the
    first request time."""
    analytics.forget(distinct_id)
    conn.execute(
        "INSERT OR IGNORE INTO analytics_deletions(distinct_id, requested_at) VALUES (?, ?)",
        (distinct_id, _ts(_now(now))),
    )


def _zero() -> dict[str, int]:
    return {"sent": 0, "confirmed": 0, "done": 0, "dropped": 0, "failed": 0}


def _send(client: httpx.Client, url: str, key: str, distinct_id: str) -> tuple[int, int | None]:
    """(HTTP status or NO_ANSWER, persons_found or None)."""
    try:
        resp = client.post(
            url,
            json={"distinct_ids": [distinct_id], "delete_events": True},
            headers={"Authorization": f"Bearer {key}"},
        )
    except Exception as exc:  # noqa: BLE001 - PostHog down: the row stays for the next run
        log.info("analytics_deletion_no_answer", extra={"error": type(exc).__name__})
        return NO_ANSWER, None
    found = None
    if resp.status_code == 202:
        try:
            value = resp.json().get("persons_found")
            found = int(value) if value is not None else None
        except Exception:  # noqa: BLE001 - an unreadable 202 counts as a failure
            found = None
    return resp.status_code, found


def process(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    now: datetime | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, int]:
    """One pass over the queue (the hourly purge). Returns counts: sent (requests made), confirmed (found, second
    pass due), done (second pass sent, row deleted), dropped (never found in 24 h, row deleted), failed (no 202)."""
    out = _zero()
    key = settings.posthog_delete_key.get_secret_value() if settings.posthog_delete_key else ""
    if not key:
        return out
    at = _now(now)
    rows = conn.execute(
        "SELECT distinct_id, requested_at, found_at FROM analytics_deletions WHERE requested_at <= ?"
        " ORDER BY requested_at LIMIT ?",
        (_ts(at - WAIT), BATCH),
    ).fetchall()
    due = [r for r in rows if r[2] is None or at - _parse(r[2]) >= SECOND_PASS_AFTER]
    if not due:
        return out
    url = f"{API_HOST}/api/projects/{int(settings.posthog_project_id)}/persons/bulk_delete/"
    with httpx.Client(transport=transport or TRANSPORT, timeout=TIMEOUT_S) as client:
        for distinct_id, requested_at, found_at in due:
            status, found = _send(client, url, key, distinct_id)
            out["sent"] += 1
            if status != 202 or found is None:
                out["failed"] += 1
                conn.execute(
                    "UPDATE analytics_deletions SET attempts = attempts + 1, last_status = ? WHERE distinct_id = ?",
                    (status, distinct_id),
                )
                continue
            if found_at is not None:  # the second pass: done
                out["done"] += 1
                conn.execute("DELETE FROM analytics_deletions WHERE distinct_id = ?", (distinct_id,))
            elif found >= 1:
                out["confirmed"] += 1
                conn.execute(
                    "UPDATE analytics_deletions SET attempts = attempts + 1, last_status = 202, found_at = ?"
                    " WHERE distinct_id = ?",
                    (_ts(at), distinct_id),
                )
            elif at - _parse(requested_at) >= GIVE_UP_NOT_FOUND:
                out["dropped"] += 1
                conn.execute("DELETE FROM analytics_deletions WHERE distinct_id = ?", (distinct_id,))
            else:
                conn.execute(
                    "UPDATE analytics_deletions SET attempts = attempts + 1, last_status = 202 WHERE distinct_id = ?",
                    (distinct_id,),
                )
    log.info("analytics_deletions", extra=out)
    return out
