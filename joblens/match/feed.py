"""The ranked feed (P4 stages 1+2). CONTRACT used by the web app, alerts and evals:

    rank(conn, profile, prefs, *, limit=50, user_id=None, now=None) -> list[RankedJob]   (score desc)
    profile_query_text(profile, prefs) -> str                                           (the query embedding text)

Pipeline: query vectors (cached per text sha) -> Stage 1 retrieve (hard filters, BM25 top 300, dense top 300,
local dense top 100, local body top 50, RRF) -> fetch the candidates' current rows, re-check the hard filters row
by row -> Stage 2 score (with each candidate's resume-to-description cosine) -> sort -> diversify:

- collapse: postings of the same company with the same normalized title (the same job advertised in several
  cities) become ONE entry, the best-scoring one; the others are listed in `evidence["also_ids"]` and
  `evidence["also_locations"]`;
- per-company cap: at most MAX_PER_COMPANY (2) entries of one company in any window of DIVERSITY_WINDOW (10)
  consecutive results. An entry that would break the cap moves down to the first position where it fits, so the
  list is score-descending except for those moves.

Feed items carry what a card shows: workplace, seniority, employment_type, salary ({min, max, currency, period} or
None), fresh_at (posted_at, else first_seen_at), sources (live source badges [{id, url}]) and `yours`.

P6 merge, rank_feed(): the jobs the user brought in (Gmail alerts, the extension, pasted links: userjobs.store
list_user_jobs) bypass retrieval and the preference hard filters, are scored by the same Stage 2 scorer, carry
`yours` = {via, platform, added_at} and are merged into the list by score (not collapsed or capped). A brought-in
job that retrieval found anyway (a public job) just gets `yours`. Private rows are only ever scored for their
owner (owner_user_id = the user, or the guest sentinel 0 with owner_session_id = the session).

On-screen filters, filter_feed(): posting age, remote only, a level selection and source are applied to the scored
list, not to retrieval. Retrieval returns the union of capped channels (BM25 300, dense 300, local 100, local
body 50), whose size depends on how much the channels overlap, so filtering inside retrieval made a narrower filter
return MORE jobs
(e.g. 14 days: 331 vs no filter: 329 on the live index). Filtering one shared candidate pool makes every narrower
filter a subset. A level selection that widens the preference (see pool_seniority) retrieves its own pool.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from joblens.ingest.freshness import VISIBLE_DAYS
from joblens.match import embed as embed_mod
from joblens.match.embed import Embedder, norm_title
from joblens.match.retrieve import (
    FeedOptions,
    allowed_seniority,
    fetch_jobs,
    retrieve,
    violations,
    wants_internships,
)
from joblens.match.score import (
    AU_STATES,
    CA_PROVINCES,
    US_STATES,
    build_context,
    parse_ts,
    score_job,
    target_titles,
)
from joblens.match.vectors import VectorIndex, get_index
from joblens.profile.models import Preferences, Profile

MAX_PER_COMPANY = 2
DIVERSITY_WINDOW = 10
WARM_WAIT_S = 60.0  # a fresh serverless process loading its model, Postgres connection and title index
# The Source filter's "Your jobs" option: every job the user brought in (Gmail alert, extension, pasted link). Not a
# real `sources` id, so it never collides with a board (owner decision 2026-11-06, one ranked list).
YOURS_SOURCE = "yours"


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
    workplace: str | None = None
    seniority: str | None = None
    employment_type: str | None = None
    salary: dict | None = None  # {min, max, currency, period}; None when the posting states no pay
    fresh_at: str | None = None  # posted_at, else first_seen_at
    sources: list = field(default_factory=list)  # live source badges [{id, url}]
    yours: dict | None = None  # {via, platform, added_at} when the user brought this job in (P6)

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


# Seniority words at the start of a title ("senior", "sr.", "junior", "jr") and a level number at its end ("ii",
# "3"). They say nothing about the role, and the seniority component already scores the level.
_LEVEL_HEAD = re.compile(r"^(?:(?:senior|sr|junior|jr)\.?\s+)+")
_LEVEL_TAIL = re.compile(r"\s+(?:i{1,3}|iv|[1-3])$")


def role_title(title: str | None) -> str:
    """norm_title without the seniority words (see _LEVEL_HEAD/_LEVEL_TAIL): "Senior Application Support Engineer"
    -> "application support engineer". The title unchanged when nothing else would be left."""
    t = norm_title(title)
    role = _LEVEL_TAIL.sub("", _LEVEL_HEAD.sub("", t)).strip()
    return role or t


def role_query_texts(profile: Profile, prefs: Preferences) -> list[str]:
    """role_title of each target title, aligned with target_titles() (empty strings dropped by the caller).

    Stage 2 compares job titles with these, not with the full titles: with bge-small a shared "senior" lifts the
    cosine of an unrelated role ("senior full stack engineer" vs "senior application support engineer" 0.84, vs
    "application support engineer" 0.71) above a differently worded same role ("technical support engineer" 0.80
    vs 0.86), so the level was counted twice (title and seniority components)."""
    return [role_title(t) for t in target_titles(profile, prefs)]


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


def _query_vectors(
    profile: Profile, prefs: Preferences, index: VectorIndex, embedder: Embedder | None
) -> tuple[list[str], np.ndarray | None, np.ndarray | None]:
    """(title query texts, title query vectors, body query vector); vectors are None without an index."""
    if not index.n_jobs:
        return [], None, None
    tq = title_query_texts(profile, prefs)
    if not tq:
        return tq, None, None
    emb = embedder or embed_mod.get_query_embedder()
    return tq, VEC_CACHE.get_many(tq, emb), VEC_CACHE.get_many([profile_query_text(profile, prefs)], emb)[0]


def _title_sims(
    index: VectorIndex,
    ids: list[int],
    title_q: np.ndarray | None,
    tq: list[str],
    profile: Profile,
    prefs: Preferences,
    embedder: Embedder | None = None,
) -> dict[int, tuple[float, list[float] | None]]:
    """job id -> (max title cosine over the title queries, per-target cosines aligned with target_titles() or
    None) for the embedded jobs among `ids`. The per-target cosines compare the job title with the target's
    role_title (seniority words removed, see role_query_texts)."""
    out: dict[int, tuple[float, list[float] | None]] = {}
    if title_q is None or not ids:
        return out
    arr = np.asarray(ids, dtype=np.int64)
    m = index.title_sims_for(arr, title_q)
    roles = role_query_texts(profile, prefs)
    rq = [r for r in dict.fromkeys(roles) if r]
    per_m = None
    if rq and set(rq) <= {norm_title(t) for t in target_titles(profile, prefs)}:
        col = {t: i for i, t in enumerate(tq)}  # no seniority words to remove: reuse the title queries
        cols = [col.get(r, -1) for r in roles]
        per_m = m
    elif rq:
        emb = embedder or embed_mod.get_query_embedder()
        col = {t: i for i, t in enumerate(rq)}
        cols = [col.get(r, -1) for r in roles]
        per_m = index.title_sims_for(arr, VEC_CACHE.get_many(rq, emb))
    for j, jid in enumerate(ids):
        if np.isnan(m[j, 0]):
            continue
        per = None
        if per_m is not None and any(i >= 0 for i in cols):
            per = [float(per_m[j, i]) if i >= 0 else float("nan") for i in cols]
        out[jid] = (float(np.nanmax(m[j])), per)
    return out


def body_sims(index: VectorIndex, ids: list[int], body_q: np.ndarray | None) -> dict[int, float]:
    """job id -> resume-to-description cosine for the jobs among `ids` that have a body vector."""
    if body_q is None or not ids:
        return {}
    b = index.body_sims_for(np.asarray(ids, dtype=np.int64), body_q)
    return {jid: float(v) for jid, v in zip(ids, b, strict=True) if not np.isnan(v)}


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
    catalog: Any | None = None,
) -> list[RankedJob]:
    """Every scored candidate (usually 300-600), best first, diversified (see the module docstring; pass
    diversity=False for the plain score order). rank() slices this.

    `catalog` (a joblens.catalog.backend.CatalogBackend) runs stage 1 and the row fetch on the slim served catalog
    (Postgres + Turso, DR-032) instead of SQLite and the local vector index; JOBLENS_CATALOG=pg turns it on for
    every call that passes neither `catalog` nor `index`. Stage 2 is the same code either way."""
    timing = timing if timing is not None else {}
    now = now or datetime.now(UTC)
    t0 = time.perf_counter()
    if catalog is None and index is None:
        from joblens.catalog.backend import catalog_enabled, get_backend

        if catalog_enabled():
            from joblens.catalog import warm

            # a fresh process: the model, the Postgres connection and the title index load side by side, and this
            # request waits for them (catalog/warm.py); a no-op once warm
            warm.wait(WARM_WAIT_S)
            timing["warm_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            catalog = get_backend()
    if catalog is not None:
        index = catalog.request_index()
    index = index if index is not None else get_index()
    tq, title_q, body_q = _query_vectors(profile, prefs, index, embedder)
    timing["embed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    kw: dict[str, Any] = dict(
        index=index, title_q=title_q, body_q=body_q, user_id=user_id, now=now, options=options, timing=timing
    )
    cands = (
        catalog.retrieve(profile, prefs, **kw)
        if catalog is not None
        else retrieve(conn, profile, prefs, **kw)
    )
    t = time.perf_counter()
    ids = [c.job_id for c in cands]
    rows = catalog.fetch_jobs(ids) if catalog is not None else fetch_jobs(conn, ids)
    timing["fetch_ms"] = round((time.perf_counter() - t) * 1000, 1)
    t = time.perf_counter()
    ctx = build_context(profile, prefs, now)
    # per-target title cosines for the candidates, so each target title can carry its own (recency) weight
    sims = _title_sims(index, [c.job_id for c in cands], title_q, tq, profile, prefs, embedder)
    per_target = {jid: pt for jid, (_, pt) in sims.items() if pt is not None}
    out: list[RankedJob] = []
    dropped = 0
    for c in cands:
        job = rows.get(c.job_id)
        if job is None or violations(job, prefs, user_id=user_id, now=now, options=options):
            dropped += 1
            continue
        score, comps, ev = score_job(
            job, ctx, title_sim=c.title_sim, target_sims=per_target.get(c.job_id), body_sim=c.body_sim
        )
        out.append(_ranked(job, score, comps, ev, c.retrieval()))
    out.sort(key=lambda r: (-r.score, -(r.retrieval.get("rrf") or 0.0), r.job_id))
    n_scored = len(out)
    if diversity:
        out = diversify(out)
    if catalog is not None:
        catalog.attach_sources(out)
    else:
        attach_sources(conn, out)
    timing["collapsed"] = n_scored - len(out)
    timing["score_ms"] = round((time.perf_counter() - t) * 1000, 1)
    timing["candidates"] = len(cands)
    timing["dropped_recheck"] = dropped
    timing["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    timing["index_jobs"] = index.n_jobs
    timing["index_bodies"] = index.n_bodies
    return out


def _ranked(job: dict[str, Any], score: float, comps: dict, ev: dict, retrieval: dict) -> RankedJob:
    fresh = job.get("posted_at") or job.get("first_seen_at")
    has_pay = job.get("salary_min") is not None or job.get("salary_max") is not None
    return RankedJob(
        job_id=int(job["id"]),
        score=score,
        components=comps,
        evidence=ev,
        title=job.get("title") or "",
        company_name=job.get("company_name") or "",
        location=_location(job),
        posted_at=fresh,
        url=job.get("apply_url") or job.get("canonical_url"),
        retrieval=retrieval,
        workplace=job.get("workplace"),
        seniority=job.get("seniority"),
        employment_type=job.get("employment_type"),
        salary={
            "min": job.get("salary_min"),
            "max": job.get("salary_max"),
            "currency": job.get("salary_currency"),
            "period": job.get("salary_period"),
        }
        if has_pay
        else None,
        fresh_at=fresh,
    )


def attach_sources(conn: sqlite3.Connection, items: list[RankedJob]) -> None:
    """Fill each item's live source badges [{id, url}] (first seen first, one per source) with one query."""
    if not items:
        return
    by_id = {r.job_id: r for r in items}
    for r in items:
        r.sources = []
    seen: set[tuple[int, str]] = set()
    for jid, sid, url in conn.execute(
        "SELECT job_id, source_id, source_url FROM job_sources WHERE job_id IN (SELECT value FROM json_each(?))"
        " AND gone_at IS NULL ORDER BY first_seen_at, source_id",
        (json.dumps(list(by_id)),),
    ):
        if (jid, sid) in seen or jid not in by_id:
            continue
        seen.add((jid, sid))
        by_id[jid].sources.append({"id": sid, "url": url})


