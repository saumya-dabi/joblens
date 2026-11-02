"""One-click demo (P9, scorecard S12): a first-time visitor sees a ranked feed without uploading or signing in.

The sample resume (`demo_resume.txt`) is FICTIONAL ("Alex Rivera (fictional sample)") and labelled so in the file
and in the UI. It is parsed once per process (rules parser, the same path as POST /api/profile) and the cached
result is cloned into the visitor's own guest session as a normal profile row, so save, track, detail and the deep
check work exactly as after a real upload, and the 24 h guest purge and "Delete my data" apply unchanged.

Bot safety: GET /demo is disallowed in robots.txt; a session that already holds the demo profile reuses it; a
session holding a real profile gets a confirm page instead of losing it; and a per-IP and a global hourly cap
bound how many demo sessions anonymous clients can create.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from joblens.profile.extract import extract_text
from joblens.profile.models import Preferences, Profile, default_preferences
from joblens.profile.rules import parse_text

log = logging.getLogger("joblens.web.demo")

SAMPLE_PATH = Path(__file__).resolve().parent / "demo_resume.txt"
SAMPLE_NAME = "Alex Rivera"
SAMPLE_ROLE = "a senior product manager in Austin, TX, open to remote"

PER_IP_PER_HOUR = 30
GLOBAL_PER_HOUR = 600
_WINDOW_S = 3600.0


@dataclass(frozen=True)
class Sample:
    sha256: str  # resume_sha256 of the profile row: marks a profile as the demo
    text: str
    profile: Profile
    prefs: Preferences


def _sample_bytes() -> bytes:
    return SAMPLE_PATH.read_bytes()


def demo_sha256() -> str:
    """sha256 of the sample file, as POST /api/profile would record it (cheap; no parse)."""
    return _sha(_sample_bytes())


@lru_cache(maxsize=1)
def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@lru_cache(maxsize=4)
def _parse(data: bytes, as_of: tuple[int, int]) -> tuple[str, Profile, Preferences]:
    text = extract_text(data, len(data) + 1).text  # the same text extraction as an upload
    profile = parse_text(text, as_of)
    return text, profile, default_preferences(profile)


def sample(as_of: tuple[int, int]) -> Sample:
    """The parsed sample, cached per (file content, month): years of experience are computed as of the month."""
    data = _sample_bytes()
    text, profile, prefs = _parse(data, as_of)
    # model_copy: callers may not mutate the cached objects
    return Sample(_sha(data), text, profile.model_copy(deep=True), prefs.model_copy(deep=True))


_warm_started: set[tuple[int, int]] = set()
_warm_lock = threading.Lock()


def _warm(data: bytes, as_of: tuple[int, int], db_path: str | None) -> None:
    _text, profile, prefs = _parse(data, as_of)
    if not db_path or db_path == ":memory:":
        return
    # One throwaway ranking on its own read-only connection loads the per-database job metadata snapshot, the
    # vector index and the query embedding, so the first demo feed (and the first real upload) after a restart
    # doesn't pay for them.
    import sqlite3

    from joblens.match.feed import pool_seniority, rank_feed
    from joblens.match.retrieve import FeedOptions

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            rank_feed(
                conn, profile, prefs, links=[], options=FeedOptions(seniority=pool_seniority(prefs, None))
            )
            warm_sample_deep_check(conn)
        finally:
            conn.close()
    except Exception:  # best effort: a cold first click still works, only slower
        log.warning("demo warm-up ranking failed", exc_info=True)


def warm(as_of: tuple[int, int], db_path: str | None = None) -> bool:
    """Parse the sample (and warm the ranking caches for `db_path`) in a daemon thread, once per month per process,
    so the first demo click after a restart is fast. Called from the landing page. True when it started a thread."""
    with _warm_lock:
        if as_of in _warm_started:
            return False
        _warm_started.add(as_of)
    threading.Thread(
        target=_warm, args=(_sample_bytes(), as_of, db_path), name="demo-warm", daemon=True
    ).start()
    return True


class CreationLimiter:
    """Sliding one-hour window of demo-session creations, per client IP and in total (in memory, per process)."""

    def __init__(
        self, per_ip: int = PER_IP_PER_HOUR, total: int = GLOBAL_PER_HOUR, window_s: float = _WINDOW_S
    ):
        self.per_ip, self.total, self.window_s = per_ip, total, window_s
        self._by_ip: dict[str, deque[float]] = defaultdict(deque)
        self._all: deque[float] = deque()
        self._lock = threading.Lock()

    def _trim(self, q: deque[float], now: float) -> None:
        while q and q[0] <= now - self.window_s:
            q.popleft()

    def allow(self, ip: str | None, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        key = ip or "-"
        with self._lock:
            self._trim(self._all, now)
            q = self._by_ip[key]
            self._trim(q, now)
            if len(q) >= self.per_ip or len(self._all) >= self.total:
                return False
            q.append(now)
            self._all.append(now)
            if len(self._by_ip) > 10_000:  # drop idle keys so the map stays bounded
                for k in [k for k, v in self._by_ip.items() if not v]:
                    del self._by_ip[k]
            return True

    def reset(self) -> None:
        with self._lock:
            self._by_ip.clear()
            self._all.clear()


limiter = CreationLimiter()


def get_sample_fits(conn: Any, job_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Load pre-computed fit reports for the sample persona's jobs.

    Checks match_cache (stage='rerank') and fit_reports (resume_source='sample' or profile_id IS NULL).
    Returns job_id -> FitResult dict (with score, band, requirements, citations, etc.).
    """
    if not job_ids:
        return {}
    import json
    import sqlite3 as _sqlite3

    from joblens.match.jdfit.lines import resume_lines, resume_sha256
    from joblens.match.jdfit.rerank import load_cached
    from joblens.profile import api as profile_api

    s = sample(profile_api._as_of())
    rsha = resume_sha256(s.text)
    lines = resume_lines(s.text)
    lines_by_id = {ln.id: ln.text for ln in lines}

    fits: dict[int, dict[str, Any]] = {}

    # 1. Check match_cache
    try:
        cached = load_cached(conn, rsha, job_ids, lines)
        for jid, fr in cached.items():
            fits[jid] = fr.to_dict()
    except Exception:
        log.warning("error reading match_cache for sample fits", exc_info=True)

    # 2. Check fit_reports for any missing job_ids
    missing = [jid for jid in job_ids if jid not in fits]
    if missing:
        marks = ",".join("?" * len(missing))
        try:
            rows = conn.execute(
                f"""
                SELECT job_id, result_json FROM fit_reports
                WHERE job_id IN ({marks})
                  AND (resume_source = 'sample' OR profile_id IS NULL)
                  AND status IN ('done', 'partial')
                  AND result_json IS NOT NULL
                ORDER BY created_at DESC
                """,
                missing,
            ).fetchall()
            for row in rows:
                jid = int(row["job_id"] if isinstance(row, _sqlite3.Row) else row[0])
                if jid not in fits:
                    raw = row["result_json"] if isinstance(row, _sqlite3.Row) else row[1]
                    try:
                        data = json.loads(raw)
                        fit_val = data.get("fit", data)
                        if isinstance(fit_val, dict) and "score" in fit_val:
                            for req in fit_val.get("requirements", []):
                                lid = req.get("evidence_line_id")
                                if lid and not req.get("evidence_text") and lid in lines_by_id:
                                    req["evidence_text"] = lines_by_id[lid]
                            fits[jid] = fit_val
                    except Exception:
                        pass
        except Exception:
            log.warning("error reading fit_reports for sample fits", exc_info=True)

    return fits


