"""Run connectors: fetch each target, normalize, upsert, close dropped postings, and record health.

Threads and writes. Worker threads only fetch. The source's own thread normalizes and writes, one target at a time,
through store.retry_locked (one writer per process, short WRITE_BATCH transactions, a 120 s busy timeout and lock
retries), so 'database is locked' fails at most one target, never the source. A write error on one target is
recorded and the run goes on.

Memory. At most `workers + 2` targets are in flight (submitted or fetched but not yet written), and a target's jobs
are dropped as soon as they are written. The old runner submitted every target at once and kept every finished
future (each holding a whole board's postings) until the end of the source, which grew the ATS unit to its 2 GB cap.

Dead boards. A seeded board that answers 404/410 on two consecutive runs goes on data/seeds/dead/<ats>.tsv and
is no longer fetched (seeds.load_seeds skips it); an explicit --target still fetches it.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from joblens.ingest import seeds
from joblens.ingest.base import get_connector
from joblens.ingest.freshness import FEED_KINDS, VISIBLE_DAYS, iso_days_ago
from joblens.ingest.http import PoliteClient, SourceBlocked, domain_rule
from joblens.ingest.normalize import normalize
from joblens.ingest.store import (
    WRITE_BATCH,
    UpsertStats,
    configure_writer,
    ensure_source,
    mark_gone,
    now_iso,
    retry_locked,
    upsert_jobs,
)
from joblens.logging import log_context

log = logging.getLogger("joblens.ingest")

BLOCK_PAUSE = timedelta(hours=6)
MAX_HOST_BLOCKS = (
    3  # per-host-block sources: this many distinct blocked hosts in one run pauses the whole source
)
DEAD_AFTER = 2  # consecutive 404/410 runs before a seeded board goes on the dead list
_GONE = re.compile(r"\((404|410)\)")
_STATUS = re.compile(r"\((\d{3})\)|'(\d{3}) [A-Z]|answered (\d{3})")
_EXC = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*)\(")


def source_paused(conn: sqlite3.Connection, source_id: str) -> bool:
    row = conn.execute("SELECT paused_until, enabled FROM sources WHERE id = ?", (source_id,)).fetchone()
    if not row:
        return False
    if not row["enabled"]:
        return True
    return bool(row["paused_until"] and row["paused_until"] > now_iso())


def error_category(err: str | None) -> str:
    """'board not found (404)' -> 'http_404'; "HTTPStatusError(\"Client error '403 Forbidden' ...\")" -> 'http_403';
    'ReadTimeout(...)' -> 'ReadTimeout'; anything else -> its first 40 characters."""
    if not err:
        return "none"
    if err.startswith("write failed: "):
        return "write_failed:" + error_category(err[len("write failed: ") :])
    if m := _STATUS.search(err):
        return "http_" + next(g for g in m.groups() if g)
    if m := _EXC.match(err):
        return m.group(1)
    return err[:40]


def _fetch(connector, client: PoliteClient, target: str):
    """Worker thread: fetch one target. Never raises; the exception (if any) is returned for the writer."""
    with log_context(source=connector.source_id, target=target or None):
        client.reset_thread_requests()
        started = now_iso()
        try:
            return target, started, connector.fetch(client, target), None, client.thread_requests()
        except Exception as exc:
            return target, started, None, exc, client.thread_requests()


def _insert_run(conn, source_id, target, started, n_requests, status, error, stats: UpsertStats) -> None:
    conn.execute(
        "INSERT INTO source_runs(source_id, target, started_at, finished_at, status, http_requests, error,"
        " jobs_seen, jobs_new, jobs_closed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            source_id,
            target,
            started,
            now_iso(),
            status,
            n_requests,
            error,
            stats.seen,
            stats.new,
            stats.closed,
        ),
    )


def _write(
    conn: sqlite3.Connection, connector, target, started, result, exc, n_requests
) -> tuple[UpsertStats, str | None]:
    """Normalize (no lock) and write one target in short transactions; record one finished source_runs row.
    Returns (stats, error or None). Raises only if even the source_runs row can't be written."""
    sid = connector.source_id
    stats = UpsertStats()
    if exc is not None:
        log.warning("fetch failed", extra={"err": repr(exc)})
        error = repr(exc)[:500]
        retry_locked(conn, _insert_run, conn, sid, target, started, n_requests, "error", error, stats)
        return stats, error
    jobs = []
    raws, result.jobs = result.jobs, []
    while (
        raws
    ):  # pop as we go: a posting's raw HTML is freed once it is normalized (big boards are 2,500+ jobs)
        raw = raws.pop()
        try:
            jobs.append(normalize(raw))
        except Exception as e:  # one bad posting must not sink the board
            log.warning("normalize failed", extra={"err": repr(e)})
    raw = None
    jobs.reverse()
    if getattr(connector, "kind", "ats") in FEED_KINDS:
        # Feeds can't tell us a posting closed, and some (The Muse) serve postings years old: index only what the
        # default view would show (P2: older than 45 days is hidden). Unseen feed postings expire (expire.py).
        cutoff = iso_days_ago(VISIBLE_DAYS)
        fresh = [j for j in jobs if not j.posted_at or j.posted_at >= cutoff]
        if len(fresh) < len(jobs):
            log.info("skipped stale feed postings", extra={"n": len(jobs) - len(fresh)})
        jobs = fresh
    error = result.error
    try:
        for i in range(0, len(jobs), WRITE_BATCH):
            s = retry_locked(conn, upsert_jobs, conn, jobs[i : i + WRITE_BATCH], seen_at=started)
            for k, v in asdict(s).items():
                setattr(stats, k, getattr(stats, k) + v)
        if result.complete and not result.error:
            seen_ids = {j.external_id for j in jobs}
            stats.closed = retry_locked(conn, mark_gone, conn, sid, seen_ids, target or None, started)
    except Exception as e:  # still locked after the retries, or a bad row: fail this target, not the source
        log.exception("write failed", extra={"err": repr(e)})
        error = f"write failed: {e!r}"[:500]
    status = "ok" if not error else "error"
    retry_locked(conn, _insert_run, conn, sid, target, started, n_requests, status, error, stats)
    return stats, error


