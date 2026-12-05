"""JD Fit report pages (INBOX 2026-10-30 item A): 'Full fit report' for any job, and 'Check any JD' (/check).

Routes (server-rendered; POST forms work without JavaScript and pass the CSRF origin check):
  GET  /check                 paste a job description or a job link; pick the resume (your profile or the
                              fictional sample)
  POST /check                 fetch the link through the paste fetcher (SSRF-guarded, joblens.paste) when no text is
                              given, create the report, 303 -> /fit/{id}
  GET  /jobs/{job_id}/fit     start page for one job (links to the latest report this session made for it)
  POST /jobs/{job_id}/fit     create the report for that job, 303 -> /fit/{id}
  GET  /fit/{id}              the report (polls itself while the AI step runs)
  GET  /fit/{id}/status       HTMX partial, polled every 2 s (no request waits for the LLM; no SSE)

AI use (DR-016): each report the AI writes is ONE guest 'deep_check' (3 per UTC day per session and IP; signed-in
users unlimited) and obeys the site budget and model cooldowns. When the AI step isn't allowed, the report is
still created, with the deterministic match (Stage 2 score, matched skills, the resume lines that overlap the job
most) and the same note the feed's deep check shows. A visitor with no session gets a guest session on POST.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from joblens import analytics
from joblens.analytics import identity
from joblens.catalog.local import ensure_job
from joblens.llm import LLMClient
from joblens.match.jdfit import report as fit_report
from joblens.match.jdfit.lines import ResumeLine, resume_lines
from joblens.match.jdfit.tailor import select_lines
from joblens.paste.api import BUDGET_S as PASTE_BUDGET_S
from joblens.paste.api import get_fetcher, resolve_job
from joblens.paste.fetch import PasteError, SafeFetcher
from joblens.profile import api as profile_api
from joblens.profile import store as profile_store
from joblens.profile.models import Preferences, Profile
from joblens.web import demo as web_demo
from joblens.web.router import PageError, _db, _not_found, _owner, _sid, error_page, is_htmx, render

log = logging.getLogger("joblens.web.fit")

router = APIRouter(include_in_schema=False)

MIN_JD_CHARS = 80
MAX_JD_CHARS = fit_report.MAX_JD_CHARS
TRIAL_NOTE = (
    "You've used today's 3 free deep checks. Sign in (free) for unlimited, or come back tomorrow."
    " The estimate below still works."
)
NOTES = {
    "daily budget reached": "Today's free AI budget for the whole site is spent, so this report uses the estimate"
    " without AI. It resets at midnight UTC.",
    "all models in cooldown": "The free AI models are rate-limited right now, so this report uses the estimate"
    " without AI. Try again in a few minutes.",
    "llm unavailable": "The free AI models didn't answer in time, so this report uses the estimate without AI."
    " Try again in a few minutes.",
    "llm disabled": "The AI step is switched off on this server, so this report uses the estimate without AI.",
    "llm opted out": "You turned the AI step off for this upload, so this report uses the estimate without AI."
    " Upload again with it on to get the evidence map and tailored bullets.",
    "empty resume": "We couldn't read any lines from the resume, so there's nothing to cite yet.",
    "server busy": "Lots of reports are running right now, so this one uses the estimate without AI. Try again"
    " in a minute.",
}


# ------------------------------------------------------------------------------------------------ helpers


@dataclass
class ResumeChoice:
    source: str  # 'profile' | 'sample'
    profile_id: int | None
    text: str | None  # None: the profile kept no resume text (AI opt-out)
    profile: Profile
    prefs: Preferences
    use_llm: bool
    label: str


def _user_id(request: Request) -> int | None:
    from joblens.auth.store import session_user

    try:
        return session_user(_db(request), request.cookies.get(profile_api.COOKIE))
    except sqlite3.Error:
        return None


def _client_ip(request: Request) -> str | None:
    from joblens.main import client_ip

    return client_ip(request)


def _profile_row(conn: sqlite3.Connection, sid: str | None) -> sqlite3.Row | None:
    """The newest profile the session owns (a signed-in session: its user's, from any device)."""
    if not sid:
        return None
    where, args = profile_store.owned_where(sid)
    return conn.execute(
        "SELECT id, resume_sha256, profile_json, preferences_json, resume_text, use_llm FROM profiles"
        f" WHERE {where} ORDER BY id DESC LIMIT 1",
        args,
    ).fetchone()


def _sample() -> ResumeChoice:
    s = web_demo.sample(profile_api._as_of())
    return ResumeChoice(
        "sample",
        None,
        s.text,
        s.profile,
        s.prefs,
        True,
        f"the fictional sample resume ({web_demo.SAMPLE_NAME})",
    )


def _from_row(row: sqlite3.Row) -> ResumeChoice:
    profile = Profile.model_validate(json.loads(row["profile_json"]))
    prefs = Preferences.model_validate(json.loads(row["preferences_json"] or "{}"))
    demo = row["resume_sha256"] == web_demo.demo_sha256()
    label = f"the fictional sample resume ({web_demo.SAMPLE_NAME})" if demo else "your resume"
    return ResumeChoice(
        "profile", int(row["id"]), row["resume_text"], profile, prefs, bool(row["use_llm"]), label
    )


def _choose_resume(request: Request, sid: str | None, choice: str) -> ResumeChoice | None:
    if choice == "sample":
        return _sample()
    row = _profile_row(_db(request), sid)
    return _from_row(row) if row is not None else None


def _is_demo_profile(conn: sqlite3.Connection, profile_id: int | None) -> bool:
    """True when the profile is the /demo one (the fictional sample resume), so a report never calls it 'your
    resume' (QA-21, run 11)."""
    if not profile_id:
        return False
    row = conn.execute("SELECT resume_sha256 FROM profiles WHERE id = ?", (profile_id,)).fetchone()
    return bool(row) and row[0] == web_demo.demo_sha256()


def _resume_text_for(conn: sqlite3.Connection, rep: dict[str, Any]) -> str | None:
    if rep.get("resume_source") == "sample" or not rep.get("profile_id"):
        return _sample().text
    row = conn.execute("SELECT resume_text FROM profiles WHERE id = ?", (rep["profile_id"],)).fetchone()
    return row[0] if row else None


def _providers(request: Request) -> list[dict[str, str]]:
    from joblens.auth.providers import PROVIDERS, credentials

    settings = request.app.state.settings
    return [
        {"id": p.id, "name": p.name} for p in PROVIDERS.values() if credentials(settings, p.id) is not None
    ]


def _trial_info(request: Request, sid: str | None) -> dict[str, Any]:
    from joblens.trial import check_guest_trial

    if _user_id(request) is not None:
        return {"is_guest": False, "allowed": True, "remaining": None}
    allowed, remaining = check_guest_trial(_db(request), "deep_check", sid, _client_ip(request))
    return {"is_guest": True, "allowed": allowed, "remaining": remaining, "providers": _providers(request)}


def _ai_gate(request: Request, sid: str, client: LLMClient, choice: ResumeChoice) -> str | None:
    """None when the AI step may run (and, for guests, records the trial); else the fallback note."""
    from joblens.trial import check_global_budget, check_guest_trial, record_guest_trial

    conn = _db(request)
    if not getattr(client, "enabled", False):
        return "llm disabled"
    if not choice.use_llm or not choice.text:
        return "llm opted out"
    # budget and cooldown first, so a guest isn't charged a trial for an AI step that can't run
    if not check_global_budget(conn, getattr(request.app.state.settings, "llm_daily_calls", 600)):
        return "daily budget reached"
    if client.all_cooling():
        return "all models in cooldown"
    if _user_id(request) is None:
        ip = _client_ip(request)
        allowed, _ = check_guest_trial(conn, "deep_check", sid, ip)
        if not allowed:
            return "guest limit reached"
        record_guest_trial(conn, "deep_check", sid, ip)
    return None


def _stage2(
    job: dict[str, Any] | None,
    title: str,
    jd_text: str,
    choice: ResumeChoice,
    lines: list[ResumeLine],
    user_id: int | None,
) -> dict[str, Any]:
    """The deterministic match: Stage 2 score (as the feed computes it; without title/body vectors for a pasted JD,
    where they count as unknown) and the resume lines sharing the most meaningful words with the job."""
    from joblens.match.score import WEIGHTS, build_context, score_job

    sc: dict[str, Any] | None = None
    if job is not None and job.get("id"):
        try:
            from joblens.jobs.detail import score_for_profile

            sc = score_for_profile(job, choice.profile, choice.prefs, user_id=user_id)
        except Exception:  # no vector index etc.: fall back to the vector-free score below
            log.exception("fit report: stage 2 with vectors failed", extra={"job_id": job.get("id")})
    if sc is None:
        try:
            row = dict(job or {"title": title, "description_text": jd_text})
            score, comps, ev = score_job(row, build_context(choice.profile, choice.prefs))
            sc = {
                "score": score,
                "components": comps,
                "weights": dict(WEIGHTS),
                "evidence": ev,
                "filtered_out": [],
            }
        except Exception:
            log.exception("fit report: stage 2 failed")
    lead = [
        {"id": ln.id, "section": ln.section, "text": ln.text}
        for ln, _ in select_lines([], lines, jd_text=jd_text)
    ]
    return {"score": sc, "lead_lines": lead}


def _jd_bucket(n: int) -> str:
    return "<1k" if n < 1000 else "1-3k" if n < 3000 else "3-6k" if n < 6000 else "6k+"


def _create(
    request: Request,
    sid: str,
    client: LLMClient,
    choice: ResumeChoice,
    *,
    title: str,
    company: str | None,
    jd_text: str,
    source_url: str | None = None,
    job: dict[str, Any] | None = None,
    new_session: bool = False,
    input_kind: str = "text",
) -> str:
    conn = _db(request)
    lines = resume_lines(choice.text) if choice.text else []
    stage2 = _stage2(job, title, jd_text, choice, lines, _user_id(request))
    reason = _ai_gate(request, sid, client, choice)
    did = analytics.lazy(lambda: identity.for_session(conn, sid))
    request.state.analytics_is_demo = analytics.lazy(
        lambda: choice.source == "sample" or _is_demo_profile(conn, choice.profile_id), default=False
    )
    visitor = analytics.lazy(
        lambda: identity.visitor_id(_client_ip(request), request.headers.get("user-agent", ""))
    )
    analytics.track(
        "fit_check_started",
        request=request,
        distinct_id=did,
        props={
            "input": input_kind,
            # spec 6.1 names this `resume`, but B1's scrub drops that key (DENY_KEYS); see the B3 report
            "resume_source": choice.source,
            "ai": profile_api.ai_step(reason),
            "jd_chars": _jd_bucket(len(jd_text)),
            "new_session": new_session,
            "visitor_id": visitor,
        },
    )
    if reason in profile_api.LIMIT_FOR:
        analytics.track(
            "limit_reached",
            request=request,
            distinct_id=did,
            props={"limit": profile_api.LIMIT_FOR[reason], "where": "fit_check"},
        )
    common = {
        "session_id": sid,
        "user_id": _session_user_id(conn, sid),
        "resume_source": choice.source,
        "profile_id": choice.profile_id,
        "job_id": int(job["id"]) if job else None,
        "title": title,
        "company": company,
        "source_url": source_url,
        "jd_text": jd_text,
        "stage2": stage2,
    }

    def fallback_completed() -> None:
        # no worker runs for a fallback report, so this is where it ends (spec 6.1; mirrors the deep check's fallback)
        score = (stage2 or {}).get("score")
        analytics.track(
            "fit_report_completed",
            request=request,
            distinct_id=did,
            props={
                "status": "fallback",
                "score": int(score) if isinstance(score, int | float) else None,
                "tailoring": "rules",
                "seconds": 0,
                "is_demo": request.state.analytics_is_demo,
            },
        )

    if reason:
        rid = fit_report.create(conn, status="fallback", note=reason, **common)
        fallback_completed()
        return rid
    rid = fit_report.create(conn, status="queued", **common)
    try:
        fit_report.start(
            profile_api._db_opener(request),
            rid,
            client=client,
            resume_text=choice.text or "",
            title=title,
            jd_text=jd_text,
            job_id=common["job_id"],
            candidate_years=choice.profile.total_years,
        )
    except fit_report.Busy:
        conn.execute(
            "UPDATE fit_reports SET status = 'fallback', note = 'server busy', finished_at = ? WHERE id = ?",
            (fit_report._now(), rid),
        )
        fallback_completed()
    return rid


def _ensure_session(request: Request) -> tuple[str, str | None]:
    """(session id, new cookie token or None)."""
    sid = _sid(request)
    if sid is not None:
        return sid, None
    token, sid = profile_store.new_guest_session(_db(request))
    return sid, token


def _redirect(url: str, token: str | None) -> RedirectResponse:
    out = RedirectResponse(url, status_code=303)
    if token:
        profile_api._set_cookie(out, token)
    return out


def _resume_options(request: Request, sid: str | None) -> dict[str, Any]:
    row = _profile_row(_db(request), sid)
    mine = _from_row(row) if row is not None else None
    return {
        "has_profile": mine is not None,
        "profile_label": mine.label if mine else None,
        "profile_ai": bool(mine and mine.use_llm and mine.text),
        "sample_name": web_demo.SAMPLE_NAME,
    }


def _job_row(request: Request, job_id: int) -> dict[str, Any] | None:
    """The job row (all columns) when this visitor may see it (private jobs only for their owner)."""
    from joblens.jobs.detail import _sources
    from joblens.userjobs.store import can_view_job

    ensure_job(_db(request), job_id)  # catalog mode (DR-033)
    row = _db(request).execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        return None
    job = dict(row)
    if job.get("owner_user_id") is not None:
        owner = _owner(request)
        if not can_view_job(
            _db(request), job_id, owner.session_id if owner else None, owner.user_id if owner else None
        ):
            return None
    job["sources"] = _sources(_db(request), job_id)
    return job


def _session_user_id(conn: sqlite3.Connection, sid: str) -> int | None:
    """The user a session is signed in as (None for a guest): a report made while signed in belongs to the user."""
    row = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (sid,)).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def _owns(request: Request, rep: dict[str, Any]) -> bool:
    return fit_report.owns(_db(request), rep, _sid(request))


