"""``POST /api/jobs/{job_id}/print``: upload the sliced G-code and start the print.

Errors are ``{code, message, printer?, filename?}``: ``checklist_incomplete`` (422),
``job_not_found`` / ``slice_not_found`` (404), ``slice_not_ready`` / ``slice_failed`` (409),
``printer_busy`` / ``printer_error`` (409, with ``printer``), ``print_in_progress`` (409, a
start for this job is already running), ``printer_offline`` (503), ``upload_failed`` /
``start_failed`` (502, Moonraker's message).
"""

import asyncio
from datetime import datetime
from pathlib import Path

import anyio
from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from headlessslicer.api.deps import PrinterConnectionDep, SettingsDep
from headlessslicer.api.slices import _job, _result_file
from headlessslicer.api.uploads import JobId
from headlessslicer.moonraker import MoonrakerClient, client_from_settings
from headlessslicer.printer import NOT_CONFIGURED, PrinterSnapshot, current_snapshot
from headlessslicer.printstart import (
    PrintFailure,
    PrintStarted,
    check_state,
    gcode_name,
    upload_and_start,
)
from headlessslicer.slicejobs import load_status
from headlessslicer.slicejobs.service import read_meta

router = APIRouter(prefix="/jobs", tags=["printing"])


class Confirmed(BaseModel):
    bed_clear: bool = False
    filament_loaded: bool = False
    plate_ok: bool = False


class PrintRequest(BaseModel):
    filament_name: str | None = None
    quality_name: str | None = None
    model_name: str | None = None
    confirmed: Confirmed = Field(default_factory=Confirmed)


class PrintErrorBody(BaseModel):
    code: str
    message: str
    printer: PrinterSnapshot | None = None
    filename: str | None = None


def _error(code: str, message: str, http_status: int, **extra) -> JSONResponse:
    body = PrintErrorBody(code=code, message=message, **extra)
    return JSONResponse(body.model_dump(mode="json", exclude_none=True), status_code=http_status)


_ERRORS = {c: {"model": PrintErrorBody} for c in (404, 409, 422, 502, 503)}


@router.post(
    "/{job_id}/print",
    response_model=PrintStarted,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ERRORS,
)
async def start_print(
    job_id: JobId,
    body: PrintRequest,
    request: Request,
    settings: SettingsDep,
    connection: PrinterConnectionDep,
) -> PrintStarted | JSONResponse:
    """Start the job's finished slice on the printer, after the mandatory checklist."""
    confirmed = body.confirmed
    if not (confirmed.bed_clear and confirmed.filament_loaded and confirmed.plate_ok):
        missing = [k for k, v in confirmed.model_dump().items() if not v]
        return _error(
            "checklist_incomplete",
            f"Confirm every checklist item before printing (missing: {', '.join(missing)}).",
            422,
        )
    job = _job(settings, job_id)
    if job is None:
        return _error("job_not_found", "No such job.", 404)

    state = request.app.state
    locks: dict[str, asyncio.Lock] = state.__dict__.setdefault("print_locks", {})
    lock = locks.setdefault(job_id, asyncio.Lock())
    if lock.locked():
        return _error("print_in_progress", "A print start for this job is already running.", 409)
    async with lock:
        try:
            shared: MoonrakerClient | None = getattr(state, "moonraker_client", None)
            effective = connection.settings or settings
            if shared is None and effective.moonraker_url is None:
                raise PrintFailure("printer_offline", NOT_CONFIGURED, 503)
            check_state(current_snapshot(connection.tracker))

            slice_status = await anyio.to_thread.run_sync(load_status, job)
            if slice_status is None:
                return _error("slice_not_found", "This job has not been sliced.", 404)
            if slice_status.state == "failed":
                return _error("slice_failed", "The slice failed; nothing to print.", 409)
            if slice_status.state != "done":
                return _error("slice_not_ready", "The slice has not finished yet.", 409)
            path = await anyio.to_thread.run_sync(_result_file, job, "gcode")
            if path is None:
                return _error("slice_not_found", "The sliced G-code is missing.", 404)
            content = await anyio.to_thread.run_sync(path.read_bytes)
            meta = await anyio.to_thread.run_sync(read_meta, job)
            name = gcode_name(
                body.model_name or Path(str(meta.get("model_name") or "")).stem,
                body.quality_name or meta.get("process"),
                body.filament_name or meta.get("filament"),
                datetime.now(),
            )
            taken: set[str] = state.__dict__.setdefault("print_uploads", set())
            if shared is not None:
                return await upload_and_start(shared, content, name, taken)
            async with client_from_settings(effective) as client:
                return await upload_and_start(client, content, name, taken)
        except PrintFailure as exc:
            return _error(
                exc.code, exc.message, exc.status, printer=exc.printer, filename=exc.filename
            )