# ---------------------------------------------------------------------------------------------------------------
# P6: jobs the user brought in
# ---------------------------------------------------------------------------------------------------------------

_USER_JOB_SQL = (
    "SELECT id, title, company_name, location_raw, city, region, country_code, workplace, employment_type,"
    " seniority, salary_min, salary_max, salary_currency, salary_period, description_text, apply_url,"
    " canonical_url, posted_at, first_seen_at, closed_at, applicant_count, owner_user_id, owner_session_id"
    " FROM jobs WHERE id IN (SELECT value FROM json_each(?)) AND closed_at IS NULL"
)


def _visible_to(job: dict[str, Any], session_id: str | None, user_id: int | None) -> bool:
    """userjobs.store.can_view_job on an already fetched row: public, or private and this owner's."""
    owner = job.get("owner_user_id")
    if owner is None:
        return True
    if owner == 0:  # guest-owned private job (userjobs.store.GUEST_OWNER_USER_ID)
        return session_id is not None and job.get("owner_session_id") == session_id
    return user_id is not None and owner == user_id


def rank_user_jobs(
    conn: sqlite3.Connection,
    profile: Profile,
    prefs: Preferences,
    links: list[dict[str, Any]],
    *,
    session_id: str | None,
    user_id: int | None,
    now: datetime | None = None,
    embedder: Embedder | None = None,
    index: VectorIndex | None = None,
) -> list[RankedJob]:
    """Stage 2 scores for the user's brought-in jobs (`links` from userjobs.store.list_user_jobs), best first.
    No retrieval and no preference hard filters (the user chose these jobs); closed jobs and jobs this owner
    can't see are skipped. Title similarity comes from the vector index when the job is embedded, else the
    scorer's token overlap (like any un-embedded job)."""
    if not links:
        return []
    now = now or datetime.now(UTC)
    link_by_id: dict[int, dict[str, Any]] = {}
    for link in links:
        link_by_id.setdefault(int(link["job_id"]), link)
    cur = conn.execute(_USER_JOB_SQL, (json.dumps(list(link_by_id)),))
    names = [d[0] for d in cur.description]
    rows = [dict(zip(names, r, strict=True)) for r in cur.fetchall()]
    rows = [r for r in rows if _visible_to(r, session_id, user_id)]
    if not rows:
        return []
    index = index if index is not None else get_index()
    tq, title_q, body_q = _query_vectors(profile, prefs, index, embedder)
    ids = [int(r["id"]) for r in rows]
    sims = _title_sims(index, ids, title_q, tq, profile, prefs, embedder)
    bodies = body_sims(index, ids, body_q)
    ctx = build_context(profile, prefs, now)
    out: list[RankedJob] = []
    for job in rows:
        jid = int(job["id"])
        best, per_target = sims.get(jid, (None, None))
        score, comps, ev = score_job(
            job, ctx, title_sim=best, target_sims=per_target, body_sim=bodies.get(jid)
        )
        r = _ranked(job, score, comps, ev, {})
        link = link_by_id[jid]
        r.yours = {"via": link.get("via"), "platform": link.get("platform"), "added_at": link.get("added_at")}
        out.append(r)
    out.sort(key=lambda r: (-r.score, r.job_id))
    attach_sources(conn, out)
    return out


