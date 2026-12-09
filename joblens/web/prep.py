"""Interview prep pages (DR-035): for a job a signed-in user is applying to, a company brief with its sources and
the questions an interviewer is likely to ask.

Routes (server-rendered; the POST form works without JavaScript):
  GET  /prep                  your packs, the jobs in your tracker you can prepare for, and how it works
  GET  /jobs/{job_id}/prep    start page (an existing AI pack opens straight away: reopening is free)
  POST /jobs/{job_id}/prep    make the pack, 303 -> /prep/{id}; moves the job to Applied in the tracker when it
                              was untracked or only saved
  GET  /prep/{id}             the pack (polls itself while it is being written)
  GET  /prep/{id}/status      HTMX partial, polled every 2 s
  POST /prep/{id}/tick        one bounded step per request (joblens.jobsteps); 200 = tick again, 286 = finished
  POST /prep/{id}/q/{key}     save one question's "practised" tick and note (HTMX: the counts, out of band;
                              without JavaScript: 303 back to the question)

Limits (prep.store): `prep_user_packs` AI packs per user, `prep_monthly_packs` site-wide per month. Over the monthly
limit, with the feature off or with no API key, the rules pack is served, says so and uses no slot.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Annotated, Any
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from joblens import analytics
from joblens.match.jdfit.lines import ResumeLine, resume_lines
from joblens.prep import engine, store
from joblens.prep.claude import PrepClient
from joblens.profile import api as profile_api
from joblens.web.fit import _job_row, _profile_row, _user_id
from joblens.web.router import (
    PageError,
    _db,
    _not_found,
    _owner,
    _sid,
    _signin_next,
    error_page,
    is_htmx,
    render,
)

log = logging.getLogger("joblens.web.prep")

router = APIRouter(include_in_schema=False)

NOTES = {
    "ai off": "Interview prep with AI is switched off right now, so this pack uses standard questions built from"
    " the job description. It did not use one of your free packs.",
    "monthly limit": "This month's AI packs for the whole site are used up, so this pack uses standard questions"
    " built from the job description. It did not use one of your free packs. The limit resets on the 1st (UTC).",
    "ai unavailable": "The AI did not answer in time, so this pack uses standard questions built from the job"
    " description. It did not use one of your free packs. Try again in a few minutes.",
    "ai answer unusable": "The AI's answer did not pass our checks, so this pack uses standard questions built from"
    " the job description. It did not use one of your free packs. Try again in a few minutes.",
}


def get_prep_client(request: Request) -> PrepClient:
    """The app's Claude client for prep (tests override this dependency with a fake)."""
    client = getattr(request.app.state, "prep_client", None)
    if client is None:
        client = PrepClient.from_settings(request.app.state.settings)
        request.app.state.prep_client = client
    return client


def _signin(back: str) -> PageError:
    nxt = _signin_next(back)
    return PageError(
        401,
        "Sign in to prepare for the interview",
        "Interview prep is free for signed-in users: a company brief with its sources and the questions you are"
        " likely to be asked, for up to 10 jobs you are applying to.",
        (f"/signin?next={quote(nxt, safe='/')}", "Sign in"),
        signin=(nxt, "prep-signin"),
    )


def _limits(request: Request, uid: int) -> dict[str, int]:
    s = request.app.state.settings
    limit = int(getattr(s, "prep_user_packs", 10))
    used = store.used(_db(request), uid)
    return {"used": used, "limit": limit, "left": max(0, limit - used)}


def _requirements(conn: sqlite3.Connection, uid: int, job_id: int) -> list[dict[str, Any]]:
    """Requirement verdicts from the user's newest finished fit report for the job ([] when there is none)."""
    row = conn.execute(
        "SELECT result_json FROM fit_reports WHERE user_id = ? AND job_id = ? AND status IN ('done', 'partial')"
        " AND result_json IS NOT NULL ORDER BY created_at DESC LIMIT 1",
        (uid, job_id),
    ).fetchone()
    try:
        fit = (json.loads(row[0]) or {}).get("fit") if row else None
    except (TypeError, ValueError):
        fit = None
    reqs = (fit or {}).get("requirements") or []
    return [
        {"text": str(r.get("text", "")), "must": bool(r.get("must")), "verdict": str(r.get("verdict", "gap"))}
        for r in reqs
        if isinstance(r, dict) and r.get("text")
    ]


