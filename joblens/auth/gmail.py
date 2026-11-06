"""Gmail job-alert sync (P6): pull the signed-in user's recent alert emails and add the jobs as their own.

POST /api/gmail/sync calls start(): it writes a sync_runs row (via 'gmail') and hands the work to a small thread
pool (at most one run per user at a time), so the request returns 202 at once. The run:
  1. gets a fresh access token (joblens.auth.tokens.get_google_access_token; refresh when expired),
  2. lists up to MAX_MESSAGES messages matching QUERY (users.messages.list, newest first),
  3. skips messages it already turned into jobs for this user (user_jobs.external_ref = the message id),
  4. fetches each remaining message (format=raw), parses it with joblens.alerts.parse.parse_alert_email and adds
     every job with userjobs.add_user_job(via='gmail', platform, external_ref=message id),
  5. finishes the sync_runs row: items_seen = job cards parsed, items_new = jobs newly added to the user's list.
Email bodies are parsed in memory and never stored or logged; only message ids end up in user_jobs.
"""

from __future__ import annotations

import base64
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as futures_wait

import httpx

from joblens.auth import http
from joblens.auth.tokens import get_google_access_token
from joblens.config import Settings
from joblens.userjobs.store import Owner, add_user_job, finish_sync_run, start_sync_run

log = logging.getLogger("joblens.auth.gmail")

GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
ALERT_SENDERS = (
    "jobalerts-noreply@linkedin.com",
    "jobs-noreply@linkedin.com",
    "naukri.com",
    "indeed.com",
    "glassdoor.com",
    "wellfound.com",
    "angel.co",
    "instahyre.com",
    "foundit.in",
    "iimjobs.com",
    "hirist.tech",
    "hirist.com",
    "cutshort.io",
)
QUERY = "newer_than:30d (" + " OR ".join(f"from:{s}" for s in ALERT_SENDERS) + ")"
MAX_MESSAGES = 100
MAX_RUN_S = 240.0  # a background run stops fetching after this; the next sync picks up the rest
MAX_WORKERS = 2

OpenConn = Callable[[], tuple[sqlite3.Connection, bool]]

_executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="gmail-sync")
_lock = threading.Lock()
_active: dict[int, tuple[int, Future]] = {}  # user id -> (run id, future)


class SyncError(Exception):
    """A run-ending failure with a short code stored on the sync_runs row."""


def wait_idle(timeout: float = 30.0) -> bool:
    """Block until no sync runs in this process (tests). True when idle."""
    with _lock:
        futs = [f for _, f in _active.values()]
    if not futs:
        return True
    _, pending = futures_wait(futs, timeout=timeout)
    return not pending


def start(conn: sqlite3.Connection, open_conn: OpenConn, settings: Settings, user_id: int) -> int:
    """Queue a sync for the user and return its run id (the running one, if a sync is already going)."""
    with _lock:
        cur = _active.get(user_id)
        if cur is not None and not cur[1].done():
            return cur[0]
        run_id = start_sync_run(conn, Owner(user_id=user_id), via="gmail")
        fut = _executor.submit(_run, open_conn, settings, user_id, run_id)
        _active[user_id] = (run_id, fut)

    def _done(_f: Future, uid: int = user_id, rid: int = run_id) -> None:
        with _lock:
            if _active.get(uid, (None,))[0] == rid:
                _active.pop(uid, None)

    fut.add_done_callback(_done)
    return run_id


def run_status(conn: sqlite3.Connection, user_id: int, run_id: int) -> dict | None:
    row = conn.execute(
        "SELECT id, status, items_seen, items_new, error, started_at, finished_at FROM sync_runs"
        " WHERE id = ? AND user_id = ? AND via = 'gmail'",
        (run_id, user_id),
    ).fetchone()
    if row is None:
        return None
    return {
        "run_id": row[0],
        "status": row[1],
        "items_seen": row[2],
        "items_new": row[3],
        "error": row[4],
        "started_at": row[5],
        "finished_at": row[6],
    }