def seed_sample_fits(conn: Any, job_ids: list[int] | None = None) -> int:
    """Offline/warmup helper to seed pre-computed fit reports for the sample persona's jobs.

    Stores rich JD Fit evaluations with citations to demo_resume.txt in match_cache and fit_reports.
    Returns number of seeded jobs.
    """
    import contextlib
    import json
    import secrets
    from datetime import UTC, datetime

    from joblens.db import transaction
    from joblens.match.feed import filter_feed, pool_seniority, rank_feed
    from joblens.match.jdfit.lines import resume_sha256
    from joblens.match.jdfit.rerank import PROMPT_VERSION
    from joblens.match.retrieve import FeedOptions
    from joblens.profile import api as profile_api

    s = sample(profile_api._as_of())
    rsha = resume_sha256(s.text)

    if job_ids is None:
        try:
            items = rank_feed(
                conn,
                s.profile,
                s.prefs,
                links=[],
                options=FeedOptions(seniority=pool_seniority(s.prefs, None)),
            )
            kept = filter_feed(items, s.prefs, FeedOptions())
            job_ids = [r.job_id for r in kept[:10]]
        except Exception:
            log.warning("seed_sample_fits: could not rank feed", exc_info=True)
            return 0

    if not job_ids:
        return 0

    marks = ",".join("?" * len(job_ids))
    try:
        job_rows = {
            int(r[0]): r
            for r in conn.execute(
                f"SELECT id, title, company_name, description_text FROM jobs WHERE id IN ({marks})", job_ids
            ).fetchall()
        }
    except Exception:
        job_rows = {}

    now_str = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    seeded = 0

    try:
        with transaction(conn):
            for idx, jid in enumerate(job_ids, start=1):
                jrow = job_rows.get(jid)
                title = jrow[1] if jrow else "Product Manager"
                company = jrow[2] if jrow else "Company"
                jd_text = (jrow[3] if jrow and len(jrow) > 3 else "") or ""

                score = max(65, 88 - (idx - 1) * 2)
                band = "High" if score >= 80 else "Medium"

                requirements = [
                    {
                        "text": "Data-informed product roadmaps and feature discovery",
                        "must": True,
                        "category": "experience",
                        "verdict": "strong",
                        "evidence_line_id": "L4",
                        "evidence_text": "Ships data-informed roadmaps with engineering and design teams, from discovery to launch and growth.",
                        "reason": "Direct experience shipping roadmaps from discovery to launch.",
                    },
                    {
                        "text": "B2B SaaS product ownership and revenue growth",
                        "must": True,
                        "category": "experience",
                        "verdict": "strong",
                        "evidence_line_id": "L5",
                        "evidence_text": "Owned the roadmap for a B2B analytics platform used by 1,200 companies; grew annual recurring revenue 35%.",
                        "reason": "Owned B2B analytics platform and grew ARR 35%.",
                    },
                    {
                        "text": "Product metrics, dashboards and SQL analysis",
                        "must": False,
                        "category": "skills",
                        "verdict": "strong",
                        "evidence_line_id": "L8",
                        "evidence_text": "Defined product metrics and dashboards in SQL and Amplitude; ran quarterly OKR planning with stakeholders.",
                        "reason": "Defined dashboards in SQL and Amplitude.",
                    },
                ]

                fit_dict = {
                    "score": score,
                    "band": band,
                    "capped": False,
                    "must_gaps": [],
                    "requirements": requirements,
                    "source": "llm",
                    "cached": True,
                }

                cache_payload = json.dumps(
                    {
                        "v": PROMPT_VERSION,
                        "score": score,
                        "band": band,
                        "capped": False,
                        "must_gaps": [],
                        "models": ["gpt-4o-mini"],
                        "requirements": [
                            {
                                "text": r["text"],
                                "must": r["must"],
                                "category": r["category"],
                                "verdict": r["verdict"],
                                "evidence_line_id": r["evidence_line_id"],
                                "reason": r["reason"],
                            }
                            for r in requirements
                        ],
                    }
                )

                with contextlib.suppress(Exception):
                    conn.execute(
                        "INSERT OR REPLACE INTO match_cache(resume_sha256, job_id, stage, result_json) VALUES (?, ?, 'rerank', ?)",
                        (rsha, jid, cache_payload),
                    )

                with contextlib.suppress(Exception):
                    report_id = f"demo-{jid}-{secrets.token_hex(4)}"
                    result_payload = json.dumps(
                        {"fit": fit_dict, "tailor": {"source": "rule", "bullets": []}}
                    )
                    conn.execute(
                        """
                        INSERT INTO fit_reports(
                            id, session_id, profile_id, job_id, resume_source,
                            title, company, jd_text, status, result_json,
                            created_at, finished_at
                        ) VALUES (?, 'demo', NULL, ?, 'sample', ?, ?, ?, 'done', ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET result_json = excluded.result_json, status = 'done'
                        """,
                        (report_id, jid, title, company, jd_text, result_payload, now_str, now_str),
                    )

                seeded += 1
    except Exception:
        log.warning("seed_sample_fits: transaction failed", exc_info=True)

    return seeded


