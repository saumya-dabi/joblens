"""JD Fit reports (INBOX 2026-10-30 item A): the full report for one job (or a pasted JD) against one resume.

A report = the evidence map (requirements, verdicts, the cited resume line behind each credit, must-have cap) +
tailored bullets + gap talking points (joblens.match.jdfit.tailor), next to the deterministic Stage 2 match.

Lifecycle (no request waits for the LLM; the page polls, DR-013 pattern):
- create(): the web layer stores a row with the job text and the deterministic match (stage2_json). When the AI
  step is not allowed (guest trial used up, site budget spent, every model cooling, kill switch, user opt-out)
  the row is created as 'fallback' with that note and nothing else runs.
- start(): hands the row to a small bounded thread pool. The worker (1) reuses a cached Stage 3 fit for this
  (resume, job) from match_cache when there is one, else runs engine.analyse (extract + match + validate + score)
  and caches it for job reports; (2) runs tailor() on the requirements; (3) finishes as done (AI fit + AI
  tailoring), partial (AI fit, rule-based tailoring), fallback (no AI fit: 'llm unavailable') or error.
- Each status poll is a cheap read. A queued/running row older than STALE_S with no worker in this process is
  reported as an error (its worker died with a restart) and can be run again.
- On serverless hosting (JOBLENS_BACKGROUND=steps, DR-034) no thread outlives its request, so start() does nothing
  and the page's tick requests call advance(): each tick that gets the row's lease runs one step (the fit, then the
  tailoring), bounded by joblens.jobsteps.STEP_BUDGET_S. A row whose steps keep dying ends as an error after
  MAX_ATTEMPTS leases.

Storage: table fit_reports (migrations 0012, 0013). A guest report is owned by its session (the 24 h guest purge and
delete-my-data remove it with the session; purge_old drops guest reports after KEEP_DAYS). A report made while
signed in carries user_id (DR-020): every device of the user sees it (owns, latest_for_job) and it survives sign-out
(session_id becomes NULL). A report made from a profile (resume_source 'profile', profile_id set; the /demo profile
too) cites lines ([L4]) of that profile's resume, so it is deleted with the profile (profile_id ON DELETE CASCADE,
R12): when a new upload replaces the profile (a re-upload on any of the user's devices, or a guest's upload brought
in at sign-in: profile.store.drop_owned_profiles), and by delete-my-data or the 24 h guest purge. A report made with
the fictional sample resume (resume_source 'sample', profile_id NULL) is tied to no profile: a signed-in user's is
kept until their delete-my-data. Only the job description can be pasted; the resume is the profile or the sample.
The table's trigger drops the llm_cache rows the run wrote (keys recorded like rerank_jobs does).
"""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as futures_wait
from datetime import UTC, datetime, timedelta
from typing import Any

from joblens import analytics, jobsteps
from joblens.catalog.local import ensure_job
from joblens.match.jdfit.engine import CAP_MULTI_GAP, CAP_ONE_GAP, CREDIT, WEIGHT, analyse
from joblens.match.jdfit.lines import ResumeLine, resume_lines, resume_sha256
from joblens.match.jdfit.rerank import load_cached, store, to_fit
from joblens.match.jdfit.tailor import tailor
from joblens.match.rerank_jobs import _KeyRecorder
from joblens.profile.store import owned_where

log = logging.getLogger("joblens.match.jdfit.report")

MAX_WORKERS = 2
MAX_ACTIVE = 16
ANALYSE_BUDGET_S = 100.0
TAILOR_BUDGET_S = 50.0
STALE_S = 240.0
KEEP_DAYS = 7
MAX_JD_CHARS = 20_000
ACTIVE = ("queued", "running")
TS = "%Y-%m-%dT%H:%M:%SZ"
# steps mode (DR-034): leases one report may take, and fit steps that may come back empty before the fallback
MAX_ATTEMPTS = 5
FIT_TRIES = 2

OpenConn = Callable[[], tuple[sqlite3.Connection, bool]]

_executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="fit-report")
_lock = threading.Lock()
_active: dict[str, Future] = {}


class Busy(Exception):
    """Too many reports queued in this process; try again shortly."""


def _now() -> str:
    return datetime.now(UTC).strftime(TS)


def _age_s(stamp: str | None) -> float:
    try:
        return (datetime.now(UTC) - datetime.strptime(stamp or "", TS).replace(tzinfo=UTC)).total_seconds()
    except ValueError:
        return 1e9


def is_active(rid: str) -> bool:
    with _lock:
        return rid in _active