def merge_user_jobs(items: list[RankedJob], mine: list[RankedJob]) -> tuple[list[RankedJob], int]:
    """Mark brought-in jobs that are already in `items` and insert the others by score (each goes before the
    first item that scores lower, so the diversified order of `items` is kept). Returns (list, n inserted)."""
    by_id = {r.job_id: r for r in items}
    extra: list[RankedJob] = []
    for u in mine:
        hit = by_id.get(u.job_id)
        if hit is not None:
            hit.yours = u.yours
        else:
            extra.append(u)
    if not extra:
        return items, 0
    out: list[RankedJob] = []
    pending = sorted(extra, key=lambda r: (-r.score, r.job_id))
    for r in items:
        while pending and pending[0].score > r.score:
            out.append(pending.pop(0))
        out.append(r)
    out.extend(pending)
    return out, len(extra)


def rank_feed(
    conn: sqlite3.Connection,
    profile: Profile,
    prefs: Preferences,
    *,
    links: list[dict[str, Any]] | None = None,
    session_id: str | None = None,
    user_id: int | None = None,
    now: datetime | None = None,
    options: FeedOptions | None = None,
    embedder: Embedder | None = None,
    index: VectorIndex | None = None,
    timing: dict[str, Any] | None = None,
) -> list[RankedJob]:
    """The feed's candidate pool: rank_all (retrieval + hard filters + Stage 2 + diversity) merged with the
    user's brought-in jobs. `options` should only carry pool settings (pool_seniority); apply the on-screen
    filters to the result with filter_feed."""
    timing = timing if timing is not None else {}
    now = now or datetime.now(UTC)
    items = rank_all(
        conn, profile, prefs, user_id=user_id, now=now, options=options, embedder=embedder, index=index,
        timing=timing,
    )  # fmt: skip
    t = time.perf_counter()
    mine = rank_user_jobs(
        conn, profile, prefs, links or [], session_id=session_id, user_id=user_id, now=now, embedder=embedder,
        index=index,
    )  # fmt: skip
    items, added = merge_user_jobs(items, mine)
    timing["user_jobs"] = len(mine)
    timing["user_jobs_added"] = added
    timing["user_jobs_ms"] = round((time.perf_counter() - t) * 1000, 1)
    return items