def _report_ctx(request: Request, rep: dict[str, Any]) -> dict[str, Any]:
    conn = _db(request)
    text = _resume_text_for(conn, rep)
    lines = resume_lines(text) if text else []
    result = rep.get("result") or {}
    fit = result.get("fit")
    mv = fit_report.map_view(fit, lines) if fit else None
    note = rep.get("note") or ""
    st = rep["status"]
    job = _job_row(request, rep["job_id"]) if rep.get("job_id") else None
    saved_status, saved_note = None, None
    if job:
        from joblens.tracker.store import _get, saved_status_map

        owner = _owner(request)
        if owner:
            m = saved_status_map(conn, owner, [job["id"]])
            saved_status = m.get(job["id"])
            if saved_status:
                entry = _get(conn, owner, job["id"])
                saved_note = entry.get("note") if entry else None
    sid = _sid(request)
    # RA-8: the back links open the job page scored for the report's own profile, when this session still owns it
    pid = rep.get("profile_id") if rep.get("resume_source") != "sample" else None
    if pid and not (sid and profile_store.get_profile_row(conn, int(pid), sid) is not None):
        pid = None
    return {
        "rep": rep,
        "profile_id": pid,
        "st": st,
        "active": st in fit_report.ACTIVE,
        "fit": fit,
        "mv": mv,
        "job": job,
        "saved_status": saved_status,
        "saved_note": saved_note,
        "tailoring": result.get("tailor"),
        "stage2": rep.get("stage2") or {},
        "trial_blocked": note == "guest limit reached",
        "trial_note": TRIAL_NOTE,
        "trial": _trial_info(request, sid),
        "providers": _providers(request) if note == "guest limit reached" else [],
        "fallback_note": NOTES.get(note, "") if st == "fallback" else "",
        "resume_label": (
            f"the fictional sample resume ({web_demo.SAMPLE_NAME})"
            if rep["resume_source"] == "sample" or _is_demo_profile(conn, rep.get("profile_id"))
            else "your resume"
        ),
        "next_url": f"/fit/{rep['id']}",
    }