def wait_idle(timeout: float = 30.0) -> bool:
    """Block until no report runs in this process (tests). True when idle."""
    with _lock:
        futs = list(_active.values())
    if not futs:
        return True
    _, pending = futures_wait(futs, timeout=timeout)
    return not pending


# ---------------------------------------------------------------------------------------------- store


def create(
    conn: sqlite3.Connection,
    *,
    session_id: str,
    user_id: int | None = None,
    resume_source: str,
    jd_text: str,
    title: str = "",
    company: str | None = None,
    source_url: str | None = None,
    profile_id: int | None = None,
    job_id: int | None = None,
    stage2: dict[str, Any] | None = None,
    status: str = "queued",
    note: str | None = None,
) -> str:
    rid = secrets.token_urlsafe(12)
    purge_old(conn)
    ensure_job(conn, job_id)  # catalog mode: fit_reports.job_id references a local copy (DR-033)
    conn.execute(
        "INSERT INTO fit_reports(id, session_id, user_id, profile_id, job_id, resume_source, title, company,"
        " source_url, jd_text, status, note, stage2_json, created_at, finished_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            rid,
            session_id,
            user_id,
            profile_id,
            job_id,
            resume_source,
            (title or "")[:300],
            (company or None) and company[:200],
            (source_url or None) and source_url[:2048],
            (jd_text or "")[:MAX_JD_CHARS],
            status,
            note,
            json.dumps(stage2 or {}),
            _now(),
            None if status in ACTIVE else _now(),
        ),
    )
    return rid


def purge_old(conn: sqlite3.Connection, keep_days: int = KEEP_DAYS) -> int:
    """Delete guest reports older than keep_days. A signed-in user's reports (user_id set) are kept until the user
    deletes their data."""
    cutoff = (datetime.now(UTC) - timedelta(days=keep_days)).strftime(TS)
    return conn.execute(
        "DELETE FROM fit_reports WHERE created_at <= ? AND user_id IS NULL", (cutoff,)
    ).rowcount


def get(conn: sqlite3.Connection, rid: str) -> dict[str, Any] | None:
    if not rid or len(rid) > 64:
        return None
    row = conn.execute("SELECT * FROM fit_reports WHERE id = ?", (rid,)).fetchone()
    if row is None:
        return None
    out = dict(row)
    for k, default in (("stage2_json", {}), ("result_json", None)):
        try:
            out[k[:-5]] = json.loads(out[k]) if out[k] else default
        except (TypeError, ValueError):
            out[k[:-5]] = default
    if out["status"] in ACTIVE and _is_stale(out):
        out["status"], out["note"] = "error", out["note"] or "stale"
    return out


def _is_stale(row: dict[str, Any]) -> bool:
    """An active row nobody will finish. Threads: its worker died with a restart. Steps: it used up its leases
    (a report left alone is not stale: the next tick continues it)."""
    if jobsteps.steps_mode():
        return int(row.get("attempts") or 0) >= MAX_ATTEMPTS and not jobsteps.lease_live(
            row.get("lease_until")
        )
    return not is_active(row["id"]) and _age_s(row["created_at"]) >= STALE_S


def owns(conn: sqlite3.Connection, rep: dict[str, Any], session_id: str | None) -> bool:
    """True when the session owns the report (DR-020): its own session's report, or (signed in) any report of the
    session's user, whichever device made it and even after that device signed out."""
    if not session_id:
        return False
    if rep.get("session_id") == session_id:
        return True
    if rep.get("user_id") is None:
        return False  # a guest report: session ownership only
    row = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return bool(row) and row[0] is not None and row[0] == rep["user_id"]


def latest_for_job(conn: sqlite3.Connection, session_id: str, job_id: int) -> str | None:
    """The newest report for the job the session owns (a signed-in session: any of its user's)."""
    where, args = owned_where(session_id)
    row = conn.execute(
        f"SELECT id FROM fit_reports WHERE {where} AND job_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (*args, job_id),
    ).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------------------------------------------- run


def start(
    open_conn: OpenConn,
    rid: str,
    *,
    client: Any,
    resume_text: str,
    title: str,
    jd_text: str,
    job_id: int | None = None,
    candidate_years: float | None = None,
) -> None:
    """Queue the AI run for a 'queued' report row. Raises Busy when MAX_ACTIVE runs are pending here.
    In steps mode the row stays queued and the page's ticks run it (advance)."""
    if jobsteps.steps_mode():
        return
    with _lock:
        if rid in _active:
            return
        if len(_active) >= MAX_ACTIVE:
            raise Busy()
        _active[rid] = Future()  # placeholder until submitted
    try:
        fut = _executor.submit(
            _run, open_conn, rid, client, resume_text, title, jd_text, job_id, candidate_years
        )
    except BaseException:
        with _lock:
            _active.pop(rid, None)
        raise
    with _lock:
        _active[rid] = fut
    fut.add_done_callback(lambda f, r=rid: _release(r, f))


