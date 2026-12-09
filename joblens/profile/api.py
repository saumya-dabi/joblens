"""Profile API (P3): upload a resume, poll the parsed profile, edit preferences, delete my data.

POST   /api/profile                    multipart field `file` (PDF/DOCX/TXT, <= max_upload_mb), optional `use_llm`
                                       ("0"/"false" opts out of sending text to the LLM, DR-008). Creates or reuses
                                       the guest session cookie, parses with the rules synchronously, stores the
                                       profile and schedules the LLM merge in the background.
                                       -> 201 {profile_id, profile, preferences, status: rules, llm: pending|disabled}
GET    /api/profile/{id}               session-checked; poll until llm is done|failed|disabled.
PUT    /api/profile/{id}/preferences   body = Preferences; 422 on invalid input.
PUT    /api/profile/{id}/profile       body = any of {titles: [str], total_years: number 0-60, seniority: level|null,
                                       skills: [str]}; only the given fields change (profile.store.
                                       update_profile_fields). -> {profile_id, profile}; 422 {detail, errors} on
                                       invalid input; 409 while the background LLM merge is still running.
Both edits drop the profile's cached feeds (match.api.invalidate_profile).
DELETE /api/me                         deletes the session's profiles (with resume text), saved jobs, cached LLM
                                       parses and reranks, and the session.

The upload body is read into memory with a hard cap and parsed there (Starlette's default parser spools files over
1 MB to a temporary file, which DR-008 rules out). The file never touches disk; its extracted text is stored on the
profile row for the Stage 3 rerank (DR-013) unless the user opted out of the LLM, and goes with the profile (24 h
guest purge, re-upload, DELETE /api/me).
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
import time
from collections.abc import AsyncIterator, Callable
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from joblens import analytics, jobsteps
from joblens.analytics import identity
from joblens.db import connect
from joblens.llm import LLMClient
from joblens.profile import store
from joblens.profile.extract import (
    EmptyDocument,
    ExtractionError,
    FileTooLarge,
    UnsupportedScan,
    UnsupportedType,
    extract_text,
)
from joblens.profile.llm_parse import parse_with_llm
from joblens.profile.merge import merge
from joblens.profile.models import Preferences, Profile, default_preferences
from joblens.profile.retention import purge_expired
from joblens.profile.rules import parse_text

log = logging.getLogger("joblens.profile")

router = APIRouter(prefix="/api", tags=["profile"])

COOKIE = "jl_sid"
HELD_COOKIE = "jl_held"  # DR-045: the guest token of an upload held at sign-in, until the person chooses
MULTIPART_OVERHEAD = 64 * 1024

# Analytics (spec 2026-11-05 section 6.1): the existing fallback reasons as `ai` / `ai_step` values, and the limit
# each one names in `limit_reached`. Shared by the upload, the fit check (match.api) and fit checks (web.fit).
AI_STEP = {
    "guest limit reached": "guest_limit",
    "daily budget reached": "daily_budget",
    "all models in cooldown": "models_cooling",
    "llm disabled": "llm_disabled",
    "llm opted out": "off_by_user",
}
LIMIT_FOR = {
    "guest limit reached": "guest_deep_checks",
    "daily budget reached": "daily_ai_budget",
    "all models in cooldown": "models_cooling",
}
_UPLOAD_FAILURE = {413: "too_large", 415: "not_multipart", 400: "malformed"}


def ai_step(reason: str | None) -> str:
    """`on` when the AI step runs, else the analytics name of the fallback reason."""
    return "on" if not reason else AI_STEP.get(reason, "other")


def _extraction_reason(exc: ExtractionError) -> str:
    if isinstance(exc, FileTooLarge):
        return "too_large"
    if isinstance(exc, UnsupportedType):
        return "unsupported_type"
    if isinstance(exc, UnsupportedScan):
        return "scanned"
    if isinstance(exc, EmptyDocument):
        return "no_text"
    return "unreadable"


def _upload_failed(request: Request, status: int, reason: str) -> None:
    analytics.track("resume_upload_failed", request=request, props={"status": status, "reason": reason})


def get_llm_client(request: Request) -> LLMClient:
    """Dependency (tests override it): the configured free-LLM chain, honouring the kill switch."""
    return LLMClient.from_settings(request.app.state.settings)


class _InMemoryParser(MultiPartParser):
    spool_max_size = 64 * 1024 * 1024  # keep the uploaded file in memory; the body is already capped


def _too_large(max_bytes: int) -> str:
    """DESIGN.md Forms: name the problem and the recovery."""
    mb = max(1, max_bytes // (1024 * 1024))
    return f"This file is over {mb} MB. Upload a PDF, DOCX or TXT under {mb} MB."


async def _read_capped(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, _too_large(limit - MULTIPART_OVERHEAD))
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(413, _too_large(limit - MULTIPART_OVERHEAD))
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_upload(request: Request, max_bytes: int) -> tuple[bytes, dict[str, str]]:
    ctype = request.headers.get("content-type", "")
    if not ctype.lower().startswith("multipart/form-data"):
        raise HTTPException(415, "Send the resume as multipart/form-data in a field named 'file'.")
    body = await _read_capped(request, max_bytes + MULTIPART_OVERHEAD)

    async def stream() -> AsyncIterator[bytes]:
        yield body
        yield b""

    try:
        form = await _InMemoryParser(request.headers, stream(), max_files=1, max_fields=5).parse()
    except MultiPartException as exc:
        raise HTTPException(400, f"Malformed upload: {exc.message}") from exc
    upload = form.get("file")
    data = b""
    if isinstance(upload, UploadFile):
        data = await upload.read()
        await upload.close()
    fields = {k: v for k, v in form.items() if isinstance(v, str) and k != "text"}
    # DR-040: a pasted resume (field "text") stands in for a file that can't be read (a scanned PDF, an image, a .doc)
    # or isn't to hand. It is read exactly like a TXT upload; a chosen file wins when both are sent.
    pasted = form.get("text")
    if not data and isinstance(pasted, str) and pasted.strip():
        data = pasted.encode("utf-8")
    if not data and not isinstance(upload, UploadFile):
        raise HTTPException(
            400, "No file found: send it in a multipart field named 'file', or paste the text."
        )
    if len(data) > max_bytes:
        raise HTTPException(413, _too_large(max_bytes))
    return data, fields


def _as_of() -> tuple[int, int]:
    d = date.today()
    return d.year, d.month


def _db_opener(request: Request) -> Callable[[], tuple[sqlite3.Connection, bool]]:
    """The background task gets its own connection (the shared one is not for concurrent transactions)."""
    settings = request.app.state.settings
    shared = request.app.state.db

    def open_conn() -> tuple[sqlite3.Connection, bool]:
        if str(settings.db_path) == ":memory:":
            return shared, False
        return connect(settings.db_path), True

    return open_conn


def run_llm_merge(
    open_conn: Callable[[], tuple[sqlite3.Connection, bool]],
    profile_id: int,
    text: str,
    rules_profile: Profile,
    client: LLMClient,
    as_of: tuple[int, int],
) -> None:
    """Background step: LLM parse, DR-011 merge, update the row to parser='hybrid' (or llm_status='failed')."""
    conn, close = open_conn()
    t0 = time.monotonic()
    outcome = "failed"
    owner = analytics.lazy(lambda: identity.for_profile(conn, profile_id))  # never stops the merge
    try:
        with analytics.bind(owner):
            try:
                llm_profile, meta = parse_with_llm(text, client, conn=conn, as_of=as_of)
                merged = merge(rules_profile, llm_profile, text) if llm_profile is not None else None
                prefs = default_preferences(merged) if merged is not None else None
                store.finish_llm_merge(conn, profile_id, merged, prefs, meta)
                outcome = "hybrid" if merged is not None else "failed"
                log.info(
                    "profile llm merge",
                    extra={"profile_id": profile_id, "ok": merged is not None, "model": meta.get("model")},
                )
            except Exception:
                log.exception("profile llm merge failed", extra={"profile_id": profile_id})
                with contextlib.suppress(Exception):  # best effort
                    store.finish_llm_merge(conn, profile_id, None, None, {"error": "exception"})
            analytics.track(
                "resume_parsed", props={"outcome": outcome, "seconds": round(time.monotonic() - t0, 1)}
            )
    finally:
        if close:
            conn.close()


LLM_MERGE_TRIES = 2  # steps mode (DR-034): leases the AI resume read may take before it ends as failed


def advance_llm_merge(
    open_conn: Callable[[], tuple[sqlite3.Connection, bool]],
    profile_id: int,
    client: LLMClient,
    as_of: tuple[int, int],
) -> bool:
    """One tick of the AI resume read in steps mode (DR-034): run it when the lease is free. True while the read is
    still pending (the page keeps ticking), False once it is done, failed or the profile is gone."""
    conn, close = open_conn()
    try:
        row = conn.execute(
            "SELECT llm_status, llm_attempts, llm_lease_until, resume_text, profile_json FROM profiles"
            " WHERE id = ?",
            (profile_id,),
        ).fetchone()
        if row is None or row["llm_status"] != "pending":
            return False
        last_try = int(row["llm_attempts"] or 0) + 1 >= LLM_MERGE_TRIES
        if int(row["llm_attempts"] or 0) >= LLM_MERGE_TRIES:
            if jobsteps.lease_live(row["llm_lease_until"]):
                return True  # its last step is still running
            store.finish_llm_merge(conn, profile_id, None, None, {"error": "stale"})
            return False
        if not jobsteps.take_lease(conn, "profiles", profile_id):
            return True  # another tick is running the read
        t0 = time.monotonic()
        outcome = "failed"
        owner = analytics.lazy(lambda: identity.for_profile(conn, profile_id))  # never stops the merge
        with analytics.bind(owner):
            try:
                text = row["resume_text"] or ""
                rules_profile = Profile.model_validate_json(row["profile_json"])
                llm_profile, meta = parse_with_llm(
                    text, client, conn=conn, as_of=as_of, deadline_s=jobsteps.STEP_BUDGET_S
                )
                if llm_profile is None and not last_try and not client.all_cooling() and client.enabled:
                    jobsteps.release(conn, "profiles", profile_id)
                    return True  # cut off by the step's budget: the next tick tries once more
                merged = merge(rules_profile, llm_profile, text) if llm_profile is not None else None
                prefs = default_preferences(merged) if merged is not None else None
                store.finish_llm_merge(conn, profile_id, merged, prefs, meta)
                outcome = "hybrid" if merged is not None else "failed"
                log.info(
                    "profile llm merge",
                    extra={"profile_id": profile_id, "ok": merged is not None, "model": meta.get("model")},
                )
            except Exception:
                log.exception("profile llm merge failed", extra={"profile_id": profile_id})
                with contextlib.suppress(Exception):  # best effort
                    store.finish_llm_merge(conn, profile_id, None, None, {"error": "exception"})
            analytics.track(
                "resume_parsed", props={"outcome": outcome, "seconds": round(time.monotonic() - t0, 1)}
            )
        jobsteps.release(conn, "profiles", profile_id)
        invalidate_feeds(profile_id)  # rankings cached for the rules-only profile are out of date now
        return False
    finally:
        if close:
            conn.close()


def _set_cookie(response: Response, token: str) -> None:
    # Host-only (no Domain), Secure, HttpOnly, SameSite=Lax, Path=/ (DR-002 requirement 3); 24 h like the data.
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(store.GUEST_TTL.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


def _session_or_401(request: Request) -> str:
    sid = store.session_for_token(request.app.state.db, request.cookies.get(COOKIE))
    if sid is None:
        raise HTTPException(401, "No active session. Upload a resume first.")
    return sid


@router.post("/profile", status_code=201)
async def upload_profile(
    request: Request,
    background: BackgroundTasks,
    llm: Annotated[LLMClient, Depends(get_llm_client)],
) -> JSONResponse:
    settings = request.app.state.settings
    conn: sqlite3.Connection = request.app.state.db
    max_bytes = int(settings.max_upload_mb) * 1024 * 1024
    try:
        data, fields = await _read_upload(request, max_bytes)
    except HTTPException as exc:
        _upload_failed(request, exc.status_code, _UPLOAD_FAILURE.get(exc.status_code, "malformed"))
        raise
    try:
        extracted = await run_in_threadpool(extract_text, data, max_bytes)
    except ExtractionError as exc:
        _upload_failed(request, exc.status_code, _extraction_reason(exc))
        raise HTTPException(exc.status_code, str(exc)) from exc
    del data
    as_of = _as_of()
    rules_profile = await run_in_threadpool(parse_text, extracted.text, as_of)
    prefs = default_preferences(rules_profile)

    purge_expired(conn)
    token = request.cookies.get(COOKIE)
    sid = store.session_for_token(conn, token)
    new_token = None
    if sid is None:
        new_token, sid = store.new_guest_session(conn)

    use_llm = fields.get("use_llm", "1").strip().lower() not in ("0", "false", "no", "off")

    from joblens.auth.store import session_user
    from joblens.main import client_ip
    from joblens.trial import check_global_budget, check_guest_trial, record_guest_trial

    user_id = session_user(conn, token)
    is_signed_in = user_id is not None
    ip = client_ip(request)

    trial_allowed = True
    if not is_signed_in:
        trial_allowed, _ = check_guest_trial(conn, "resume_read", sid, ip)

    global_ok = check_global_budget(conn, settings.llm_daily_calls)
    cooling = llm.all_cooling()

    llm_on = bool(
        settings.llm_enabled and llm.enabled and use_llm and trial_allowed and global_ok and not cooling
    )
    if llm_on and not is_signed_in:
        record_guest_trial(conn, "resume_read", sid, ip)
    if not (settings.llm_enabled and llm.enabled):
        ai_reason = "llm disabled"
    elif not use_llm:
        ai_reason = "llm opted out"
    elif not trial_allowed:
        ai_reason = "guest limit reached"
    elif not global_ok:
        ai_reason = "daily budget reached"
    elif cooling:
        ai_reason = "all models in cooldown"
    else:
        ai_reason = None

    kept = store.kept_preferences(conn, sid)  # DR-045: a replaced resume keeps the person's own preferences
    if kept is not None:
        prefs = kept
    profile_id = store.insert_profile(
        conn,
        sid,
        extracted.sha256,
        rules_profile,
        prefs,
        "pending" if llm_on else "disabled",
        resume_text=extracted.text,
        use_llm=use_llm,
        preferences_user_set=kept is not None,
    )
    if llm_on and not jobsteps.steps_mode():  # steps mode: the page's ticks run it (advance_llm_merge)
        background.add_task(
            run_llm_merge, _db_opener(request), profile_id, extracted.text, rules_profile, llm, as_of
        )
    body: dict[str, Any] = {
        "profile_id": profile_id,
        "profile": rules_profile.model_dump(),
        "preferences": prefs.model_dump(),
        "status": "rules",
        "llm": "pending" if llm_on else "disabled",
        "poll": f"/api/profile/{profile_id}",
        # DR-044: the guest's AI resume reads for today are spent, so the rules parser read this one; the feed says so
        "read_limited": ai_reason == "guest limit reached",
        "preferences_kept": kept is not None,
    }
    response = JSONResponse(body, status_code=201, background=background)
    if new_token:
        _set_cookie(response, new_token)
    log.info("profile uploaded", extra={"profile_id": profile_id, "kind": extracted.kind, "llm": llm_on})
    did = analytics.lazy(lambda: identity.for_session(conn, sid))
    visitor = analytics.lazy(lambda: identity.visitor_id(ip, request.headers.get("user-agent", "")))
    analytics.track(
        "resume_uploaded",
        request=request,
        distinct_id=did,
        props={
            "file_kind": extracted.kind,
            "ai_step": ai_step(ai_reason),
            "via": "no_js" if request.url.path == "/start" else "js",
            "new_session": bool(new_token),
            "visitor_id": visitor,
        },
    )
    if ai_reason in LIMIT_FOR:
        limit = "guest_resume_reads" if ai_reason == "guest limit reached" else LIMIT_FOR[ai_reason]
        analytics.track(
            "limit_reached",
            request=request,
            distinct_id=did,
            props={"limit": limit, "where": "resume_upload"},
        )
    return response


@router.get("/profile/{profile_id}")
async def get_profile(profile_id: int, request: Request) -> dict[str, Any]:
    sid = _session_or_401(request)
    row = store.get_profile_row(request.app.state.db, profile_id, sid)
    if row is None:
        raise HTTPException(404, "Profile not found.")
    return store.row_payload(row)


@router.post("/profile/{profile_id}/tick")
def tick_profile(
    profile_id: int, request: Request, llm: Annotated[LLMClient, Depends(get_llm_client)]
) -> Response:
    """Steps mode (DR-034): the profile page posts this while the AI resume read is pending, and the tick that
    gets the lease runs it. 200 = still pending, tick again; 286 = nothing (more) to do."""
    sid = _session_or_401(request)
    if store.get_profile_row(request.app.state.db, profile_id, sid) is None:
        raise HTTPException(404, "Profile not found.")
    if not jobsteps.steps_mode():
        return Response(status_code=286)
    pending = advance_llm_merge(_db_opener(request), profile_id, llm, _as_of())
    return Response(status_code=200 if pending else 286)


def invalidate_feeds(profile_id: int) -> None:
    """Drop the profile's cached feed rankings (imported lazily: match.api imports this module)."""
    from joblens.match.api import invalidate_profile

    invalidate_profile(profile_id)