# ------------------------------------------------------------------------------------------------ /check


def _check_form(request: Request, code: int = 200, **ctx: Any) -> HTMLResponse:
    sid = _sid(request)
    base = {
        "page": "check",
        "error": None,
        "form": {"jd_text": "", "url": "", "title": "", "company": "", "resume": ""},
        "trial": _trial_info(request, sid),
        **_resume_options(request, sid),
    }
    base.update(ctx)
    return render(request, "check.html", code, _sid=sid, **base)


@router.get("/check", response_class=HTMLResponse)
def check_page(request: Request):
    return _check_form(request)


def _text_from_url(
    request: Request, url: str, fetcher: SafeFetcher
) -> tuple[str, str, str | None, dict[str, Any] | None]:
    """(title, company, description text, indexed job row or None) for a job link, through the guarded fetcher."""
    from joblens.ingest.normalize import clean_text

    raw, method, _route = resolve_job(url, fetcher, time.monotonic() + PASTE_BUDGET_S, _db(request))
    if method == "index":
        row = (
            _db(request)
            .execute(
                "SELECT * FROM jobs WHERE canonical_url = ? AND owner_user_id IS NULL ORDER BY id LIMIT 1",
                (raw.source_url,),
            )
            .fetchone()
        )
        if row is not None:
            job = dict(row)
            return job["title"] or "", job["company_name"] or "", job.get("description_text"), job
    return raw.title or "", raw.company_name or "", clean_text(raw.description_html), None


