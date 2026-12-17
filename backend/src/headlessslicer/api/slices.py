"""``/api/jobs/{job_id}/slice``: start a slice for an uploaded job, follow it, fetch its files.

Progress arrives on ``/api/ws`` as ``slice.progress`` (job_id, state, queue_position, stage,
percent, elapsed_s) and ends with ``slice.done`` or ``slice.failed`` carrying a
:class:`SliceStatus`. ``GET .../slice`` returns the same data on demand.
"""

from pathlib import Path
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, status
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from starlette.requests import HTTPConnection

from headlessslicer.api.deps import SettingsDep
from headlessslicer.api.profiles import ProfilesDep
from headlessslicer.api.uploads import JobId
from headlessslicer.ingest import get_job
from headlessslicer.ingest.jobs import JOB_ID_RE, Job
from headlessslicer.slicejobs import (
    SliceJobError,
    SliceJobRequest,
    SliceStatus,
    SliceSubmitted,
    SliceTracker,
    load_status,
    submit_job,
)
from headlessslicer.slicejobs.service import download_name, job_file, read_meta
from headlessslicer.slicing import read_result

router = APIRouter(prefix="/jobs", tags=["slicing"])


class SliceErrorBody(BaseModel):
    code: str
    message: str
    recommendation: str | None = None
    """``"arrange"``: resend the request with ``arrange: true``."""


def get_tracker(conn: HTTPConnection) -> SliceTracker:
    return conn.app.state.job_background.tracker


TrackerDep = Annotated[SliceTracker, Depends(get_tracker)]


def _error(code: str, message: str, http_status: int, recommendation: str | None = None):
    body = SliceErrorBody(code=code, message=message, recommendation=recommendation)
    return JSONResponse(body.model_dump(exclude_none=True), status_code=http_status)


def _job(settings, job_id: str) -> Job | None:
    if not JOB_ID_RE.fullmatch(job_id):
        return None
    try:
        return get_job(settings.data_dir, job_id)
    except (ValueError, FileNotFoundError):
        return None


_ERRORS = {c: {"model": SliceErrorBody} for c in (404, 409, 422)}


@router.post(
    "/{job_id}/slice",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=SliceSubmitted,
    responses=_ERRORS,
)
async def start_slice(
    job_id: JobId,
    body: SliceJobRequest,
    settings: SettingsDep,
    profiles: ProfilesDep,
    tracker: TrackerDep,
) -> SliceSubmitted | JSONResponse:
    """Slice one model of an uploaded job with the active printer and the chosen presets."""
    job = _job(settings, job_id)
    if job is None:
        return _error("job_not_found", "No such job.", 404)
    active = await profiles.active_set()
    if active is None:
        return _error(
            "no_active_profiles", "Import and activate a profile set before slicing.", 409
        )
    try:
        submitted = await anyio.to_thread.run_sync(submit_job, job, body, active, settings)
    except SliceJobError as exc:
        return _error(exc.code, exc.message, exc.status, exc.recommendation)
    tracker.watch(job)
    return submitted


@router.get(
    "/{job_id}/slice",
    response_model=SliceStatus,
    response_model_exclude_none=True,
    responses=_ERRORS,
)
async def get_slice(job_id: JobId, settings: SettingsDep) -> SliceStatus | JSONResponse:
    """Progress of the job's slice, or its result (metadata, warnings, error, file links)."""
    job = _job(settings, job_id)
    if job is None:
        return _error("job_not_found", "No such job.", 404)
    found = await anyio.to_thread.run_sync(load_status, job)
    if found is None:
        return _error("slice_not_found", "This job has not been sliced.", 404)
    return found


def _result_file(job: Job | None, kind: str) -> Path | None:
    """The file of a finished slice; None unless the worker's result names it."""
    result = read_result(job) if job is not None else None
    if job is None or result is None:
        return None
    if kind == "log":
        return job_file(job, (result.model_extra or {}).get("log"))
    if not result.ok:
        return None
    if kind == "gcode":
        return job_file(job, result.gcode)
    return job_file(job, (read_meta(job)).get("thumbnail"))


async def _serve(settings, job_id: str, kind: str, media_type: str, filename: str | None = None):
    job = _job(settings, job_id)
    path = await anyio.to_thread.run_sync(_result_file, job, kind)
    if path is None:
        return _error("file_not_found", f"No {kind} for this job.", 404)
    name = filename or None
    if kind == "gcode" and job is not None:
        name = download_name(job)
    return FileResponse(path, media_type=media_type, filename=name)


@router.get("/{job_id}/gcode", responses=_ERRORS, response_class=FileResponse)
async def download_gcode(job_id: JobId, settings: SettingsDep):
    """The sliced G-code as an attachment (404 until the slice succeeded)."""
    return await _serve(settings, job_id, "gcode", "text/plain; charset=utf-8")


@router.get("/{job_id}/log", responses=_ERRORS, response_class=FileResponse)
async def download_log(job_id: JobId, settings: SettingsDep):
    """Orca's log of the slice, as plain text."""
    return await _serve(settings, job_id, "log", "text/plain; charset=utf-8")


@router.get("/{job_id}/thumbnail", responses=_ERRORS, response_class=FileResponse)
async def download_thumbnail(job_id: JobId, settings: SettingsDep):
    """The plate preview of a 3MF project (PNG), when the slice succeeded and one exists."""
    return await _serve(settings, job_id, "thumbnail", "image/png")
