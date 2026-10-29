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
    return JSONResponse(item, status_code=201)


@router.get("/saved")
def get_saved(request: Request, status: Annotated[Status | None, Query()] = None) -> dict[str, Any]:
    owner = _owner_or_401(request)
    db = request.app.state.db
    return {"items": store.list_saved(db, owner, status), "counts": store.saved_counts(db, owner)}


@router.patch("/saved/{job_id}")
def patch_saved(job_id: int, body: PatchBody, request: Request) -> dict[str, Any]:
    owner = _owner_or_401(request)
    try:
        return store.update_saved(request.app.state.db, owner, job_id, status=body.status, note=body.note)
    except LookupError as exc:
        raise HTTPException(404, "This job isn't saved.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/saved/{job_id}")
def delete_saved(job_id: int, request: Request) -> dict[str, Any]:
    owner = _owner_or_401(request)
    if not store.unsave(request.app.state.db, owner, job_id):
        raise HTTPException(404, "This job isn't saved.")
    return {"deleted": True, "job_id": job_id}
