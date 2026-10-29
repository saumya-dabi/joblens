"""The ranked feed (P4 stages 1+2). CONTRACT used by the web app, alerts and evals:

    rank(conn, profile, prefs, *, limit=50, user_id=None, now=None) -> list[RankedJob]   (score desc)
    profile_query_text(profile, prefs) -> str                                           (the query embedding text)

Pipeline: query vectors (cached per text sha) -> Stage 1 retrieve (hard filters, BM25 top 300, dense top 300,
local dense top 100, RRF) -> fetch the candidates' current rows, re-check the hard filters row by row -> Stage 2
score -> sort -> diversify:

- collapse: postings of the same company with the same normalized title (the same job advertised in several
  cities) become ONE entry, the best-scoring one; the others are listed in `evidence["also_ids"]` and
  `evidence["also_locations"]`;
- per-company cap: at most MAX_PER_COMPANY (2) entries of one company in any window of DIVERSITY_WINDOW (10)
  consecutive results. An entry that would break the cap moves down to the first position where it fits, so the
  list is score-descending except for those moves.
"""

from __future__ import annotations

import hashlib
import re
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
from joblens.match.score import (
    AU_STATES,
    CA_PROVINCES,
    US_STATES,
    build_context,
    score_job,
    target_titles,
)
from joblens.match.vectors import VectorIndex, get_index
from joblens.profile.models import Preferences, Profile

MAX_PER_COMPANY = 2
DIVERSITY_WINDOW = 10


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


_CO_SUFFIX = re.compile(r"[,.]?\s+(inc|llc|ltd|limited|gmbh|corp|corporation|co|plc|ag|sa|bv|careers)\.?$")


def company_key(name: str | None) -> str:
    k = re.sub(r"\s+", " ", (name or "").strip().lower())
    return _CO_SUFFIX.sub("", k).strip()


_REGION_CODES = [(c, n.lower()) for t in (US_STATES, CA_PROVINCES, AU_STATES) for c, n in t.items()]
_PAREN = re.compile(r"\([^)]*\)")
_WORD = re.compile(r"[a-z0-9+#]+")


def posting_key(company: str | None, title: str | None, location: str | None) -> tuple[str, str] | None:
    """Same company + the same title once parenthesised codes ("(RN)", "(m/w/d)") and the job's own location
    words ("Financial Controller - Waukesha, WI") are removed: the same job advertised in several places."""
    co = company_key(company)
    low_loc = (location or "").lower()
    loc = set(_WORD.findall(low_loc))
    loc |= {code.lower() for code, name in _REGION_CODES if name in low_loc}  # "Wisconsin" -> "wi"
    words = [w for w in _WORD.findall(_PAREN.sub(" ", norm_title(title or ""))) if w not in loc]
    return (co, " ".join(words)) if co and words else None


def diversify(
    items: list[RankedJob], *, per_company: int = MAX_PER_COMPANY, window: int = DIVERSITY_WINDOW
) -> list[RankedJob]:
    """Collapse same-company same-title postings into the best-scoring one (others -> evidence also_ids /
    also_locations), then cap each company at `per_company` entries in any `window` consecutive results.
    `items` must be sorted best first; the relative order of everything else is kept."""
    groups: dict[tuple[str, str], RankedJob] = {}
    collapsed: list[RankedJob] = []
    for r in items:
        key = posting_key(r.company_name, r.title, r.location)
        head = groups.get(key) if key else None
        if head is None:
            if key:
                groups[key] = r
            collapsed.append(r)
            continue
        head.evidence.setdefault("also_ids", []).append(r.job_id)
        locs = head.evidence.setdefault("also_locations", [])
        if r.location and r.location != head.location and r.location not in locs:
            locs.append(r.location)
    if per_company <= 0 or window <= 1:
        return collapsed
    out: list[RankedJob] = []
    pending = collapsed
    while pending:
        recent: dict[str, int] = {}
        for r in out[-(window - 1) :]:
            co = company_key(r.company_name)
            if co:
                recent[co] = recent.get(co, 0) + 1
        pick = 0
        for i, r in enumerate(pending):
            co = company_key(r.company_name)
            if not co or recent.get(co, 0) < per_company:
                pick = i
                break
        out.append(pending.pop(pick))
    return out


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
    diversity: bool = True,
) -> list[RankedJob]:
    """Every scored candidate (usually 300-600), best first, diversified (see the module docstring; pass
    diversity=False for the plain score order). rank() slices this."""
    timing = timing if timing is not None else {}
    now = now or datetime.now(UTC)
    t0 = time.perf_counter()
    index = index if index is not None else get_index()
    title_q = body_q = None
    tq: list[str] = []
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
    # per-target title cosines for the candidates, so each target title can carry its own (recency) weight
    per_target: dict[int, list[float]] = {}
    if title_q is not None and cands:
        col = {t: i for i, t in enumerate(tq)}
        cols = [col.get(norm_title(t), -1) for t in target_titles(profile, prefs)]
        if any(i >= 0 for i in cols):
            ids = [c.job_id for c in cands]
            m = index.title_sims_for(np.asarray(ids, dtype=np.int64), title_q)
            for j, jid in enumerate(ids):
                if not np.isnan(m[j, 0]):
                    per_target[jid] = [float(m[j, i]) if i >= 0 else float("nan") for i in cols]
    out: list[RankedJob] = []
    dropped = 0
    for c in cands:
        job = rows.get(c.job_id)
        if job is None or violations(job, prefs, user_id=user_id, now=now, options=options):
            dropped += 1
            continue
        score, comps, ev = score_job(job, ctx, title_sim=c.title_sim, target_sims=per_target.get(c.job_id))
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
    n_scored = len(out)
    if diversity:
        out = diversify(out)
    timing["collapsed"] = n_scored - len(out)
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
    """Stages 1+2: the top `limit` jobs for this profile and preferences, best first (see module docstring)."""
    return rank_all(conn, profile, prefs, user_id=user_id, now=now)[: max(0, limit)]