@router.put("/profile/{profile_id}/preferences")
async def put_preferences(profile_id: int, prefs: Preferences, request: Request) -> dict[str, Any]:
    sid = _session_or_401(request)
    if not store.update_preferences(request.app.state.db, profile_id, sid, prefs):
        raise HTTPException(404, "Profile not found.")
    invalidate_feeds(profile_id)
    return {"profile_id": profile_id, "preferences": prefs.model_dump()}


class ProfileEdit(BaseModel):
    """PUT /api/profile/{id}/profile: omitted fields are left unchanged (null seniority clears it)."""

    model_config = ConfigDict(extra="forbid")

    titles: list[str] | None = None
    total_years: float | None = None
    seniority: str | None = None
    skills: list[str] | None = None


@router.put("/profile/{profile_id}/profile")
async def put_profile(profile_id: int, edit: ProfileEdit, request: Request) -> JSONResponse:
    sid = _session_or_401(request)
    fields = {k: getattr(edit, k) for k in edit.model_fields_set}
    try:
        profile = store.update_profile_fields(request.app.state.db, profile_id, sid, **fields)
    except store.ProfileEditError as exc:
        return JSONResponse({"detail": "Invalid profile fields.", "errors": exc.errors}, status_code=422)
    except store.ProfileBusy as exc:
        raise HTTPException(
            409, "The AI step is still reading this resume. Try again in a few seconds."
        ) from exc
    if profile is None:
        raise HTTPException(404, "Profile not found.")
    invalidate_feeds(profile_id)
    return JSONResponse({"profile_id": profile_id, "profile": profile.model_dump()})


