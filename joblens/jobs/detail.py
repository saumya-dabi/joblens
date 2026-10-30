"""Job detail (P5, flow F2). CONTRACT used by the job page and GET /api/jobs/{id}:

    job_detail(conn, job_id, *, profile_id=None, owner=None, llm_enabled=None, now=None) -> dict | None

None when the job doesn't exist, or is a private job the owner can't see (userjobs.store.can_view_job: a signed-in
user's private rows, or a guest session's rows with the sentinel owner_user_id 0 and owner_session_id).
The dict has:
- the job fields: id, title, company_name, location_raw, city, region, country_code, workplace, employment_type,
  seniority, salary_min, salary_max, salary_currency, salary_period, posted_at, first_seen_at, closed_at,
  applicant_count, apply_url (apply_url, else the canonical URL), description_text, private (bool);
- age_days (from posted_at, else first_seen_at), visible (open and fresh within 45 days, like the feed);
- sources: [{source_id, source_url, gone}] every source badge, live ones first;
- saved: the owner's tracker status for this job, or None;
- yours: {via, platform, added_at} when the owner brought this job in (P6: Gmail alert, extension, pasted link);
- profile_id: the given profile id when the owner owns it, else None (the API answers 404 then);
- score: for an owned profile, the Stage 2 score computed exactly like the feed does (score.score_job with the
  title cosines from the vector index): {score, components, weights, evidence, filtered_out}, where filtered_out
  lists the hard filters the job fails for this profile (e.g. "closed", "stale", "country"); else None;
- fit: the cached Stage 3 FitResult dict (DR-013) from the profile's latest rerank, or from match_cache for this
  resume text, rehydrated with the evidence lines; None when there is none;
- rerank: the profile's rerank status ("none" when it never ran), or None without a profile.

Nothing here calls the LLM; the query vectors come from the feed's per-text cache (computed on the first feed call).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime
from typing import Any

import numpy as np

from joblens.config import get_settings
from joblens.ingest.freshness import VISIBLE_DAYS
from joblens.match import embed as embed_mod
from joblens.match import feed as feed_mod
from joblens.match import rerank_jobs
from joblens.match.embed import norm_title
from joblens.match.jdfit.lines import resume_lines, resume_sha256
from joblens.match.jdfit.rerank import load_cached
from joblens.match.retrieve import violations
from joblens.match.score import WEIGHTS, build_context, parse_ts, score_job, target_titles
from joblens.profile.models import Preferences, Profile
from joblens.tracker.store import Owner, saved_status_map
from joblens.userjobs.store import can_view_job

log = logging.getLogger("joblens.jobs")

JOB_COLS = (
    "id, title, company_name, location_raw, city, region, country_code, workplace, employment_type, seniority,"
    " salary_min, salary_max, salary_currency, salary_period, description_text, apply_url, canonical_url,"
    " posted_at, first_seen_at, closed_at, applicant_count, owner_user_id"
)


def _title_sims(job_id: int, profile: Profile, prefs: Preferences) -> tuple[float | None, list[float] | None]:
    """(max title cosine over the target titles, per-target cosines aligned with target_titles()) as in
    feed.rank_all; (None, None) when the job has no title vector or the index/embedder is unavailable."""
    try:
        index = feed_mod.get_index()
        if not index.n_jobs or index.positions(np.asarray([job_id], dtype=np.int64))[0] < 0:
            return None, None
        tq = feed_mod.title_query_texts(profile, prefs)
        if not tq:
            return None, None
        title_q = feed_mod.VEC_CACHE.get_many(tq, embed_mod.get_query_embedder())
        m = index.title_sims_for(np.asarray([job_id], dtype=np.int64), title_q)[0]
    except Exception:  # a missing model or index degrades to token overlap, like an un-embedded job
        log.exception("job detail title similarity failed", extra={"job_id": job_id})
        return None, None
    if np.isnan(m).all():
        return None, None
    best = float(np.nanmax(m))
    col = {t: i for i, t in enumerate(tq)}
    cols = [col.get(norm_title(t), -1) for t in target_titles(profile, prefs)]
    per_target = None
    if any(i >= 0 for i in cols):
        per_target = [float(m[i]) if i >= 0 else float("nan") for i in cols]
    return best, per_target


def _body_sim(job_id: int, profile: Profile, prefs: Preferences) -> float | None:
    """The resume-to-description cosine feed.rank_all scores with; None without a body vector or index."""
    try:
        index = feed_mod.get_index()
        if not index.n_jobs:
            return None
        q = feed_mod.VEC_CACHE.get_many(
            [feed_mod.profile_query_text(profile, prefs)], embed_mod.get_query_embedder()
        )[0]
        return feed_mod.body_sims(index, [job_id], q).get(job_id)
    except Exception:  # like a job without a body vector
        log.exception("job detail body similarity failed", extra={"job_id": job_id})
        return None


def score_for_profile(
    job: dict[str, Any],
    profile: Profile,
    prefs: Preferences,
    *,
    user_id: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The Stage 2 breakdown of one job row for one profile (the same inputs feed.rank_all uses)."""
    now = now or datetime.now(UTC)
    title_sim, per_target = _title_sims(int(job["id"]), profile, prefs)
    ctx = build_context(profile, prefs, now)
    body_sim = _body_sim(int(job["id"]), profile, prefs)
    score, comps, ev = score_job(job, ctx, title_sim=title_sim, target_sims=per_target, body_sim=body_sim)
    return {
        "score": score,
        "components": comps,
        "weights": dict(WEIGHTS),
        "evidence": ev,
        # "owner" never applies here: job_detail only reaches this for jobs the viewer may see
        "filtered_out": [v for v in violations(job, prefs, user_id=user_id, now=now) if v != "owner"],
    }