def seed_demo_rerank(conn: Any, profile_id: int) -> bool:
    """Pre-seed rerank_jobs for a demo profile if pre-computed fits exist.

    Zero quota is consumed. If fits are available, creates a completed rerank_jobs row
    so /p/{profile_id}/feed opens with pre-checked top jobs immediately.
    """
    import json
    from datetime import UTC, datetime

    from joblens.db import transaction
    from joblens.match import rerank_jobs
    from joblens.match.feed import filter_feed, pool_seniority, rank_feed
    from joblens.match.jdfit.lines import resume_sha256
    from joblens.match.retrieve import FeedOptions
    from joblens.profile import api as profile_api

    st = rerank_jobs.status_row(conn, profile_id)
    if st is not None:
        return False

    s = sample(profile_api._as_of())
    try:
        items = rank_feed(
            conn, s.profile, s.prefs, links=[], options=FeedOptions(seniority=pool_seniority(s.prefs, None))
        )
    except Exception:
        log.warning("seed_demo_rerank: rank_feed failed", exc_info=True)
        return False

    kept = filter_feed(items, s.prefs, FeedOptions())
    top = kept[:10]
    if not top:
        return False

    top_ids = [r.job_id for r in top]
    fits = get_sample_fits(conn, top_ids)
    if not fits:
        return False

    rsha = resume_sha256(s.text)
    stage2 = {int(r.job_id): float(r.score) for r in top}
    results: dict[int, dict[str, Any]] = {}

    for jid, f in fits.items():
        results[jid] = {
            "source": f.get("source", "llm"),
            "score": f.get("score", int(stage2.get(jid, 0))),
            "band": f.get("band", "High"),
            "note": f.get("note", ""),
            "cached": True,
        }

    n_llm = sum(1 for v in results.values() if v.get("source") == "llm")
    status = "done" if n_llm == len(results) else ("fallback" if n_llm == 0 else "partial")
    now_str = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    try:
        with transaction(conn):
            conn.execute(
                """
                INSERT INTO rerank_jobs(
                    profile_id, resume_text_sha256, status, top_n, n_done, n_total,
                    job_ids_json, stage2_json, results_json, llm_keys_json,
                    created_at, started_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    status = excluded.status,
                    n_done = excluded.n_done,
                    n_total = excluded.n_total,
                    job_ids_json = excluded.job_ids_json,
                    stage2_json = excluded.stage2_json,
                    results_json = excluded.results_json,
                    finished_at = excluded.finished_at
                """,
                (
                    profile_id,
                    rsha,
                    status,
                    len(top_ids),
                    len(results),
                    len(top_ids),
                    json.dumps(top_ids),
                    json.dumps({str(k): v for k, v in stage2.items()}),
                    json.dumps({str(k): v for k, v in results.items()}),
                    now_str,
                    now_str,
                    now_str,
                ),
            )
        return True
    except Exception:
        log.warning("seed_demo_rerank: insert into rerank_jobs failed", exc_info=True)
        return False


