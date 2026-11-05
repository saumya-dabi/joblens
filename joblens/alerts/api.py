"""P6 alerts API: import one job-alert email by hand (the Gmail sync uses the same parser in the background).

POST /api/alerts/import   (jl_sid session required; guests allowed)
    multipart field `file` (.eml / .txt / .html, <= 2 MB)  or  JSON {"raw": "<email source, HTML or text>"}
    200 {"platform": "linkedin", "seen": N, "added": N,
         "jobs": [{"job_id", "title", "company", "location", "url", "public": bool}]}
    401 {"error": "no_session"}         no live session
    413 {"error": "too_large"}          over 2 MB
    415 / 400 {"error": "bad_request"}   neither a multipart file nor JSON {"raw"}
    422 {"error": "unrecognized_alert"} not an alert from a known sender, or no job could be read

Every parsed job goes through userjobs.add_user_job(via="gmail", platform=<sender>, external_ref=<platform job id>)
and the import is recorded as a sync_runs row (via "gmail"). Nothing of the email beyond the job fields is stored.
`added` counts jobs newly linked to this owner (re-importing the same email adds 0). Jobs without a company are
counted in `seen` but skipped (a job row needs a company).
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from joblens import analytics
from joblens.alerts.parse import parse_alert_email
from joblens.userjobs.store import add_user_job, finish_sync_run, owner_from_request, start_sync_run
from joblens.web.view import location_label

log = logging.getLogger("joblens.alerts")

router = APIRouter(prefix="/api", tags=["alerts"])

MAX_BYTES = 2 * 1024 * 1024
_OVERHEAD = 16 * 1024
ALLOWED_EXT = (".eml", ".txt", ".html", ".htm")


class _InMemoryParser(MultiPartParser):
    spool_max_size = 8 * 1024 * 1024  # the body is already capped


def _err(status: int, error: str, detail: str) -> JSONResponse:
    return JSONResponse({"error": error, "detail": detail}, status_code=status)


class _TooLarge(Exception):
    pass


async def _read_capped(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise _TooLarge
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise _TooLarge
        chunks.append(chunk)
    return b"".join(chunks)


async def _raw_from_request(request: Request) -> bytes | str | JSONResponse:
    ctype = request.headers.get("content-type", "").lower()
    try:
        body = await _read_capped(request, MAX_BYTES + _OVERHEAD)
    except _TooLarge:
        return _err(413, "too_large", "The email is larger than 2 MB.")
    if ctype.startswith("multipart/form-data"):

        async def stream() -> AsyncIterator[bytes]:
            yield body
            yield b""

        try:
            form = await _InMemoryParser(request.headers, stream(), max_files=1, max_fields=5).parse()
        except MultiPartException as exc:
            return _err(400, "bad_request", f"Malformed upload: {exc.message}")
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            return _err(400, "bad_request", "Send the email in a multipart field named 'file'.")
        name = (upload.filename or "").lower()
        data = await upload.read()
        await upload.close()
        if "." in name and not name.endswith(ALLOWED_EXT):
            return _err(415, "bad_request", "Upload a .eml, .txt or .html file.")
        if len(data) > MAX_BYTES:
            return _err(413, "too_large", "The email is larger than 2 MB.")
        return data
    if ctype.startswith("application/json"):
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            return _err(400, "bad_request", "Invalid JSON.")
        raw = payload.get("raw") if isinstance(payload, dict) else None
        if not isinstance(raw, str) or not raw.strip():
            return _err(400, "bad_request", 'Send JSON {"raw": "<email source or text>"}.')
        if len(raw.encode("utf-8")) > MAX_BYTES:
            return _err(413, "too_large", "The email is larger than 2 MB.")
        return raw
    return _err(415, "bad_request", 'Send multipart field "file" or JSON {"raw": ...}.')


@router.post("/alerts/import")
async def import_alert(request: Request) -> JSONResponse:
    owner = owner_from_request(request)
    if owner is None:
        return _err(401, "no_session", "No active session. Upload a resume or sign in first.")
    raw = await _raw_from_request(request)
    if isinstance(raw, JSONResponse):
        return raw
    parsed = parse_alert_email(raw)
    del raw  # nothing of the email is kept beyond the parsed job fields
    if parsed.platform is None or not parsed.jobs:
        return _err(422, "unrecognized_alert", "Not a job alert from a supported sender, or no jobs found.")
    conn = request.app.state.db
    run_id = start_sync_run(conn, owner, "gmail", parsed.platform)
    out: list[dict[str, Any]] = []
    added = 0
    try:
        for raw_job in parsed.jobs:
            if not raw_job.company_name.strip():
                continue
            title, company, loc, url = (
                raw_job.title,
                raw_job.company_name,
                raw_job.location_raw,
                raw_job.apply_url,
            )
            ext = raw_job.external_id.split(":", 1)[-1]
            res = add_user_job(conn, owner, raw_job, via="gmail", platform=parsed.platform, external_ref=ext)
            added += int(res.new_link)
            out.append(
                {
                    "job_id": res.job_id,
                    "title": title,
                    "company": company,
                    "location": location_label(loc),
                    "url": url,
                    "public": res.public,
                }
            )
    except Exception as exc:
        finish_sync_run(conn, run_id, len(parsed.jobs), added, error=type(exc).__name__)
        log.exception("alert import failed", extra={"platform": parsed.platform})
        return _err(500, "import_failed", "Could not store the jobs; try again.")
    finish_sync_run(conn, run_id, len(parsed.jobs), added)
    analytics.track(
        "alerts_imported",
        request=request,
        props={"platform": parsed.platform, "seen": len(parsed.jobs), "added": added},
    )
    return JSONResponse({"platform": parsed.platform, "seen": len(parsed.jobs), "added": added, "jobs": out})