def _release(rid: str, fut: Future) -> None:
    with _lock:
        if _active.get(rid) is fut:
            _active.pop(rid, None)


def _owner(conn: sqlite3.Connection, rid: str) -> tuple[str | None, bool]:
    """The report owner's analytics id (`u_` for an account's report, else the session's `g_`, spec 5) and whether
    it runs on the fictional sample resume or the /demo profile (`is_demo`, spec 6). (None, False) while analytics is
    off or on failure."""

    def lookup() -> tuple[str | None, bool]:
        from joblens.analytics import identity
        from joblens.web.demo import is_demo_profile  # lazy: joblens.web imports this module

        row = conn.execute(
            "SELECT r.session_id, r.user_id, u.uid, r.resume_source, r.profile_id FROM fit_reports r"
            " LEFT JOIN users u ON u.id = r.user_id WHERE r.id = ?",
            (rid,),
        ).fetchone()
        if row is None:
            return None, False
        sid, owner, uid, resume_source, profile_id = row
        is_demo = resume_source == "sample" or is_demo_profile(conn, profile_id)
        if owner is not None:
            return (identity.user_id(uid) if uid else None), is_demo
        return (identity.guest_id(sid) if sid else None), is_demo

    return analytics.lazy(lookup) or (None, False)


def _run(
    open_conn: OpenConn,
    rid: str,
    client: Any,
    resume_text: str,
    title: str,
    jd_text: str,
    job_id: int | None,
    candidate_years: float | None,
) -> None:
    conn, close = open_conn()
    try:
        owner, is_demo = _owner(conn, rid)
        with analytics.bind(owner):
            t0 = time.monotonic()
            status, score, tailoring = _run_report(
                conn, rid, client, resume_text, title, jd_text, job_id, candidate_years
            )
            analytics.track(
                "fit_report_completed",
                props={
                    "status": status, "score": score, "tailoring": tailoring,
                    "seconds": round(time.monotonic() - t0, 1), "is_demo": is_demo,
                },
            )  # fmt: skip
    finally:
        if close:
            conn.close()


def _run_report(
    conn: sqlite3.Connection,
    rid: str,
    client: Any,
    resume_text: str,
    title: str,
    jd_text: str,
    job_id: int | None,
    candidate_years: float | None,
) -> tuple[str, int | None, str | None]:
    """The report itself: (status, score, tailoring source) for the completion event; never the text."""
    recorder = _KeyRecorder(conn)
    try:
        conn.execute("UPDATE fit_reports SET status = 'running', started_at = ? WHERE id = ?", (_now(), rid))
        lines = resume_lines(resume_text)
        rsha = resume_sha256(resume_text)
        fit: dict[str, Any] | None = None
        if job_id is not None and lines and getattr(client, "enabled", True):
            hit = load_cached(conn, rsha, [job_id], lines).get(job_id)
            if hit is not None:
                hit.cached = True
                fit = hit.to_dict()
        if fit is None and lines:
            a = analyse(
                client,
                title,
                jd_text,
                lines,
                conn=recorder,
                candidate_years=candidate_years,
                deadline=time.monotonic() + ANALYSE_BUDGET_S,
            )
            if a is not None:
                fit = to_fit(a).to_dict()
                if job_id is not None:
                    store(conn, rsha, job_id, a)
        if fit is None:
            _finish(
                conn, rid, "fallback", "llm unavailable" if lines else "empty resume", None, recorder.keys
            )
            return "fallback", None, None
        t = tailor(
            client,
            title,
            fit["requirements"],
            lines,
            conn=recorder,
            jd_text=jd_text,
            deadline_s=TAILOR_BUDGET_S,
        )
        result = {"fit": fit, "tailor": t.to_dict()}
        status = "done" if t.source == "llm" else "partial"
        _finish(conn, rid, status, t.note or None, result, recorder.keys)
        log.info(
            "fit report finished",
            extra={"report": rid, "score": fit["score"], "tailor": t.source, "invented": t.raw_invented},
        )
        return status, int(fit["score"]), t.source
    except Exception as exc:
        log.exception("fit report failed", extra={"report": rid})
        try:
            _finish(conn, rid, "error", type(exc).__name__, None, recorder.keys)
        except Exception:
            log.exception("fit report: could not record the error", extra={"report": rid})
        return "error", None, None


