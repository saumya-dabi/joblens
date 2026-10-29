"""Stage 3 rerank: the JD Fit Engine over the top N jobs, cached per (resume hash, job id), with a Stage 2 fallback.

rerank() takes the top_n jobs by Stage 2 score and returns a FitResult for each:
- source 'llm': the engine's evidence-cited score (0-100), band, requirements and must-have cap flag. Stored in
  match_cache (stage 'rerank') as JSON that holds requirement texts, verdicts and resume line ids, never resume
  text: evidence_text is rebuilt from the caller's resume on read (same resume hash means the same lines).
- source 'fallback': the Stage 2 score and its band with no requirements, when the LLM is disabled (kill switch:
  cached reranks are not served either, as with llm_cache), every model is failing or cooling down, the job has
  no description, or the time budget ran out. Fallbacks are never cached, so a later call retries them.

LLM work runs on at most 3 threads under an overall time budget (default 90 s, so a request polling this stays
under the 120 s limit). Jobs still running when the budget ends come back as fallbacks; their threads finish in
the background but can no longer touch the connection. Worker threads share the caller's connection through a
lock.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import asdict, dataclass, field
from typing import Any

from joblens.llm import LLMClient
from joblens.match.jdfit.engine import PROMPT_VERSION, Analysis, analyse, band_for
from joblens.match.jdfit.lines import ResumeLine, resume_lines, resume_sha256

log = logging.getLogger("joblens.match.jdfit")

STAGE = "rerank"
MAX_WORKERS = 3
BUDGET_S = 90.0
DEFAULT_TOP_N = 10


@dataclass
class FitResult:
    score: int
    band: str
    requirements: list[dict[str, Any]] = field(default_factory=list)
    capped: bool = False
    source: str = "fallback"  # 'llm' | 'fallback'
    must_gaps: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    cached: bool = False
    note: str = ""  # why a fallback happened

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def fallback(stage2_score: float | None, note: str) -> FitResult:
    s = max(0, min(100, round(stage2_score or 0)))
    return FitResult(score=s, band=band_for(s), source="fallback", note=note)


class _LockedConn:
    """The subset of sqlite3.Connection that LLMClient's cache uses, serialised by a lock and closable, so worker
    threads can share the caller's connection and stragglers past the budget can't touch it."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._lock = threading.Lock()
        self._closed = False

    def execute(self, sql: str, params: Any = ()) -> list[Any]:
        with self._lock:
            if self._closed:
                raise sqlite3.ProgrammingError("rerank connection proxy closed")
            return self._conn.execute(sql, params).fetchall()

    def close(self) -> None:
        with self._lock:
            self._closed = True


# ---------------------------------------------------------------------------------------------- cache


def _to_cache(a: Analysis) -> str:
    return json.dumps(
        {
            "v": PROMPT_VERSION,
            "score": a.score,
            "band": a.band,
            "capped": a.capped,
            "must_gaps": a.must_gaps,
            "models": a.models,
            "requirements": [
                {
                    "text": r.text,
                    "must": r.must,
                    "category": r.category,
                    "verdict": r.verdict,
                    "evidence_line_id": r.evidence_line_id,
                    "reason": r.reason,
                }
                for r in a.requirements
            ],
        }
    )


def _from_cache(raw: str, lines_by_id: dict[str, ResumeLine]) -> FitResult | None:
    try:
        d = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(d, dict) or d.get("v") != PROMPT_VERSION:
        return None
    reqs = []
    for r in d.get("requirements", []):
        lid = r.get("evidence_line_id")
        ln = lines_by_id.get(lid) if lid else None
        if r.get("verdict") != "gap" and ln is None:  # never serve credit without evidence, even from cache
            return None
        reqs.append({**r, "evidence_text": ln.text if ln else None})
    return FitResult(
        score=int(d["score"]),
        band=str(d["band"]),
        requirements=reqs,
        capped=bool(d.get("capped")),
        source="llm",
        must_gaps=list(d.get("must_gaps", [])),
        models=list(d.get("models", [])),
        cached=True,
    )


def load_cached(
    conn: sqlite3.Connection, rsha: str, job_ids: list[int], lines: list[ResumeLine]
) -> dict[int, FitResult]:
    if not job_ids:
        return {}
    by_id = {ln.id: ln for ln in lines}
    q = (
        "SELECT job_id, result_json FROM match_cache WHERE resume_sha256 = ? AND stage = ?"
        f" AND job_id IN ({','.join('?' * len(job_ids))})"
    )
    out = {}
    for job_id, raw in conn.execute(q, [rsha, STAGE, *job_ids]):
        fr = _from_cache(raw, by_id)
        if fr is not None:
            out[int(job_id)] = fr
    return out


def store(conn: sqlite3.Connection | _LockedConn, rsha: str, job_id: int, a: Analysis) -> None:
    try:
        conn.execute(
            "INSERT OR REPLACE INTO match_cache(resume_sha256, job_id, stage, result_json) VALUES (?, ?, ?, ?)",
            (rsha, job_id, STAGE, _to_cache(a)),
        )
    except sqlite3.IntegrityError:  # job row gone (FK); nothing to cache against
        log.info("rerank cache skipped", extra={"job_id": job_id})