def _order_by_staleness(conn: sqlite3.Connection, source_id: str, tlist: list[str]) -> list[str]:
    """Never-fetched targets first, then the ones fetched longest ago: a run cut short by its time budget (the
    Workday seed list doesn't fit in one run) resumes where the last one stopped instead of redoing the start."""
    last = dict(
        conn.execute(
            "SELECT target, MAX(started_at) FROM source_runs WHERE source_id = ? GROUP BY target",
            (source_id,),
        ).fetchall()
    )
    if not last:
        return tlist
    return sorted(tlist, key=lambda t: last.get(t) or "")


def prune_dead_targets(conn: sqlite3.Connection, connector, gone: dict[str, str], seed_dir=None) -> int:
    """Seeded boards whose last DEAD_AFTER finished runs all answered 404/410 go on the dead list."""
    dead = {}
    for target, err in gone.items():
        rows = conn.execute(
            "SELECT error FROM source_runs WHERE source_id = ? AND target = ? AND finished_at IS NOT NULL"
            " ORDER BY id DESC LIMIT ?",
            (connector.source_id, target, DEAD_AFTER),
        ).fetchall()
        if len(rows) >= DEAD_AFTER and all(r[0] and _GONE.search(r[0]) for r in rows):
            dead[target] = err
    n = seeds.mark_dead(
        getattr(connector, "seed_name", connector.source_id), dead, now_iso(), seed_dir or seeds.SEED_DIR
    )
    if n:
        log.warning("dead boards pruned from seeds", extra={"n": n})
    return n


