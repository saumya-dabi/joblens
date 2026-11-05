"""P6 "Your jobs" API: the jobs a user brought in (Gmail job alerts, the browser extension, pasted links).

GET /api/my-jobs   (jl_sid cookie) -> {"jobs": [{job_id, title, company, location, via, platform, added_at,
                   public, closed}]}, newest first. 401 without a live session. Only this owner's links are listed
                   (userjobs.store.list_user_jobs); private rows are someone's own by construction.

Mounted by joblens.web.mount (the web layer owns this router's registration).
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from joblens.userjobs.store import list_user_jobs, owner_from_request
from joblens.web.view import location_label

router = APIRouter(prefix="/api", tags=["userjobs"])


def my_jobs(conn: Any, owner: Any, limit: int = 500) -> list[dict[str, Any]]:
    links = list_user_jobs(conn, owner, limit=limit)
    if not links:
        return []
    ids = [int(ln["job_id"]) for ln in links]
    rows = {
        int(r[0]): r
        for r in conn.execute(
            "SELECT id, title, company_name, COALESCE(location_raw, ''), owner_user_id, closed_at FROM jobs"
            " WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(ids),),
        )
    }
    out: list[dict[str, Any]] = []
    for ln in links:
        r = rows.get(int(ln["job_id"]))
        if r is None:
            continue
        out.append(
            {
                "job_id": int(ln["job_id"]),
                "title": r[1],
                "company": r[2],
                "location": location_label(r[3]),
                "via": ln["via"],
                "platform": ln["platform"],
                "added_at": ln["added_at"],
                "public": r[4] is None,
                "closed": r[5] is not None,
            }
        )
    return out


@router.get("/my-jobs")
def get_my_jobs(request: Request) -> dict[str, Any]:
    owner = owner_from_request(request)
    if owner is None:
        raise HTTPException(401, "No active session. Upload a resume or bring in a job first.")
    return {"jobs": my_jobs(request.app.state.db, owner)}