def purge_rerank_cache(conn: sqlite3.Connection, resume_sha256s: list[str]) -> int:
    """Delete cached reranks for these resume hashes (for profile deletion/retention)."""
    if not resume_sha256s:
        return 0
    q = f"DELETE FROM match_cache WHERE stage = ? AND resume_sha256 IN ({','.join('?' * len(resume_sha256s))})"
    return conn.execute(q, [STAGE, *resume_sha256s]).rowcount


# ---------------------------------------------------------------------------------------------- public


def to_fit(a: Analysis) -> FitResult:
    return FitResult(
        score=a.score,
        band=a.band,
        requirements=[r.public() for r in a.requirements],
        capped=a.capped,
        source="llm",
        must_gaps=a.must_gaps,
        models=a.models,
        cached=a.cached,
    )


def rerank(
    conn: sqlite3.Connection,
    resume_text: str,
    jobs: list[tuple[int, str, str]],
    *,
    stage2_scores: dict[int, float],
    top_n: int = DEFAULT_TOP_N,
    client: LLMClient | None = None,
    candidate_years: float | None = None,
    budget_s: float = BUDGET_S,
    max_workers: int = MAX_WORKERS,
    use_cache: bool = True,
    on_analysis: Any = None,
    on_result: Any = None,
) -> dict[int, FitResult]:
    """Rerank the top_n of `jobs` (job_id, title, description_text) by Stage 2 score. See the module docstring.

    use_cache=False bypasses both match_cache and llm_cache (evals measure uncached drift with it).
    on_analysis(job_id, Analysis) is an optional hook (evals use it to read revocation counts).
    on_result(job_id, FitResult) is called on the caller's thread as each job's result is final (LLM results after
    they are cached), so a background job can report progress."""
    start = time.monotonic()
    deadline = start + budget_s
    ranked = sorted(jobs, key=lambda j: (-float(stage2_scores.get(j[0], 0.0)), j[0]))[: max(0, top_n)]
    if client is None:
        from joblens.config import get_settings

        client = LLMClient.from_settings(get_settings())
    out: dict[int, FitResult] = {}

    def emit(jid: int, fr: FitResult) -> None:
        out[jid] = fr
        if on_result is not None:
            on_result(jid, fr)

    def emit_all(note: str) -> dict[int, FitResult]:
        for jid, _, _ in ranked:
            emit(jid, fallback(stage2_scores.get(jid), note))
        return {jid: out[jid] for jid, _, _ in ranked}

    if not client.enabled:
        return emit_all("llm disabled")
    lines = resume_lines(resume_text)
    if not lines:
        return emit_all("empty resume")
    rsha = resume_sha256(resume_text)
    if use_cache:
        for jid, fr in load_cached(conn, rsha, [jid for jid, _, _ in ranked], lines).items():
            emit(jid, fr)
    todo = [(jid, t, d) for jid, t, d in ranked if jid not in out]
    for jid, _, d in todo:
        if not (d or "").strip():
            emit(jid, fallback(stage2_scores.get(jid), "no description"))
    todo = [j for j in todo if j[0] not in out]
    if not todo:
        return {jid: out[jid] for jid, _, _ in ranked}

    shared = _LockedConn(conn)
    llm_conn = shared if use_cache else None
    ex = ThreadPoolExecutor(max_workers=max(1, min(MAX_WORKERS, max_workers)), thread_name_prefix="jdfit")
    futs = {
        ex.submit(
            analyse,
            client,
            title,
            desc,
            lines,
            conn=llm_conn,
            candidate_years=candidate_years,
            deadline=deadline,
            min_call_s=min(5.0, budget_s / 10),
        ): jid
        for jid, title, desc in todo
    }
    pending = set(futs)
    try:
        for f in as_completed(futs, timeout=max(0.0, deadline - time.monotonic())):
            pending.discard(f)
            jid = futs[f]
            try:
                a = f.result()
            except Exception as exc:  # a worker bug must not sink the whole feed
                log.warning("rerank job failed", extra={"job_id": jid, "error": type(exc).__name__})
                a = None
            if a is None:
                emit(jid, fallback(stage2_scores.get(jid), "llm unavailable"))
                continue
            if on_analysis is not None:
                on_analysis(jid, a)
            if use_cache:
                store(shared, rsha, jid, a)
            emit(jid, to_fit(a))
    except FuturesTimeout:
        pass
    for f in pending:
        emit(futs[f], fallback(stage2_scores.get(futs[f]), "time budget"))
    shared.close()
    ex.shutdown(wait=False, cancel_futures=True)
    log.info(
        "rerank done",
        extra={
            "jobs": len(ranked),
            "llm": sum(1 for r in out.values() if r.source == "llm"),
            "ms": round((time.monotonic() - start) * 1000),
        },
    )
    return {jid: out[jid] for jid, _, _ in ranked}