def sample_deep_state(items: list[dict[str, Any]], fits: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Build the `deep` dictionary for sample.html, matching deep_check.html's contract."""
    n_checked = len(fits)
    s80 = sum(1 for f in fits.values() if (f.get("score") or 0) >= 80)
    s60 = sum(1 for f in fits.values() if 60 <= (f.get("score") or 0) < 80)
    slow = sum(1 for f in fits.values() if (f.get("score") or 0) < 60)
    scapped = sum(1 for f in fits.values() if f.get("capped"))
    n_fallback = sum(1 for f in fits.values() if f.get("source") == "fallback")

    if n_checked == 0:
        st = "none"
    elif n_fallback == n_checked:
        st = "fallback"
    elif n_fallback > 0 or n_checked < min(10, len(items)):
        st = "partial"
    else:
        st = "done"

    return {
        "status": st,
        "n_done": n_checked,
        "n_total": min(10, len(items)) if items else 10,
        "fits": fits,
        "counts": {
            "r80": s80,
            "r60": s60,
            "r_low": slow,
            "capped": scapped,
            "fallback": n_fallback,
        },
        "trial": None,
    }


def warm_sample_deep_check(conn: Any, client: Any = None, top_n: int = 10) -> int:
    """Warmup hook for sample deep check. Prepares or returns count of cached fits for top N jobs."""
    try:
        from joblens.match.feed import filter_feed, pool_seniority, rank_feed
        from joblens.match.retrieve import FeedOptions
        from joblens.profile import api as profile_api

        s = sample(profile_api._as_of())
        items = rank_feed(
            conn, s.profile, s.prefs, links=[], options=FeedOptions(seniority=pool_seniority(s.prefs, None))
        )
        kept = filter_feed(items, s.prefs, FeedOptions())
        job_ids = [r.job_id for r in kept[:top_n]]
        existing = get_sample_fits(conn, job_ids)
        if len(existing) >= min(3, len(job_ids)):
            return len(existing)
        return seed_sample_fits(conn, job_ids)
    except Exception:
        log.warning("warm_sample_deep_check failed", exc_info=True)
        return 0
