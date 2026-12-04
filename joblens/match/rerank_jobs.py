"""Background Stage 3 rerank jobs (DR-013): the JD Fit Engine over a profile's top N Stage 2 jobs, polled by the browser.

No request waits for the LLM. POST /api/feed/{id}/rerank calls start(), which writes a 'queued' rerank_jobs row and
hands the work to a small bounded thread pool (MAX_JOB_WORKERS jobs at a time, at most one per profile, at most
MAX_ACTIVE queued or running in the process). The job:
  1. ranks the feed with the default filters (Stage 1+2, via the API's 2-minute ranking cache when warm),
  2. takes the top N (JOBLENS_RERANK_TOP_N, default 10, max 25) and runs jdfit.rerank() on them with their Stage 2
     scores and jdfit's 90 s budget, recording each result as it completes (n_done / n_total),
  3. finishes as done (all LLM), partial (some fallbacks), fallback (no LLM result: kill switch, user opt-out,
     every model failing) or error.

Storage: LLM results live in match_cache (stage 'rerank', key = resume text hash + job id; requirement texts,
verdicts and line ids, never resume text) and are rehydrated with the evidence line text from the profile's stored
resume text on read. The rerank_jobs row keeps per-job summaries (source, score, band, note) and the llm_cache keys
the run wrote, so deleting the profile can delete those rows too (see profile.store._drop_profile_cache).
A run that finishes after its profile was deleted purges what it wrote itself.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as futures_wait
from datetime import UTC, datetime
from typing import Any

from joblens import analytics
from joblens.analytics import identity
from joblens.catalog.local import ensure_jobs
from joblens.llm import LLMClient
from joblens.match.jdfit.lines import resume_lines, resume_sha256
from joblens.match.jdfit.rerank import FitResult, fallback, load_cached, purge_rerank_cache, rerank
from joblens.profile import store
from joblens.profile.models import Preferences, Profile

log = logging.getLogger("joblens.match.rerank_jobs")

DEFAULT_TOP_N = 10
MAX_TOP_N = 25
MAX_JOB_WORKERS = 2
MAX_ACTIVE = 16
STALE_S = (
    180.0  # a queued/running row this old with no worker in this process is dead (restart) and restartable
)
ACTIVE = ("queued", "running")
# The first check after an upload is auto-started while the background AI resume read (profiles.llm_status =
# 'pending') may still be merging into the profile; the job waits for it (up to PROFILE_WAIT_S, re-reading every
# PROFILE_POLL_S) so it ranks with the merged profile and checks the top N the feed shows after the merge.
PROFILE_WAIT_S = 30.0
PROFILE_POLL_S = 0.5
TS = "%Y-%m-%dT%H:%M:%SZ"

OpenConn = Callable[[], tuple[sqlite3.Connection, bool]]
RankFn = Callable[[sqlite3.Connection, Profile, Preferences, int | None], list[Any]]

_executor = ThreadPoolExecutor(max_workers=MAX_JOB_WORKERS, thread_name_prefix="rerank-job")
_lock = threading.Lock()
_active: dict[int, Future] = {}


class Busy(Exception):
    """Too many rerank jobs queued in this process; the client should retry later."""


def top_n_setting() -> int:
    raw = os.environ.get("JOBLENS_RERANK_TOP_N", "").strip()
    try:
        n = int(raw) if raw else DEFAULT_TOP_N
    except ValueError:
        n = DEFAULT_TOP_N
    return max(1, min(MAX_TOP_N, n))


def _now() -> str:
    return datetime.now(UTC).strftime(TS)


def _age_s(stamp: str | None) -> float:
    if not stamp:
        return 1e9
    try:
        dt = datetime.strptime(stamp, TS).replace(tzinfo=UTC)
    except ValueError:
        return 1e9
    return (datetime.now(UTC) - dt).total_seconds()


def is_active(profile_id: int) -> bool:
    with _lock:
        return profile_id in _active


def wait_idle(timeout: float = 30.0) -> bool:
    """Block until no job runs in this process (tests). True when idle."""
    with _lock:
        futs = list(_active.values())
    if not futs:
        return True
    _, pending = futures_wait(futs, timeout=timeout)
    return not pending


class _KeyRecorder:
    """Passes every statement to the connection and remembers the llm_cache keys written with kind 'profile' (the
    match prompts hold resume lines), so delete-my-data can remove exactly those rows."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self.keys: set[str] = set()
        self._lock = threading.Lock()

    def execute(self, sql: str, params: Any = ()) -> sqlite3.Cursor:
        head = sql.lstrip()[:40].upper()
        if (
            head.startswith("INSERT OR REPLACE INTO LLM_CACHE")
            and len(params) >= 4
            and params[3] == "profile"
        ):
            with self._lock:
                self.keys.add(str(params[0]))
        return self._conn.execute(sql, params)


