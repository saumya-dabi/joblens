"""Job detail API (P5, flow F2).

GET /api/jobs/{job_id}?profile_id=   -> joblens.jobs.detail.job_detail() as JSON.
    Public jobs need no session. Private jobs (alerts, extension) only for their owner: 404 otherwise.
    With profile_id the jl_sid session must own that profile (401 without a session, 404 for someone else's);
    the body then carries `score` (the Stage 2 breakdown) and `fit` (the cached Stage 3 FitResult, or null).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request

from joblens.jobs.detail import job_detail
from joblens.tracker.store import owner_from_request

router = APIRouter(prefix="/api", tags=["jobs"])


@router.get("/jobs/{job_id}")
def get_job(
    job_id: int, request: Request, profile_id: Annotated[int | None, Query(ge=1)] = None
) -> dict[str, Any]:
    owner = owner_from_request(request)
    if profile_id is not None and owner is None:
        raise HTTPException(401, "No active session. Upload a resume first.")
    detail = job_detail(
        request.app.state.db,
        job_id,
        profile_id=profile_id,
        owner=owner,
        llm_enabled=bool(request.app.state.settings.llm_enabled),
    )
    if detail is None:
        raise HTTPException(404, "Job not found.")
    if profile_id is not None and detail["profile_id"] is None:
        raise HTTPException(404, "Profile not found.")
    return detail
