"""Saved jobs / tracker API (P5, flow F3). All routes need a live jl_sid session (401 otherwise).

POST   /api/saved              body {job_id, status?: saved|applied|interview|offer|rejected, note?} -> 201 item
                               (upsert: an already saved job gets the given status). 404: no such job (or someone
                               else's private job). 422: bad status / note over 2000 chars.
GET    /api/saved?status=      -> {items: [item, ...] newest updated first, counts: {status: n}}
PATCH  /api/saved/{job_id}     body {status?, note?} (note "" clears it) -> item. 404 when the job isn't saved.
DELETE /api/saved/{job_id}     -> {deleted: true}. 404 when the job isn't saved.

Item: job_id, status, note, updated_at, title, company_name, location_raw, country_code, workplace, posted_at,
closed_at, closed, apply_url (see joblens.tracker.store).
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from joblens import analytics
from joblens.tracker import store
from joblens.tracker.store import Owner, owner_from_request

router = APIRouter(prefix="/api", tags=["tracker"])

Status = Literal["saved", "applied", "interview", "offer", "rejected"]


class SaveBody(BaseModel):
    job_id: int = Field(ge=1)
    status: Status = "saved"
    note: str | None = Field(default=None, max_length=store.NOTE_MAX)


class PatchBody(BaseModel):
    status: Status | None = None
    note: str | None = Field(default=None, max_length=store.NOTE_MAX)
    next_step_on: str | None = Field(default=None, max_length=10, description="YYYY-MM-DD; '' clears it")
    next_step: str | None = Field(default=None, max_length=store.NEXT_STEP_MAX, description="'' clears it")


def chars_bucket(text: str) -> str:
    n = len(text)
    return "0" if n == 0 else "<100" if n < 100 else "100-500" if n < 500 else "500+"


def track_saved_change(request: Request, before: str | None, status: str | None, note: str | None) -> None:
    """tracker_stage_changed (only when the stage really moved) and tracker_note_saved (a size bucket, never the
    text) after a saved job was updated (spec 6.1). Shared with the HTML tracker (web.router)."""
    if status is not None and status != before:
        analytics.track(
            "tracker_stage_changed", request=request, props={"from_stage": before, "to_stage": status}
        )
    if note is not None:
        analytics.track("tracker_note_saved", request=request, props={"chars": chars_bucket(note)})


def _owner_or_401(request: Request) -> Owner:
    owner = owner_from_request(request)
    if owner is None:
        raise HTTPException(401, "No active session. Upload a resume first.")
    return owner


@router.post("/saved", status_code=201)
def post_saved(body: SaveBody, request: Request) -> JSONResponse:
    owner = _owner_or_401(request)
    try:
        item = store.save_job(request.app.state.db, owner, body.job_id, body.status, body.note)
    except LookupError as exc:
        raise HTTPException(404, "Job not found.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    analytics.track("job_saved", request=request, props={"job_id": body.job_id, "from": "api"})
    return JSONResponse(item, status_code=201)


@router.get("/saved")
def get_saved(request: Request, status: Annotated[Status | None, Query()] = None) -> dict[str, Any]:
    owner = _owner_or_401(request)
    db = request.app.state.db
    return {"items": store.list_saved(db, owner, status), "counts": store.saved_counts(db, owner)}


@router.patch("/saved/{job_id}")
def patch_saved(job_id: int, body: PatchBody, request: Request) -> dict[str, Any]:
    owner = _owner_or_401(request)
    db = request.app.state.db
    # analytics only: tracker_stage_changed's from_stage (I5: no read while analytics is off)
    before = analytics.lazy(lambda: store.saved_status_map(db, owner, [job_id]).get(job_id))
    try:
        item = store.update_saved(
            db,
            owner,
            job_id,
            status=body.status,
            note=body.note,
            next_step_on=body.next_step_on,
            next_step=body.next_step,
        )
    except LookupError as exc:
        raise HTTPException(404, "This job isn't saved.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    track_saved_change(request, before, body.status, body.note)
    return item


@router.delete("/saved/{job_id}")
def delete_saved(job_id: int, request: Request) -> dict[str, Any]:
    owner = _owner_or_401(request)
    if not store.unsave(request.app.state.db, owner, job_id):
        raise HTTPException(404, "This job isn't saved.")
    analytics.track("job_unsaved", request=request, props={"job_id": job_id, "from": "api"})
    return {"deleted": True, "job_id": job_id}
