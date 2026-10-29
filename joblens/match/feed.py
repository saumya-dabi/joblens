"""The ranked feed (P4 stages 1+2). CONTRACT used by the web app, alerts and evals:

    rank(conn, profile, prefs, *, limit=50, user_id=None, now=None) -> list[RankedJob]   (score desc)
    profile_query_text(profile, prefs) -> str                                           (the query embedding text)

Pipeline: query vectors (cached per text sha) -> Stage 1 retrieve (hard filters, BM25 top 300, dense top 300,
RRF) -> fetch the candidates' current rows, re-check the hard filters row by row -> Stage 2 score -> sort.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np

from joblens.match import embed as embed_mod
from joblens.match.embed import Embedder, norm_title
from joblens.match.retrieve import FeedOptions, fetch_jobs, retrieve, violations
from joblens.match.score import build_context, score_job, target_titles
from joblens.match.vectors import VectorIndex, get_index
from joblens.profile.models import Preferences, Profile


@dataclass
class RankedJob:
    job_id: int
    score: float  # 0-100
    components: dict[str, float]
    evidence: dict
    title: str
    company_name: str
    location: str
    posted_at: str | None
    url: str | None
    retrieval: dict = field(default_factory=dict)  # bm25_rank, dense_rank, rrf

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def profile_query_text(profile: Profile, prefs: Preferences) -> str:
    """The resume/query text embedded for the body similarity: target roles first, then titles, skills, summary."""
    parts: list[str] = []
    targets = target_titles(profile, prefs)
    if targets:
        parts.append("; ".join(targets) + ".")
    other = [t for t in profile.titles[:4] if t not in targets]
    if other:
        parts.append("Experience as " + "; ".join(other) + ".")
    if profile.skills:
        parts.append("Skills: " + ", ".join(profile.skills[:20]) + ".")
    inds = list(prefs.industries) or list(profile.industries)
    if inds:
        parts.append("Industries: " + ", ".join(inds[:5]) + ".")
    if profile.summary:
        parts.append(profile.summary)
    return " ".join(parts)[:1200]


def title_query_texts(profile: Profile, prefs: Preferences) -> list[str]:
    """One query per target title (normalized like job titles); the title similarity is the max over them."""
    out = [norm_title(t) for t in target_titles(profile, prefs)]
    out = [t for t in dict.fromkeys(out) if t]
    return out or ([profile_query_text(profile, prefs)] if profile.skills or profile.summary else [])


class _VecCache:
    """LRU of query vectors keyed by sha256 of the text (resume text sha -> vector)."""

    def __init__(self, size: int = 512):
        self.size = size
        self._d: OrderedDict[str, np.ndarray] = OrderedDict()
        self._lock = threading.Lock()

    def get_many(self, texts: list[str], embedder: Embedder) -> np.ndarray:
        keys = [hashlib.sha256(t.encode("utf-8")).hexdigest() for t in texts]
        with self._lock:
            missing = [(k, t) for k, t in zip(keys, texts, strict=True) if k not in self._d]
        if missing:
            vecs = embedder.embed([t for _, t in missing])
            with self._lock:
                for (k, _), v in zip(missing, vecs, strict=True):
                    self._d[k] = np.asarray(v, dtype=np.float32)
                    while len(self._d) > self.size:
                        self._d.popitem(last=False)
        with self._lock:
            out = []
            for k in keys:
                self._d.move_to_end(k)
                out.append(self._d[k])
        return np.stack(out) if out else np.zeros((0, 384), dtype=np.float32)

    def clear(self) -> None:
        with self._lock:
            self._d.clear()


VEC_CACHE = _VecCache()


def _location(job: dict[str, Any]) -> str:
    if job.get("location_raw"):
        return str(job["location_raw"])
    return ", ".join(str(x) for x in (job.get("city"), job.get("region"), job.get("country_code")) if x)


def rank_all(
    conn: sqlite3.Connection,
    profile: Profile,
    prefs: Preferences,
    *,
    user_id: int | None = None,
    now: datetime | None = None,
    options: FeedOptions | None = None,
    embedder: Embedder | None = None,
    index: VectorIndex | None = None,
    timing: dict[str, Any] | None = None,
) -> list[RankedJob]:
    """Every scored candidate (usually 300-600), sorted by score desc. rank() slices this."""
    timing = timing if timing is not None else {}
    now = now or datetime.now(UTC)
    t0 = time.perf_counter()
    index = index if index is not None else get_index()
    title_q = body_q = None
    if index.n_jobs:
        emb = embedder or embed_mod.get_query_embedder()
        tq = title_query_texts(profile, prefs)
        if tq:
            title_q = VEC_CACHE.get_many(tq, emb)
            body_q = VEC_CACHE.get_many([profile_query_text(profile, prefs)], emb)[0]
    timing["embed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    cands = retrieve(
        conn,
        profile,
        prefs,
        index=index,
        title_q=title_q,
        body_q=body_q,
        user_id=user_id,
        now=now,
        options=options,
        timing=timing,
    )
    t = time.perf_counter()
    rows = fetch_jobs(conn, [c.job_id for c in cands])
    timing["fetch_ms"] = round((time.perf_counter() - t) * 1000, 1)
    t = time.perf_counter()
    ctx = build_context(profile, prefs, now)
    out: list[RankedJob] = []
    dropped = 0
    for c in cands:
        job = rows.get(c.job_id)
        if job is None or violations(job, prefs, user_id=user_id, now=now, options=options):
            dropped += 1
            continue
        score, comps, ev = score_job(job, ctx, title_sim=c.title_sim)
        out.append(
            RankedJob(
                job_id=c.job_id,
                score=score,
                components=comps,
                evidence=ev,
                title=job.get("title") or "",
                company_name=job.get("company_name") or "",
                location=_location(job),
                posted_at=job.get("posted_at") or job.get("first_seen_at"),
                url=job.get("apply_url") or job.get("canonical_url"),
                retrieval=c.retrieval(),
            )
        )
    out.sort(key=lambda r: (-r.score, -(r.retrieval.get("rrf") or 0.0), r.job_id))
    timing["score_ms"] = round((time.perf_counter() - t) * 1000, 1)
    timing["candidates"] = len(cands)
    timing["dropped_recheck"] = dropped
    timing["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    timing["index_jobs"] = index.n_jobs
    timing["index_bodies"] = index.n_bodies
    return out


def rank(
    conn: sqlite3.Connection,
    profile: Profile,
    prefs: Preferences,
    *,
    limit: int = 50,
    user_id: int | None = None,
    now: datetime | None = None,
) -> list[RankedJob]:
    """Stages 1+2: the top `limit` jobs for this profile and preferences, score desc (see module docstring)."""
    return rank_all(conn, profile, prefs, user_id=user_id, now=now)[: max(0, limit)]