@router.post("/check", response_class=HTMLResponse)
def check_submit(
    request: Request,
    llm: Annotated[LLMClient, Depends(profile_api.get_llm_client)],
    fetcher: Annotated[SafeFetcher, Depends(get_fetcher)],
    jd_text: Annotated[str, Form(max_length=60_000)] = "",
    url: Annotated[str, Form(max_length=2048)] = "",
    title: Annotated[str, Form(max_length=300)] = "",
    company: Annotated[str, Form(max_length=200)] = "",
    resume: Annotated[str, Form(max_length=20)] = "",
):
    form = {"jd_text": jd_text, "url": url, "title": title, "company": company, "resume": resume}
    text = re.sub(r"[ \t]+", " ", jd_text or "").strip()
    url = (url or "").strip()
    title, company = title.strip(), company.strip()
    job: dict[str, Any] | None = None

    def fail(msg: str, reason: str) -> HTMLResponse:
        analytics.track("fit_check_failed", request=request, props={"reason": reason})
        return _check_form(request, 422, error=msg, form=form)

    if not text and not url:
        return fail("Paste the job description, or a link to the job posting.", "empty")
    if text and len(text) < MIN_JD_CHARS:
        return fail(
            "That's too short to be a job description. Paste the full posting, requirements included.",
            "too_short",
        )
    if not text:
        if not re.match(r"^https?://", url, flags=re.IGNORECASE):
            return fail("The link should start with https://.", "bad_link")
        try:
            t, c, desc, job = _text_from_url(request, url, fetcher)
        except PasteError as exc:
            return fail(
                f"We couldn't read that link: {exc.detail} Paste the job description text instead.",
                "unreadable_link",
            )
        except Exception:
            log.exception("check: reading the link failed")
            return fail(
                "We couldn't read that link. Paste the job description text instead.", "unreadable_link"
            )
        text = (desc or "").strip()
        title, company = title or t, company or c
        if len(text) < MIN_JD_CHARS:
            return fail(
                "We found the posting but not its full description. Paste the description text instead.",
                "no_description",
            )
    choice = _choose_resume(request, _sid(request), resume or "profile")
    if choice is None:
        return fail("Upload your resume first, or use the fictional sample resume.", "no_resume")
    sid, token = _ensure_session(request)
    rid = _create(
        request,
        sid,
        llm,
        choice,
        title=title or "Pasted job description",
        company=company or None,
        jd_text=text[:MAX_JD_CHARS],
        source_url=url or None,
        job=job,
        new_session=token is not None,
        input_kind="link" if url and not jd_text.strip() else "text",
    )
    return _redirect(f"/fit/{rid}", token)