@router.delete("/me")
async def delete_me(request: Request) -> JSONResponse:
    conn = request.app.state.db
    sid = store.session_for_token(conn, request.cookies.get(COOKIE))
    user = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (sid,)).fetchone() if sid else None
    if user and user[0] is not None:  # P6: a signed-in user deletes the whole account (joblens/auth)
        from joblens.auth.api import delete_signed_in_user

        response = JSONResponse({"deleted": await delete_signed_in_user(request, int(user[0]))})
        _delete_held(request, conn)
        response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        response.delete_cookie(HELD_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return response
    if sid is None:  # also covers expired sessions: their rows go with the purge
        token = request.cookies.get(COOKIE)
        sid = store.token_hash(token) if token and len(token) <= 200 else None
    deleted = store.delete_session_data(conn, sid) if sid else dict(store.EMPTY_DELETE)
    _delete_held(request, conn)
    if sid:
        from joblens.auth.api import track_data_deleted

        # no later (background) event for the deleted guest session; skipped while analytics is off
        analytics.lazy(lambda: analytics.forget(identity.guest_id(sid)))
        track_data_deleted(request, "guest")
    response = JSONResponse({"deleted": deleted})
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    response.delete_cookie(HELD_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return response


def _delete_held(request: Request, conn: sqlite3.Connection) -> None:
    """DR-045: a guest upload held at sign-in (the jl_held cookie) is deleted with the rest of the person's data."""
    held = store.session_for_token(conn, request.cookies.get(HELD_COOKIE))
    if held is None:
        return
    row = conn.execute("SELECT user_id FROM sessions WHERE id = ?", (held,)).fetchone()
    if row is not None and row[0] is None:  # only ever a guest session
        store.delete_session_data(conn, held)