def _set_source_state(conn, source_id, blocked, ok_targets, err_targets) -> str | None:
    if blocked is not None:
        until = (datetime.now(UTC) + BLOCK_PAUSE).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute(
            "UPDATE sources SET paused_until = ?, last_error = ? WHERE id = ?",
            (until, str(blocked), source_id),
        )
        return until
    if ok_targets:
        conn.execute(
            "UPDATE sources SET last_success_at = ?, last_error = NULL WHERE id = ?", (now_iso(), source_id)
        )
    elif err_targets:
        conn.execute(
            "UPDATE sources SET last_error = ? WHERE id = ?", (f"{err_targets} targets failed", source_id)
        )
    return None


def run_source(
    conn: sqlite3.Connection,
    source_id: str,
    targets: list[str] | None = None,
    limit: int | None = None,
    client: PoliteClient | None = None,
    workers: int = 1,
    deadline: float | None = None,
    seed_dir=None,
) -> dict:
    """Fetch targets in worker threads (at most workers + 2 in flight) and write from this thread only.
    `deadline` (time.monotonic()) stops submitting new targets once passed; in-flight ones are still written."""
    connector = get_connector(source_id)
    configure_writer(conn)
    with log_context(source=source_id):
        return _run(conn, connector, source_id, targets, limit, client, workers, deadline, seed_dir)


def _run(conn, connector, source_id, targets, limit, client, workers, deadline, seed_dir) -> dict:
    retry_locked(
        conn,
        ensure_source,
        conn,
        source_id,
        connector.kind,
        connector.rate_limit_per_min,
        connector.daily_cap,
    )
    if source_paused(conn, source_id):
        log.info("source paused")
        return {"source": source_id, "skipped": "paused"}
    own_client = client is None
    client = client or PoliteClient(**getattr(connector, "client_options", {}))
    if targets is not None:
        tlist = list(targets)
    else:
        tlist = _order_by_staleness(conn, source_id, list(connector.targets()))
    if limit is not None:
        tlist = tlist[:limit]
    # Single-host sources gain nothing from more workers than their hosts allow (the host lock serializes them),
    # and every extra worker can hold one more fetched board in memory.
    workers = max(1, min(workers, getattr(connector, "max_workers", workers)))
    per_host = getattr(connector, "per_host_block", False)
    target_host = getattr(connector, "target_host", None)
    total = UpsertStats()
    ok_targets = err_targets = skipped = http_requests = 0
    errors: Counter[str] = Counter()
    gone: dict[str, str] = {}
    blocked_hosts: set[str] = set()
    blocked_domains: set[str] = set()
    blocked: SourceBlocked | None = None
    stopped = None
    t0 = time.monotonic()
    window = max(1, workers) + 2  # in flight: one per worker plus two fetched boards waiting for the writer
    ex = ThreadPoolExecutor(max(1, workers), thread_name_prefix=f"fetch-{source_id}")
    pending: set = set()
    idx = 0
    try:
        while True:
            # Top up the window: never more than workers + 2 targets submitted but not yet written.
            while stopped is None and len(pending) < window and idx < len(tlist):
                if deadline is not None and time.monotonic() > deadline:
                    stopped = "time budget"
                    break
                t = tlist[idx]
                idx += 1
                if target_host is not None and client.key_blocked(target_host(t)):
                    skipped += 1  # its domain used up its 429 back-offs this run: don't even ask
                    continue
                pending.add(ex.submit(_fetch, connector, client, t))
            if not pending:
                break
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            for fut in done:
                target, started, result, exc, n = fut.result()
                http_requests += n
                with log_context(target=target or None):
                    if isinstance(exc, SourceBlocked):
                        if exc.cached:  # no request was made: not worth a source_runs row
                            skipped += 1
                            continue
                        if not per_host:
                            blocked, stopped = exc, "blocked"
                        elif exc.shared:
                            blocked_domains.add(exc.key)
                        else:
                            blocked_hosts.add(exc.key)
                            if len(blocked_hosts) >= MAX_HOST_BLOCKS:
                                blocked, stopped = exc, "blocked"
                    try:
                        s, err = _write(conn, connector, target, started, result, exc, n)
                    except Exception as e:  # even the source_runs row failed: count it, keep going
                        log.error("could not record target", extra={"err": repr(e)})
                        s, err = UpsertStats(), repr(e)
                if err is None:
                    ok_targets += 1
                else:
                    err_targets += 1
                    errors[error_category(err)] += 1
                    if exc is None and _GONE.search(err):
                        gone[target] = err
                for k, v in asdict(s).items():
                    setattr(total, k, getattr(total, k) + v)
                result = None  # drop the board's postings now, not at the end of the source
            done = fut = None  # written futures hold whole boards: release them before topping up the window
    finally:
        ex.shutdown(wait=True, cancel_futures=True)
        n_429 = sum(getattr(client, "count_429", {}).values())
        # A shared domain can also be blocked mid-board (Workday pages): the connector then returns partial data.
        blocked_domains.update(k for k in getattr(client, "blocked_keys", {}) if domain_rule(k))
        if own_client:
            client.close()
    if blocked is None and blocked_domains:
        blocked = SourceBlocked(
            next(iter(blocked_domains)), 429, key=",".join(sorted(blocked_domains)), shared=True
        )
    paused_until = retry_locked(conn, _set_source_state, conn, source_id, blocked, ok_targets, err_targets)
    if paused_until:
        persisted = conn.execute("SELECT paused_until FROM sources WHERE id = ?", (source_id,)).fetchone()
        log.warning(
            "source blocked; paused 6h",
            extra={"err": str(blocked), "paused_until": persisted[0] if persisted else None},
        )
    dead = 0
    if gone and targets is None:
        try:
            dead = prune_dead_targets(conn, connector, gone, seed_dir)
        except OSError as e:
            log.error("could not update the dead-board list", extra={"err": repr(e)})
    out = {
        "source": source_id,
        "targets": len(tlist),
        "ok_targets": ok_targets,
        "error_targets": err_targets,
        "skipped_targets": skipped + (len(tlist) - idx),
        "blocked": bool(blocked),
        "stopped": stopped,
        "http_requests": http_requests,
        "http_429": n_429,
        "errors": dict(errors),
        "dead_marked": dead,
        "secs": round(time.monotonic() - t0, 1),
    } | asdict(total)
    log.info("source done", extra=out)
    return out