def _finish(
    conn: sqlite3.Connection, rid: str, status: str, note: str | None, result: dict | None, keys: set[str]
) -> None:
    conn.execute(
        "UPDATE fit_reports SET status = ?, note = ?, result_json = ?, llm_keys_json = ?, finished_at = ? WHERE id = ?",
        (status, note, json.dumps(result) if result else None, json.dumps(sorted(keys)), _now(), rid),
    )


# ---------------------------------------------------------------------------------------------- steps (DR-034)


def advance(
    conn: sqlite3.Connection,
    rid: str,
    *,
    client: Any,
    resume_text: str,
    candidate_years: float | None = None,
) -> bool:
    """One tick of a report in steps mode: run the next step when the lease is free. True while the report is
    still queued or running (the page keeps ticking), False once it has an end state or is gone."""
    row = conn.execute(
        "SELECT status, attempts, lease_until, title, jd_text, job_id, partial_json, created_at"
        " FROM fit_reports WHERE id = ?",
        (rid,),
    ).fetchone()
    if row is None or row["status"] not in ACTIVE:
        return False
    partial = _partial(row["partial_json"])
    if int(row["attempts"] or 0) >= MAX_ATTEMPTS:
        if jobsteps.lease_live(row["lease_until"]):
            return True  # its last step is still running
        _end_steps(conn, rid, "error", "stale", None, set(partial.get("keys") or []))
        _track_steps(conn, rid, row["created_at"], "error", None, None)
        return False
    if not jobsteps.take_lease(conn, "fit_reports", rid):
        return True  # another tick is running a step
    recorder = _KeyRecorder(conn)
    keys = set(partial.get("keys") or [])
    try:
        out = _step(conn, rid, row, partial, recorder, keys, client, resume_text, candidate_years)
    except Exception as exc:
        log.exception("fit report step failed", extra={"report": rid})
        out = ("error", type(exc).__name__, None, None)
        try:
            _end_steps(conn, rid, "error", type(exc).__name__, None, keys | recorder.keys)
        except Exception:
            log.exception("fit report: could not record the error", extra={"report": rid})
    if out is None:
        jobsteps.release(conn, "fit_reports", rid)
        return True
    status, _note, score, tailoring = out
    _track_steps(conn, rid, row["created_at"], status, score, tailoring)
    return False


def _partial(raw: str | None) -> dict[str, Any]:
    try:
        out = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        out = {}
    return out if isinstance(out, dict) else {}


def _step(
    conn: sqlite3.Connection,
    rid: str,
    row: Any,
    partial: dict[str, Any],
    recorder: _KeyRecorder,
    keys: set[str],
    client: Any,
    resume_text: str,
    candidate_years: float | None,
) -> tuple[str, str | None, int | None, str | None] | None:
    """Run the fit step, then (in a later tick unless the fit was quick) the tailoring step. None while the report
    goes on, else its end (status, note, score, tailoring source), already written."""
    t0 = time.monotonic()
    title, jd_text, job_id = row["title"] or "", row["jd_text"] or "", row["job_id"]
    conn.execute(
        "UPDATE fit_reports SET status = 'running', started_at = COALESCE(started_at, ?) WHERE id = ?",
        (_now(), rid),
    )
    lines = resume_lines(resume_text)
    fit: dict[str, Any] | None = partial.get("fit")
    if fit is None:
        if not lines:
            _end_steps(conn, rid, "fallback", "empty resume", None, keys)
            return "fallback", "empty resume", None, None
        rsha = resume_sha256(resume_text)
        if job_id is not None and getattr(client, "enabled", True):
            hit = load_cached(conn, rsha, [job_id], lines).get(job_id)
            if hit is not None:
                hit.cached = True
                fit = hit.to_dict()
        if fit is None:
            a = analyse(
                client,
                title,
                jd_text,
                lines,
                conn=recorder,
                candidate_years=candidate_years,
                deadline=t0 + jobsteps.STEP_BUDGET_S,
            )
            if a is not None:
                fit = to_fit(a).to_dict()
                if job_id is not None:
                    store(conn, rsha, job_id, a)
        keys |= recorder.keys
        if fit is None:
            tries = int(partial.get("fit_tries") or 0) + 1
            cooling = getattr(client, "all_cooling", lambda: False)()
            if tries >= FIT_TRIES or cooling or not getattr(client, "enabled", True):
                _end_steps(conn, rid, "fallback", "llm unavailable", None, keys)
                return "fallback", "llm unavailable", None, None
            # the requirements are cached by now: the next tick usually only has the match call left
            _save_partial(conn, rid, {"fit_tries": tries, "keys": sorted(keys)})
            return None
        _save_partial(conn, rid, {"fit": fit, "keys": sorted(keys)})
        if time.monotonic() - t0 > jobsteps.CONTINUE_UNDER_S:
            return None
    t = tailor(
        client,
        title,
        fit["requirements"],
        lines,
        conn=recorder,
        jd_text=jd_text,
        deadline_s=max(5.0, min(TAILOR_BUDGET_S, jobsteps.STEP_BUDGET_S - (time.monotonic() - t0))),
    )
    keys |= recorder.keys
    status = "done" if t.source == "llm" else "partial"
    _end_steps(conn, rid, status, t.note or None, {"fit": fit, "tailor": t.to_dict()}, keys)
    log.info(
        "fit report finished",
        extra={"report": rid, "score": fit["score"], "tailor": t.source, "invented": t.raw_invented},
    )
    return status, t.note or None, int(fit["score"]), t.source