# ---------------------------------------------------------------------------------------------------------------
# On-screen filters over the shared pool
# ---------------------------------------------------------------------------------------------------------------


def pool_seniority(prefs: Preferences, override: list[str] | None) -> list[str] | None:
    """The seniority list the candidate pool is retrieved with for a level selection: None (the preference) when
    the selection only narrows the preference, so it is a filter over the same pool; the selection itself when
    it widens it (other bands, or internships the preference excludes), which is a different query."""
    if not override:
        return None
    base = allowed_seniority(prefs.seniority)
    sel = allowed_seniority(override)
    widens_interns = wants_internships(
        prefs, FeedOptions(seniority=list(override))
    ) and not wants_internships(prefs)
    if not widens_interns and (base is None or (sel is not None and sel <= base)):
        return None
    return list(override)


def passes_filters(
    r: RankedJob, prefs: Preferences, options: FeedOptions | None, now: datetime | None = None
) -> bool:
    """The on-screen filters (FeedOptions) for one scored item: the same rules as retrieve.violations. The source
    `yours` (YOURS_SOURCE) keeps only the jobs this user brought in, however they came (alert, extension, link)."""
    opts = options or FeedOptions()
    if opts.max_age_days:
        fresh = parse_ts(r.fresh_at or r.posted_at)
        limit = (now or datetime.now(UTC)) - timedelta(days=min(VISIBLE_DAYS, opts.max_age_days))
        if fresh is None or fresh < limit:
            return False
    if opts.remote_only and r.workplace != "remote":
        return False
    if opts.seniority is not None:
        sen = allowed_seniority(opts.seniority)
        js = r.seniority or "unknown"
        if sen is not None and js != "unknown" and js not in sen:
            return False
        if not wants_internships(prefs, opts) and (js == "intern" or r.employment_type == "internship"):
            return False
    if opts.source == YOURS_SOURCE:
        return r.yours is not None
    return not (opts.source and opts.source not in {s.get("id") for s in r.sources})


def filter_feed(
    items: list[RankedJob],
    prefs: Preferences,
    options: FeedOptions | None,
    *,
    min_score: float = 0.0,
    now: datetime | None = None,
) -> list[RankedJob]:
    """The items passing the on-screen filters and the minimum match score, order kept. A narrower filter
    always returns a subset."""
    now = now or datetime.now(UTC)
    return [r for r in items if r.score >= min_score and passes_filters(r, prefs, options, now)]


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