def triage_errors(conn: sqlite3.Connection, since: str | None = None) -> dict:
    """Read-only: error targets per source by category (HTTP status or exception), plus how many 404/410 boards
    are one more miss away from the dead list and how many are already on it."""
    rows = conn.execute(
        "SELECT source_id, target, error FROM source_runs WHERE status = 'error' AND started_at >= ?",
        (since or "",),
    ).fetchall()
    out: dict[str, dict] = {}
    for sid, _target, err in rows:
        d = out.setdefault(sid, {"errors": Counter()})
        d["errors"][error_category(err)] += 1
    last2: dict[tuple[str, str], list[str | None]] = {}
    for sid, target, err in conn.execute(
        "SELECT source_id, target, error FROM source_runs WHERE finished_at IS NOT NULL ORDER BY id DESC"
    ):
        lst = last2.setdefault((sid, target), [])
        if len(lst) < DEAD_AFTER:
            lst.append(err)
    for (sid, _target), errs in last2.items():
        if errs and errs[0] and _GONE.search(errs[0]):
            d = out.setdefault(sid, {"errors": Counter()})
            key = (
                "gone_twice"
                if len(errs) >= DEAD_AFTER and all(e and _GONE.search(e) for e in errs)
                else "gone_once"
            )
            d[key] = d.get(key, 0) + 1
    for sid, d in out.items():
        d["errors"] = dict(d["errors"].most_common())
        d["on_dead_list"] = len(seeds.load_dead(sid))
    return out
