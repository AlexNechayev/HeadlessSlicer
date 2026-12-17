"""``/api/history``: job history, details and thumbnails read from Moonraker."""

from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from headlessslicer.api.deps import PrinterConnectionDep, SettingsDep
from headlessslicer.api.prints import Confirmed, PrintErrorBody
from headlessslicer.history import (
    HistoryError,
    HistoryJobDetail,
    HistoryPage,
    HistoryService,
)
from headlessslicer.history.service import Source
from headlessslicer.moonraker import (
    MoonrakerAPIError,
    MoonrakerError,
    MoonrakerUnreachableError,
    client_from_settings,
)
from headlessslicer.printer import NOT_CONFIGURED, current_snapshot
from headlessslicer.printstart import (
    PrintFailure,
    PrintStarted,
    check_state,
    require_checklist,
    start_existing,
)

router = APIRouter(prefix="/history", tags=["history"])

THUMBNAIL_CACHE = "public, max-age=3600"


def _service(request: Request) -> HistoryService:
    state = request.app.state
    if getattr(state, "history_service", None) is None:
        state.history_service = HistoryService(state)
    return state.history_service


def _error(exc: HistoryError) -> JSONResponse:
    return JSONResponse({"code": exc.code, "message": exc.message}, status_code=exc.status)


@router.get("", response_model=HistoryPage)
async def list_history(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    source: Source = "all",
) -> Any:
    try:
        return await _service(request).list(limit=limit, offset=offset, source=source)
    except HistoryError as exc:
        return _error(exc)


@router.get("/totals")
async def history_totals(request: Request) -> Any:
    try:
        return await _service(request).totals()
    except HistoryError as exc:
        return _error(exc)


@router.get("/thumbnail")
async def history_thumbnail(request: Request, path: str) -> Any:
    try:
        thumb = await _service(request).thumbnail(path)
    except HistoryError as exc:
        return _error(exc)
    return Response(
        thumb.content, media_type=thumb.media_type, headers={"Cache-Control": THUMBNAIL_CACHE}
    )


@router.get("/{job_uid}", response_model=HistoryJobDetail)
async def history_detail(request: Request, job_uid: str) -> Any:
    try:
        return await _service(request).detail(job_uid)
    except HistoryError as exc:
        return _error(exc)


class ReprintRequest(BaseModel):
    confirmed: Confirmed = Confirmed()


@router.post(
    "/{job_uid}/reprint",
    response_model=PrintStarted,
    status_code=status.HTTP_202_ACCEPTED,
    responses={c: {"model": PrintErrorBody} for c in (404, 409, 422, 502, 503)},
)
async def reprint(
    job_uid: str,
    body: ReprintRequest,
    request: Request,
    settings: SettingsDep,
    connection: PrinterConnectionDep,
) -> Any:
    """Start a past job's G-code, still on the printer, after the checklist and busy checks.

    Errors: ``checklist_incomplete`` 422, ``job_not_found`` 404, ``file_missing`` 409, and
    ``printer_busy|printer_error|printer_offline|start_failed`` as for ``/jobs/{id}/print``.
    """

    def fail(code: str, message: str, http_status: int, **extra: Any) -> JSONResponse:
        payload = PrintErrorBody(code=code, message=message, **extra)
        return JSONResponse(payload.model_dump(mode="json", exclude_none=True), http_status)

    try:
        require_checklist(body.confirmed.model_dump())
        effective = connection.settings or settings
        if effective.moonraker_url is None:
            raise PrintFailure("printer_offline", NOT_CONFIGURED, 503)
        check_state(current_snapshot(connection.tracker))
        async with client_from_settings(effective) as client:
            try:
                job = await client.history_job(job_uid)
            except MoonrakerAPIError as exc:
                if exc.status != 404:
                    raise
                raise PrintFailure("job_not_found", "No such history job.", 404) from exc
            except (ValueError, TypeError, KeyError) as exc:  # Moonraker: "job": null
                raise PrintFailure("job_not_found", "No such history job.", 404) from exc
            path = job.filename
            if path not in {e.path for e in await client.list_files("gcodes")}:
                raise PrintFailure("file_missing", "The G-code was deleted from the printer.", 409)
            return await start_existing(client, path)
    except PrintFailure as exc:
        return fail(exc.code, exc.message, exc.status, printer=exc.printer, filename=exc.filename)
    except MoonrakerUnreachableError:
        return fail("printer_offline", "Moonraker is unreachable.", 503)
    except MoonrakerError as exc:
        return fail("moonraker_error", getattr(exc, "message", None) or str(exc), 502)