def _list_ids(c: httpx.Client, token: str) -> list[str]:
    ids: list[str] = []
    page: str | None = None
    while len(ids) < MAX_MESSAGES:
        params = {"q": QUERY, "maxResults": str(min(100, MAX_MESSAGES - len(ids)))}
        if page:
            params["pageToken"] = page
        resp = c.get(f"{GMAIL_API}/messages", params=params, headers={"Authorization": f"Bearer {token}"})
        if resp.status_code in (401, 403):
            raise SyncError("connect_google")
        if resp.status_code != 200:
            raise SyncError(f"gmail_list_http_{resp.status_code}")
        body = resp.json()
        ids.extend(str(m["id"]) for m in body.get("messages", []) if isinstance(m, dict) and m.get("id"))
        page = body.get("nextPageToken")
        if not page:
            break
    return ids[:MAX_MESSAGES]


def _fetch_raw(c: httpx.Client, token: str, msg_id: str) -> bytes | None:
    resp = c.get(
        f"{GMAIL_API}/messages/{msg_id}",
        params={"format": "raw"},
        headers={"Authorization": f"Bearer {token}"},
    )
    if resp.status_code in (401, 403):
        raise SyncError("connect_google")
    if resp.status_code != 200:
        return None  # deleted meanwhile, or a transient error: skip it, the next sync retries
    raw = resp.json().get("raw")
    if not isinstance(raw, str):
        return None
    try:
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except ValueError:
        return None


def sync_user(conn: sqlite3.Connection, settings: Settings, user_id: int) -> tuple[int, int, int]:
    """One synchronous sync for a user. Returns (messages fetched, job cards parsed, new jobs). Raises SyncError."""
    from joblens.alerts.parse import parse_alert_email  # lazy: written in parallel (alerts agent)

    token = get_google_access_token(conn, user_id, settings)
    if not token:
        raise SyncError("connect_google")
    owner = Owner(user_id=user_id)
    done = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT external_ref FROM user_jobs WHERE user_id = ? AND via = 'gmail'"
            " AND external_ref IS NOT NULL",
            (user_id,),
        )
    }
    deadline = time.monotonic() + MAX_RUN_S
    fetched = seen = new = 0
    with http.client() as c:
        for msg_id in _list_ids(c, token):
            if msg_id in done:
                continue
            if time.monotonic() > deadline:
                break
            raw = _fetch_raw(c, token, msg_id)
            if raw is None:
                continue
            fetched += 1
            try:
                parsed = parse_alert_email(raw)
            except Exception:  # one odd email must not end the run; never log its content
                log.warning("alert parse failed", extra={"user_id": user_id})
                continue
            finally:
                del raw
            for job in parsed.jobs:
                seen += 1
                try:
                    res = add_user_job(
                        conn, owner, job, via="gmail", platform=parsed.platform, external_ref=msg_id
                    )
                except ValueError:
                    continue
                new += int(res.new_link)
    return fetched, seen, new


def _run(open_conn: OpenConn, settings: Settings, user_id: int, run_id: int) -> None:
    conn, close = open_conn()
    seen = new = 0
    status = "error"
    try:
        fetched, seen, new = sync_user(conn, settings, user_id)
        finish_sync_run(conn, run_id, seen, new)
        status = "ok"
        log.info(
            "gmail sync done",
            extra={"user_id": user_id, "run_id": run_id, "messages": fetched, "seen": seen, "new": new},
        )
    except SyncError as exc:
        finish_sync_run(conn, run_id, seen, new, error=str(exc))
        status = "connect_google" if str(exc) == "connect_google" else "error"
        log.info("gmail sync failed", extra={"user_id": user_id, "run_id": run_id, "error": str(exc)})
    except Exception as exc:
        log.exception("gmail sync crashed", extra={"user_id": user_id, "run_id": run_id})
        try:
            finish_sync_run(conn, run_id, seen, new, error=f"internal_{type(exc).__name__}")
        except Exception:  # pragma: no cover - best effort
            log.exception("gmail sync could not record its failure")
    finally:
        _track_finished(conn, user_id, status, seen, new)
        if close:
            conn.close()


def _track_finished(conn: sqlite3.Connection, user_id: int, status: str, seen: int, new: int) -> None:
    """`gmail_sync_finished` (spec 6.1), a background event under the account's `u_` id."""
    from joblens import analytics
    from joblens.analytics import identity

    if not analytics.enabled():
        return  # analytics off: no uid read (I5)
    try:
        row = conn.execute("SELECT uid FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row or not row[0]:
            return
        with analytics.bind(identity.user_id(row[0])):
            analytics.track(
                "gmail_sync_finished", props={"status": status, "items_seen": seen, "items_new": new}
            )
    except Exception:  # noqa: BLE001 - analytics never breaks a sync
        log.debug("gmail_sync_finished event failed", exc_info=True)