# ------------------------------------------------------------------------------------------------ /jobs/{id}/fit


def _job_start(
    request: Request, job: dict[str, Any], code: int = 200, error: str | None = None
) -> HTMLResponse:
    sid = _sid(request)
    latest = fit_report.latest_for_job(_db(request), sid, int(job["id"])) if sid else None
    return render(
        request,
        "fit_report.html",
        code,
        _sid=sid,
        page="fit",
        job=job,
        start=True,
        latest=latest,
        error=error,
        trial=_trial_info(request, sid),
        # RA-8: "Back to the job" keeps the profile the session owns (the one the report would read)
        profile_id=profile_store.latest_profile_id(_db(request), sid) if sid else None,
        **_resume_options(request, sid),
    )


@router.get("/jobs/{job_id}/fit", response_class=HTMLResponse)
def job_fit_page(job_id: int, request: Request):
    job = _job_row(request, job_id)
    if job is None:
        return error_page(request, _not_found("job"))
    return _job_start(request, job)


@router.post("/jobs/{job_id}/fit", response_class=HTMLResponse)
def job_fit_start(
    job_id: int,
    request: Request,
    llm: Annotated[LLMClient, Depends(profile_api.get_llm_client)],
    resume: Annotated[str, Form(max_length=20)] = "",
):
    job = _job_row(request, job_id)
    if job is None:
        return error_page(request, _not_found("job"))
    text = (job.get("description_text") or "").strip()
    if not text:
        return _job_start(
            request, job, 422, "This posting has no description to check. Read it on the original site."
        )
    choice = _choose_resume(request, _sid(request), resume or "profile")
    if choice is None:
        return _job_start(request, job, 422, "Upload your resume first, or use the fictional sample resume.")
    sid, token = _ensure_session(request)
    rid = _create(
        request,
        sid,
        llm,
        choice,
        title=job.get("title") or "",
        company=job.get("company_name"),
        jd_text=text[:MAX_JD_CHARS],
        source_url=job.get("apply_url") or job.get("canonical_url"),
        job=job,
        new_session=token is not None,
        input_kind="job",
    )
    return _redirect(f"/fit/{rid}", token)