def _resume(request: Request) -> tuple[list[ResumeLine], bool]:
    """(numbered resume lines, AI step on) for the session's newest profile; no lines when the AI step is off."""
    row = _profile_row(_db(request), _sid(request))
    if row is None or not row["use_llm"] or not row["resume_text"]:
        return [], False
    return resume_lines(row["resume_text"]), True


def _tracker_status(request: Request, job_id: int) -> str | None:
    from joblens.tracker.store import saved_status_map

    owner = _owner(request)
    if owner is None:
        return None
    try:
        return saved_status_map(_db(request), owner, [job_id]).get(job_id)
    except sqlite3.Error:
        return None


def _start_page(
    request: Request, uid: int, job: dict[str, Any], code: int = 200, error: str | None = None
) -> HTMLResponse:
    existing = store.for_job(_db(request), uid, int(job["id"]))
    _, resume_ai = _resume(request)
    return render(
        request,
        "prep.html",
        code,
        page="prep",
        start=True,
        job=job,
        error=error,
        existing=existing,
        limits=_limits(request, uid),
        resume_ai=resume_ai,
        tracked=_tracker_status(request, int(job["id"])),
        applying=store.APPLYING,
    )


def _site(url: str) -> str:
    """The site name of a source link, for display beside its title ("" when the url has none)."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _brief_view(brief: dict[str, Any] | None) -> dict[str, Any] | None:
    if not brief:
        return None
    sources = [dict(s, site=_site(str(s.get("url", "")))) for s in brief.get("sources") or []]
    return {**brief, "sources": sources}


def _groups(pack: dict[str, Any], by_id: dict[str, str]) -> list[dict[str, Any]]:
    """The pack's questions by group, each with its key, the resume line it points to and the user's own marks."""
    result = pack.get("result") or {}
    marks = pack.get("progress") or {}
    groups = []
    for g in engine.GROUP_LABELS:
        qs = []
        for q in result.get("questions") or []:
            if q.get("group") != g:
                continue
            key = store.qkey(q)
            mark = marks.get(key) or {}
            qs.append(
                dict(
                    q,
                    key=key,
                    line_text=by_id.get(q.get("resume_line") or ""),
                    done=bool(mark.get("done")),
                    note=str(mark.get("note") or ""),
                )
            )
        if qs:
            groups.append(
                {
                    "id": g,
                    "label": engine.GROUP_LABELS[g],
                    "questions": qs,
                    "done": sum(1 for q in qs if q["done"]),
                }
            )
    return groups


def _pack_ctx(request: Request, pack: dict[str, Any]) -> dict[str, Any]:
    result = pack.get("result") or {}
    lines, _ = _resume(request)
    groups = _groups(pack, {ln.id: ln.text for ln in lines})
    st = pack["status"]
    active = st in store.ACTIVE
    brief = result.get("brief")
    company_done = False
    if active:
        # while the questions are being written, the finished company brief is already worth reading
        try:
            company_done = bool((json.loads(pack.get("partial_json") or "{}") or {}).get("company_done"))
        except (TypeError, ValueError):
            company_done = False
        if company_done:
            brief = store.get_brief(_db(request), pack.get("company"), fresh_only=False)
    n_questions = sum(len(g["questions"]) for g in groups)
    n_done = sum(g["done"] for g in groups)
    return {
        "pack": pack,
        "st": st,
        "active": active,
        "company_done": company_done,
        "groups": groups,
        "n_questions": n_questions,
        "n_done": n_done,
        "pct_done": round(100 * n_done / n_questions) if n_questions else 0,
        "note_max": store.NOTE_MAX,
        "brief": _brief_view(brief),
        "from_ai": result.get("source") == "claude",
        "used_resume": bool(result.get("used_resume")),
        "fallback_note": NOTES.get(pack.get("note") or "", NOTES["ai unavailable"])
        if st == "fallback"
        else "",
        "limits": _limits(request, int(pack["user_id"])),
    }


def _owned(request: Request, pid: str) -> dict[str, Any] | None:
    uid = _user_id(request)
    pack = store.get(_db(request), pid) if uid is not None else None
    return pack if pack is not None and pack["user_id"] == uid else None


# ---------------------------------------------------------------------------------------------- index


@router.get("/prep", response_class=HTMLResponse)
def prep_index(request: Request):
    """Where the feature lives in the nav: a guest sees what it is and a sign-in button; a signed-in user sees the
    packs already made, the tracked jobs without one, and how many free packs are left."""
    uid = _user_id(request)
    if uid is None:
        return render(request, "prep_index.html", page="prep", authed=False, signin_next="/prep")
    conn = _db(request)
    packs = store.list_for_user(conn, uid)
    have = {int(p["job_id"]) for p in packs}
    tracked: list[dict[str, Any]] = []
    owner = _owner(request)
    if owner is not None:
        from joblens.tracker.store import list_saved

        try:
            tracked = [
                r
                for r in list_saved(conn, owner)
                if r.get("status") in ("saved", *store.APPLYING) and int(r["job_id"]) not in have
            ]
        except sqlite3.Error:
            log.exception("prep index: reading the tracker failed")
    return render(
        request,
        "prep_index.html",
        page="prep",
        authed=True,
        packs=packs,
        tracked=tracked[:30],
        limits=_limits(request, uid),
        active=store.ACTIVE,
    )


# ---------------------------------------------------------------------------------------------- start


@router.get("/jobs/{job_id}/prep", response_class=HTMLResponse)
def prep_start_page(job_id: int, request: Request):
    uid = _user_id(request)
    if uid is None:
        return error_page(request, _signin(f"/jobs/{job_id}/prep"))
    job = _job_row(request, job_id)
    if job is None:
        return error_page(request, _not_found("job"))
    existing = store.for_job(_db(request), uid, job_id)
    if existing and existing["status"] in store.COUNTED:
        return RedirectResponse(f"/prep/{existing['id']}", status_code=303)
    return _start_page(request, uid, job)


@router.post("/jobs/{job_id}/prep", response_class=HTMLResponse)
def prep_start(
    job_id: int,
    request: Request,
    client: Annotated[PrepClient, Depends(get_prep_client)],
    resume: Annotated[str, Form(max_length=4)] = "",
):
    uid = _user_id(request)
    if uid is None:
        return error_page(request, _signin(f"/jobs/{job_id}/prep"))
    job = _job_row(request, job_id)
    if job is None:
        return error_page(request, _not_found("job"))
    conn = _db(request)
    existing = store.for_job(conn, uid, job_id)
    if existing and existing["status"] in store.COUNTED:
        return RedirectResponse(f"/prep/{existing['id']}", status_code=303)  # reopening is free
    jd_text = (job.get("description_text") or "").strip()
    if not jd_text:
        return _start_page(
            request,
            uid,
            job,
            422,
            "This posting has no description to prepare from. Read it on the original site.",
        )
    limits = _limits(request, uid)
    settings = request.app.state.settings
    title, company = job.get("title") or "", job.get("company_name")
    reason: str | None = None
    if not client.enabled:
        reason = "ai off"
    elif limits["left"] <= 0:
        analytics.track("limit_reached", request=request, props={"limit": "prep_user", "where": "prep"})
        return _start_page(
            request,
            uid,
            job,
            403,
            f"You have used all {limits['limit']} free interview prep packs. The packs you made stay open.",
        )
    elif store.month_count(conn) >= int(getattr(settings, "prep_monthly_packs", 300)):
        reason = "monthly limit"
        analytics.track("limit_reached", request=request, props={"limit": "prep_month", "where": "prep"})
    use_resume = resume == "1" and _resume(request)[1]
    if reason:
        pack = engine.rules_pack(title, company or "", jd_text, _requirements(conn, uid, job_id))
        pid = store.create(
            conn, user_id=uid, job_id=job_id, title=title, company=company, status="fallback", note=reason,
            result=pack,
        )  # fmt: skip
    else:
        pid = store.create(conn, user_id=uid, job_id=job_id, title=title, company=company)
        conn.execute(
            "UPDATE interview_preps SET partial_json = ? WHERE id = ?",
            (json.dumps({"resume": bool(use_resume)}), pid),
        )
    moved = _mark_applied(request, job_id)
    analytics.track(
        "prep_started",
        request=request,
        props={"ai": reason is None, "with_resume": bool(use_resume), "moved_to_applied": moved},
    )
    return RedirectResponse(f"/prep/{pid}", status_code=303)


def _mark_applied(request: Request, job_id: int) -> bool:
    """A pack is for a job you are applying to: an untracked or only-saved job moves to Applied (said on the form)."""
    from joblens.tracker.store import save_job

    owner = _owner(request)
    if owner is None or _tracker_status(request, job_id) not in (None, "saved"):
        return False
    try:
        save_job(_db(request), owner, job_id, status="applied")
        return True
    except (LookupError, ValueError, sqlite3.Error):
        log.exception("prep: moving the job to applied failed", extra={"job_id": job_id})
        return False


# ---------------------------------------------------------------------------------------------- the pack


@router.get("/prep/{pid}", response_class=HTMLResponse)
def prep_page(pid: str, request: Request):
    if _user_id(request) is None:
        return error_page(request, _signin(f"/prep/{pid}"))
    pack = _owned(request, pid)
    if pack is None:
        return error_page(
            request,
            PageError(
                404,
                "Prep pack not found",
                "Interview prep packs belong to the account that made them.",
                ("/applications", "Open Applications"),
            ),
        )
    job = _job_row(request, int(pack["job_id"]))
    return render(request, "prep.html", page="prep", start=False, job=job, **_pack_ctx(request, pack))


@router.get("/prep/{pid}/status", response_class=HTMLResponse)
def prep_status(pid: str, request: Request) -> Response:
    if not is_htmx(request):
        return RedirectResponse(f"/prep/{pid}", status_code=303)
    pack = _owned(request, pid)
    if pack is None:
        return HTMLResponse("", headers={"HX-Refresh": "true"})
    return render(request, "partials/prep_body.html", page="prep", **_pack_ctx(request, pack))


@router.post("/prep/{pid}/q/{key}", response_class=HTMLResponse)
def prep_mark(
    pid: str,
    key: str,
    request: Request,
    done: Annotated[str, Form(max_length=4)] = "",
    note: Annotated[str, Form(max_length=20_000)] = "",
) -> Response:
    """Save the user's own marks on one question. The note is cut to store.NOTE_MAX characters."""
    pack = _owned(request, pid)
    questions = ((pack or {}).get("result") or {}).get("questions") or []
    if pack is None or key not in {store.qkey(q) for q in questions}:
        return Response(status_code=404)
    conn = _db(request)
    store.set_progress(conn, pid, key, done=done == "1", note=note)
    if not is_htmx(request):
        return RedirectResponse(f"/prep/{pid}#q-{key}", status_code=303)
    pack = store.get(conn, pid) or pack
    groups = _groups(pack, {})
    n_questions = sum(len(g["questions"]) for g in groups)
    n_done = sum(g["done"] for g in groups)
    return render(
        request,
        "partials/prep_progress.html",
        page="prep",
        oob=True,
        groups=groups,
        n_questions=n_questions,
        n_done=n_done,
        pct_done=round(100 * n_done / n_questions) if n_questions else 0,
        saved_key=key,
    )


@router.post("/prep/{pid}/tick")
def prep_tick(
    pid: str, request: Request, client: Annotated[PrepClient, Depends(get_prep_client)]
) -> Response:
    """The pack page posts this while the pack is queued or running; each tick that gets the lease runs one step
    (the company brief, then the questions). 200 = still running, 286 = nothing more to do."""
    pack = _owned(request, pid)
    if pack is None or pack["status"] not in store.ACTIVE:
        return Response(status_code=286)
    job = _job_row(request, int(pack["job_id"]))
    try:
        wants_resume = bool((json.loads(pack.get("partial_json") or "{}") or {}).get("resume"))
    except (TypeError, ValueError):
        wants_resume = False
    lines = _resume(request)[0] if wants_resume else []
    conn, close = profile_api._db_opener(request)()
    try:
        active = engine.advance(
            conn,
            pid,
            client=client,
            jd_text=((job or {}).get("description_text") or "").strip(),
            lines=lines,
            requirements=_requirements(conn, int(pack["user_id"]), int(pack["job_id"])),
        )
    finally:
        if close:
            conn.close()
    return Response(status_code=200 if active else 286)