def _owned_profile(conn: sqlite3.Connection, profile_id: int, owner: Owner | None) -> sqlite3.Row | None:
    if owner is None:
        return None
    row = conn.execute(
        "SELECT id, session_id, user_id, profile_json, preferences_json, resume_text, use_llm FROM profiles"
        " WHERE id = ?",
        (profile_id,),
    ).fetchone()
    if row is None:
        return None
    if owner.session_id and row["session_id"] == owner.session_id:
        return row
    if owner.user_id is not None and row["user_id"] == owner.user_id:
        return row
    return None


def _fit(
    conn: sqlite3.Connection, profile_id: int, job_id: int, resume_text: str | None, llm_enabled: bool
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """(FitResult dict or None, rerank status brief)."""
    st, fits, _, _ = rerank_jobs.fits_for(conn, profile_id, resume_text, llm_enabled=llm_enabled)
    brief: dict[str, Any] = (
        {"status": "none"}
        if st is None
        else {"status": st["status"], "n_done": st["n_done"], "n_total": st["n_total"]}
    )
    fit = fits.get(job_id)
    if fit is None and resume_text and llm_enabled:
        # not in the latest top N, but this resume text was reranked against the job before
        cached = load_cached(conn, resume_sha256(resume_text), [job_id], resume_lines(resume_text))
        if job_id in cached:
            fr = cached[job_id]
            fr.cached = True
            fit = fr.to_dict()
    return fit, brief


def _sources(conn: sqlite3.Connection, job_id: int) -> list[dict[str, Any]]:
    """One badge per (source, url), live ones first; a badge is gone only when every listing behind it is gone
    (a board can list the same posting under several external ids)."""
    badges: dict[tuple[str, str | None], dict[str, Any]] = {}
    for sid, url, gone_at in conn.execute(
        "SELECT source_id, source_url, gone_at FROM job_sources WHERE job_id = ?"
        " ORDER BY gone_at IS NOT NULL, first_seen_at, source_id",
        (job_id,),
    ):
        b = badges.setdefault((sid, url), {"source_id": sid, "source_url": url, "gone": True})
        b["gone"] = b["gone"] and gone_at is not None
    return sorted(badges.values(), key=lambda b: b["gone"])


def _yours(conn: sqlite3.Connection, job_id: int, owner: Owner | None) -> dict[str, Any] | None:
    """How this owner brought the job in (the first link), or None."""
    if owner is None:
        return None
    if owner.user_id is not None:
        where, args = "user_id = ?", (owner.user_id,)
    elif owner.session_id:
        where, args = "session_id = ? AND user_id IS NULL", (owner.session_id,)
    else:
        return None
    row = conn.execute(
        f"SELECT via, platform, added_at FROM user_jobs WHERE {where} AND job_id = ? ORDER BY added_at, id LIMIT 1",
        (*args, job_id),
    ).fetchone()
    return {"via": row[0], "platform": row[1], "added_at": row[2]} if row else None


def _age_days(job: dict[str, Any], now: datetime) -> float | None:
    dt = parse_ts(job.get("posted_at") or job.get("first_seen_at"))
    if dt is None:
        return None
    return round(max(0.0, (now - dt).total_seconds() / 86400), 1)


def job_detail(
    conn: sqlite3.Connection,
    job_id: int,
    *,
    profile_id: int | None = None,
    owner: Owner | None = None,
    llm_enabled: bool | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    now = now or datetime.now(UTC)
    row = conn.execute(f"SELECT {JOB_COLS} FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        return None
    job = dict(row)
    owner_uid = job.get("owner_user_id")
    if owner_uid is not None and not can_view_job(
        conn, job_id, owner.session_id if owner else None, owner.user_id if owner else None
    ):
        return None
    age = _age_days(job, now)
    out: dict[str, Any] = {k: job[k] for k in job if k not in ("canonical_url", "owner_user_id")}
    out["apply_url"] = job.get("apply_url") or job.get("canonical_url")
    out["private"] = owner_uid is not None
    out["age_days"] = age
    out["visible"] = job.get("closed_at") is None and age is not None and age <= VISIBLE_DAYS
    out["sources"] = _sources(conn, job_id)
    out["saved"] = saved_status_map(conn, owner, [job_id]).get(job_id) if owner else None
    out["yours"] = _yours(conn, job_id, owner)
    out["profile_id"] = None
    out["score"] = None
    out["fit"] = None
    out["rerank"] = None
    if profile_id is None:
        return out
    prow = _owned_profile(conn, profile_id, owner)
    if prow is None:
        return out
    out["profile_id"] = profile_id
    profile = Profile.model_validate(json.loads(prow["profile_json"]))
    prefs = Preferences.model_validate(json.loads(prow["preferences_json"] or "{}"))
    sc = score_for_profile(job, profile, prefs, user_id=owner.user_id if owner else None, now=now)
    out["score"] = sc
    if llm_enabled is None:
        llm_enabled = bool(get_settings().llm_enabled)
    text = prow["resume_text"] if prow["use_llm"] else None
    out["fit"], out["rerank"] = _fit(conn, profile_id, job_id, text, llm_enabled)
    return out