# ---------------------------------------------------------------------------------------------- start


def start(
    open_conn: OpenConn,
    profile_id: int,
    *,
    rank_fn: RankFn,
    client: LLMClient | Any,
    top_n: int | None = None,
    fallback_reason: str | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Queue a rerank for the profile unless one is already queued or running. Returns (started, status row).
    Raises Busy when MAX_ACTIVE jobs are pending in this process. The caller has done the owner check."""
    n = top_n or top_n_setting()
    with _lock:
        if profile_id in _active:
            started = False
        elif len(_active) >= MAX_ACTIVE:
            raise Busy()
        else:
            started = True
            _active[profile_id] = Future()  # placeholder until submitted
    if not started:
        conn, close = open_conn()
        try:
            return False, status_row(conn, profile_id) or {"status": "queued"}
        finally:
            if close:
                conn.close()
    try:
        conn, close = open_conn()
        try:
            row = conn.execute(
                "SELECT status, created_at FROM rerank_jobs WHERE profile_id = ?", (profile_id,)
            ).fetchone()
            if row is not None and row["status"] in ACTIVE and _age_s(row["created_at"]) < STALE_S:
                # another process runs it
                with _lock:
                    _active.pop(profile_id, None)
                return False, status_row(conn, profile_id) or {}
            prof = conn.execute(
                "SELECT resume_text_sha256 FROM profiles WHERE id = ?", (profile_id,)
            ).fetchone()
            if prof is None:
                raise LookupError("profile gone")
            conn.execute(
                "INSERT INTO rerank_jobs(profile_id, resume_text_sha256, status, top_n, created_at)"
                " VALUES (?, ?, 'queued', ?, ?) ON CONFLICT(profile_id) DO UPDATE SET"
                " resume_text_sha256 = excluded.resume_text_sha256, status = 'queued', top_n = excluded.top_n,"
                " job_ids_json = '[]', stage2_json = '{}', results_json = '{}', n_done = 0, n_total = 0,"
                " error = NULL, created_at = excluded.created_at, started_at = NULL, finished_at = NULL",
                (profile_id, prof[0], n, _now()),
            )
            snapshot = status_row(conn, profile_id) or {}
        finally:
            if close:
                conn.close()
        fut = _executor.submit(_run, open_conn, profile_id, rank_fn, client, n, fallback_reason)
        with _lock:
            _active[profile_id] = fut
        fut.add_done_callback(lambda _f, pid=profile_id: _release(pid, _f))
        return True, snapshot
    except BaseException:
        with _lock:
            _active.pop(profile_id, None)
        raise


def _release(profile_id: int, fut: Future) -> None:
    with _lock:
        if _active.get(profile_id) is fut:
            _active.pop(profile_id, None)


# ---------------------------------------------------------------------------------------------- run


def _wait_for_profile_read(conn: sqlite3.Connection, profile_id: int) -> bool:
    """Wait while the profile's AI resume read is pending (a fresh plain read each poll, no transaction held), up to
    PROFILE_WAIT_S. True when the wait saw the read pending at least once (the profile may have changed)."""
    deadline = time.monotonic() + PROFILE_WAIT_S
    waited = False
    while True:
        row = conn.execute("SELECT llm_status FROM profiles WHERE id = ?", (profile_id,)).fetchone()
        if row is None or row[0] != "pending" or time.monotonic() >= deadline:
            return waited
        waited = True
        time.sleep(PROFILE_POLL_S)


def _summary(fr: FitResult) -> dict[str, Any]:
    return {"source": fr.source, "score": fr.score, "band": fr.band, "note": fr.note, "cached": fr.cached}


def _owner(open_conn: OpenConn, profile_id: int) -> tuple[str | None, bool]:
    """The profile owner's analytics id and whether the profile is the /demo one (spec 6: `is_demo`), looked up
    before the job runs (the profile may be deleted meanwhile). (None, False) while analytics is off or on failure."""

    def lookup() -> tuple[str | None, bool]:
        from joblens.web.demo import is_demo_profile  # lazy: joblens.web imports this module

        conn, close = open_conn()
        try:
            return identity.for_profile(conn, profile_id), is_demo_profile(conn, profile_id)
        finally:
            if close:
                conn.close()

    return analytics.lazy(lookup) or (None, False)


def _run(
    open_conn: OpenConn,
    profile_id: int,
    rank_fn: RankFn,
    client: Any,
    top_n: int,
    fallback_reason: str | None = None,
) -> None:
    owner, is_demo = _owner(open_conn, profile_id)
    with analytics.bind(owner):
        t0 = time.monotonic()
        out = _run_job(open_conn, profile_id, rank_fn, client, top_n, fallback_reason)
        if out is not None:
            status, jobs, ai_scored = out
            analytics.track(
                "deep_check_completed",
                props={
                    "status": status, "jobs": jobs, "ai_scored": ai_scored,
                    "seconds": round(time.monotonic() - t0, 1), "is_demo": is_demo,
                },
            )  # fmt: skip


def _run_job(
    open_conn: OpenConn,
    profile_id: int,
    rank_fn: RankFn,
    client: Any,
    top_n: int,
    fallback_reason: str | None = None,
) -> tuple[str, int, int] | None:
    """The rerank itself: (status, jobs, AI-scored jobs), or None when the profile was gone before it started."""
    work, close_work = open_conn()
    status_conn, close_status = open_conn()
    recorder = _KeyRecorder(work)
    text_sha = None
    try:
        if _wait_for_profile_read(status_conn, profile_id):
            # rank_fn's ranking-cache key is built from the profile row the request read (pre-merge), so a cached
            # rules-only ranking would answer it; drop the profile's cached rankings so it ranks the merged profile.
            from joblens.match.api import invalidate_profile

            invalidate_profile(profile_id)
        inp = store.get_rerank_inputs(status_conn, profile_id)  # read after the wait: the merged profile_json
        if inp is None:
            return None
        text = inp["resume_text"] if inp["use_llm"] else None
        text_sha = resume_sha256(text) if text else None
        profile = Profile.model_validate(json.loads(inp["profile_json"]))
        prefs = Preferences.model_validate(json.loads(inp["preferences_json"] or "{}"))
        status_conn.execute(
            "UPDATE rerank_jobs SET status = 'running', started_at = ? WHERE profile_id = ?",
            (_now(), profile_id),
        )
        ranked = rank_fn(work, profile, prefs, inp["user_id"])[:top_n]
        stage2 = {int(r.job_id): float(r.score) for r in ranked}
        ids = list(stage2)
        status_conn.execute(
            "UPDATE rerank_jobs SET job_ids_json = ?, stage2_json = ?, n_total = ? WHERE profile_id = ?",
            (json.dumps(ids), json.dumps(stage2), len(ids), profile_id),
        )
        results: dict[int, dict[str, Any]] = {}

        def on_result(jid: int, fr: FitResult) -> None:
            results[jid] = _summary(fr)
            status_conn.execute(
                "UPDATE rerank_jobs SET results_json = ?, n_done = ? WHERE profile_id = ?",
                (json.dumps({str(k): v for k, v in results.items()}), len(results), profile_id),
            )

        if fallback_reason:
            for jid in ids:
                on_result(jid, fallback(stage2[jid], fallback_reason))
        elif text is None:
            note = "llm opted out" if not inp["use_llm"] else "no resume text"
            for jid in ids:
                on_result(jid, fallback(stage2[jid], note))
        elif ids:
            ensure_jobs(
                work, ids
            )  # catalog mode: descriptions and match_cache rows need local copies (DR-033)
            marks = ",".join("?" * len(ids))
            rows = {
                int(r[0]): (r[0], r[1] or "", r[2] or "")
                for r in work.execute(
                    f"SELECT id, title, description_text FROM jobs WHERE id IN ({marks})", ids
                )
            }
            jobs = [rows[j] for j in ids if j in rows]
            for jid in ids:
                if jid not in rows:
                    on_result(jid, fallback(stage2[jid], "job gone"))
            rerank(
                recorder,  # type: ignore[arg-type]  # duck-typed connection that records llm_cache keys
                text,
                jobs,
                stage2_scores=stage2,
                top_n=len(jobs),
                client=client,
                candidate_years=profile.total_years,
                on_result=on_result,
            )
        n_llm = sum(1 for v in results.values() if v["source"] == "llm")
        status = "done" if n_llm == len(results) else ("fallback" if n_llm == 0 else "partial")
        _finish(status_conn, profile_id, status, recorder.keys, None)
        log.info(
            "rerank job finished",
            extra={"profile_id": profile_id, "status": status, "jobs": len(results), "llm": n_llm},
        )
        return status, len(results), n_llm
    except Exception as exc:
        log.exception("rerank job failed", extra={"profile_id": profile_id})
        try:
            _finish(status_conn, profile_id, "error", recorder.keys, type(exc).__name__)
        except Exception:
            log.exception("rerank job: could not record the error", extra={"profile_id": profile_id})
        return "error", 0, 0
    finally:
        try:
            _cleanup_if_deleted(status_conn, profile_id, text_sha, recorder.keys)
        finally:
            if close_work:
                work.close()
            if close_status:
                status_conn.close()


def _finish(
    conn: sqlite3.Connection, profile_id: int, status: str, keys: set[str], error: str | None
) -> None:
    row = conn.execute("SELECT llm_keys_json FROM rerank_jobs WHERE profile_id = ?", (profile_id,)).fetchone()
    if row is None:
        return
    all_keys = sorted(set(json.loads(row[0] or "[]")) | keys)
    conn.execute(
        "UPDATE rerank_jobs SET status = ?, finished_at = ?, llm_keys_json = ?, error = ? WHERE profile_id = ?",
        (status, _now(), json.dumps(all_keys), error, profile_id),
    )


def _cleanup_if_deleted(
    conn: sqlite3.Connection, profile_id: int, text_sha: str | None, keys: set[str]
) -> None:
    """The profile was deleted (delete-my-data, re-upload, purge) while the job ran: drop what the job wrote."""
    if conn.execute("SELECT 1 FROM profiles WHERE id = ?", (profile_id,)).fetchone():
        return
    conn.execute("DELETE FROM rerank_jobs WHERE profile_id = ?", (profile_id,))
    for key in keys:
        conn.execute("DELETE FROM llm_cache WHERE key = ? AND kind = 'profile'", (key,))
    if (
        text_sha
        and not conn.execute(
            "SELECT 1 FROM profiles WHERE resume_text_sha256 = ? LIMIT 1", (text_sha,)
        ).fetchone()
    ):
        purge_rerank_cache(conn, [text_sha])
    log.info("rerank job: profile deleted meanwhile; cleaned up", extra={"profile_id": profile_id})


# ---------------------------------------------------------------------------------------------- read


def status_row(conn: sqlite3.Connection, profile_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT status, top_n, n_done, n_total, error, created_at, started_at, finished_at FROM rerank_jobs"
        " WHERE profile_id = ?",
        (profile_id,),
    ).fetchone()
    if row is None:
        return None
    out = dict(row)
    if out["status"] in ACTIVE and not is_active(profile_id) and _age_s(out["created_at"]) >= STALE_S:
        out["status"] = "error"  # its worker died with a previous process; POST restarts it
        out["error"] = out["error"] or "stale"
    return out


def fits_for(
    conn: sqlite3.Connection, profile_id: int, resume_text: str | None, *, llm_enabled: bool
) -> tuple[dict[str, Any] | None, dict[int, dict[str, Any]], list[int], dict[str, float]]:
    """(status, job id -> FitResult dict, top-N job ids in Stage 2 order, Stage 2 scores) for the profile's latest
    rerank. LLM results come from match_cache with evidence text rebuilt from the resume; with the kill switch on
    they are not served (Stage 2 fallback, as in jdfit.rerank)."""
    st = status_row(conn, profile_id)
    if st is None:
        return None, {}, [], {}
    row = conn.execute(
        "SELECT job_ids_json, stage2_json, results_json FROM rerank_jobs WHERE profile_id = ?", (profile_id,)
    ).fetchone()
    ids = [int(j) for j in json.loads(row["job_ids_json"] or "[]")]
    stage2 = {str(k): float(v) for k, v in json.loads(row["stage2_json"] or "{}").items()}
    results = {int(k): v for k, v in json.loads(row["results_json"] or "{}").items()}
    llm_ids = [j for j, v in results.items() if v.get("source") == "llm"]
    is_sample = False
    if resume_text:
        try:
            from joblens.profile import api as profile_api
            from joblens.web import demo as web_demo

            s = web_demo.sample(profile_api._as_of())
            is_sample = resume_sha256(resume_text) == resume_sha256(s.text)
        except Exception:
            pass
    cached: dict[int, FitResult] = {}
    if llm_ids and resume_text and (llm_enabled or is_sample):
        cached = load_cached(conn, resume_sha256(resume_text), llm_ids, resume_lines(resume_text))
    fits: dict[int, dict[str, Any]] = {}
    for jid, v in results.items():
        if v.get("source") == "llm":
            fr = cached.get(jid)
            if fr is None:
                fr = fallback(
                    stage2.get(str(jid)),
                    "llm disabled" if not (llm_enabled or is_sample) else "cache missing",
                )
            else:
                fr.cached = bool(v.get("cached"))
        else:
            fr = FitResult(
                score=int(v.get("score", 0)),
                band=str(v.get("band", "")),
                source="fallback",
                note=v.get("note", ""),
            )
        fits[jid] = fr.to_dict()
    return st, fits, ids, stage2


def poll_hint_ms(status: str | None) -> int | None:
    return 2000 if status in ACTIVE else None