def _save_partial(conn: sqlite3.Connection, rid: str, partial: dict[str, Any]) -> None:
    conn.execute("UPDATE fit_reports SET partial_json = ? WHERE id = ?", (json.dumps(partial), rid))


def _end_steps(
    conn: sqlite3.Connection, rid: str, status: str, note: str | None, result: dict | None, keys: set[str]
) -> None:
    _finish(conn, rid, status, note, result, keys)
    conn.execute("UPDATE fit_reports SET partial_json = NULL, lease_until = NULL WHERE id = ?", (rid,))


def _track_steps(
    conn: sqlite3.Connection,
    rid: str,
    created_at: str | None,
    status: str,
    score: int | None,
    tailoring: str | None,
) -> None:
    owner, is_demo = _owner(conn, rid)
    with analytics.bind(owner):
        analytics.track(
            "fit_report_completed",
            props={
                "status": status, "score": score, "tailoring": tailoring,
                "seconds": round(min(_age_s(created_at), 3600.0), 1), "is_demo": is_demo,
            },
        )  # fmt: skip


# ---------------------------------------------------------------------------------------------- view


def raw_score(requirements: list[dict[str, Any]]) -> int:
    """The score before the must-have cap (engine.score_requirements without the min())."""
    total = sum(WEIGHT["must" if r.get("must") else "nice"] for r in requirements) or 1.0
    got = sum(
        WEIGHT["must" if r.get("must") else "nice"] * CREDIT.get(str(r.get("verdict")), 0.0)
        for r in requirements
    )
    return round(100 * got / total)


def map_view(fit: dict[str, Any], lines: list[ResumeLine]) -> dict[str, Any]:
    """Evidence map context: requirements (must first, then by verdict) with ids, the resume lines they cite, and
    the other lines. Credit whose line id isn't in this resume is shown as a gap (no credit without a cited line)."""
    by_id = {ln.id: ln for ln in lines}
    order = {"gap": 0, "partial": 1, "strong": 2}
    reqs = []
    for i, r in enumerate(fit.get("requirements") or [], 1):
        r = dict(r)
        r["rid"] = f"R{i}"
        if r.get("verdict") != "gap" and r.get("evidence_line_id") not in by_id:
            r["verdict"], r["evidence_line_id"] = "gap", None  # never show credit without a citable line
        reqs.append(r)
    reqs.sort(key=lambda r: (not r.get("must"), order.get(str(r.get("verdict")), 0)))
    cited: dict[str, list[str]] = {}
    for r in reqs:
        if r.get("evidence_line_id"):
            cited.setdefault(r["evidence_line_id"], []).append(r["rid"])
    cited_lines = [{"line": ln, "reqs": cited[ln.id]} for ln in lines if ln.id in cited]
    other = [ln for ln in lines if ln.id not in cited]
    must_gaps = list(fit.get("must_gaps") or [])
    cap = (CAP_ONE_GAP if len(must_gaps) == 1 else CAP_MULTI_GAP) if must_gaps else None
    raw = raw_score(reqs)
    counts = {v: sum(1 for r in reqs if r.get("verdict") == v) for v in ("strong", "partial", "gap")}
    return {
        "reqs": reqs,
        "cited_lines": cited_lines,
        "other_lines": other,
        "cap": cap,
        "raw": raw,
        "counts": counts,
        "n_must": sum(1 for r in reqs if r.get("must")),
    }