# ------------------------------------------------------------------------------------------------ /fit/{id}


def _get_owned(request: Request, rid: str) -> dict[str, Any] | None:
    rep = fit_report.get(_db(request), rid)
    if rep is None or not _owns(request, rep):
        return None
    return rep


@router.get("/fit/{rid}", response_class=HTMLResponse)
def report_page(rid: str, request: Request):
    rep = _get_owned(request, rid)
    if rep is None:
        return error_page(
            request,
            PageError(
                404,
                "Report not found",
                "Fit reports belong to the browser that made them and are deleted with guest data after 24 hours.",
                ("/check", "Check a job description"),
            ),
        )
    return render(
        request,
        "fit_report.html",
        page="fit",
        start=False,
        **_report_ctx(request, rep),
    )


@router.post("/fit/{rid}/tick")
def report_tick(
    rid: str, request: Request, llm: Annotated[LLMClient, Depends(profile_api.get_llm_client)]
) -> Response:
    """Steps mode (DR-034): the report page posts this while the report is queued or running, and each tick that
    gets the report's lease runs one bounded step. 200 = still running, tick again; 286 = nothing (more) to do."""
    from joblens import jobsteps

    rep = _get_owned(request, rid)
    if rep is None or not jobsteps.steps_mode():
        return Response(status_code=286)
    # a report that used up its leases reads as a stale error while its row is still active: advance() ends it
    if rep["status"] not in fit_report.ACTIVE and rep.get("note") != "stale":
        return Response(status_code=286)
    conn, close = profile_api._db_opener(request)()
    try:
        years: float | None = None
        if rep.get("resume_source") == "sample" or not rep.get("profile_id"):
            years = _sample().profile.total_years
        else:
            row = conn.execute(
                "SELECT profile_json FROM profiles WHERE id = ?", (rep["profile_id"],)
            ).fetchone()
            if row is not None:
                years = Profile.model_validate(json.loads(row[0])).total_years
        active = fit_report.advance(
            conn,
            rid,
            client=llm,
            resume_text=_resume_text_for(conn, rep) or "",
            candidate_years=years,
        )
    finally:
        if close:
            conn.close()
    return Response(status_code=200 if active else 286)


@router.get("/fit/{rid}/status", response_class=HTMLResponse)
def report_status(rid: str, request: Request) -> Response:
    if not is_htmx(request):
        return RedirectResponse(f"/fit/{rid}", status_code=303)
    rep = _get_owned(request, rid)
    if rep is None:
        return HTMLResponse("", headers={"HX-Refresh": "true"})
    return render(request, "partials/fit_report_body.html", page="fit", **_report_ctx(request, rep))
