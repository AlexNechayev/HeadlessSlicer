"""``/api/history``: job history, details and thumbnails read from Moonraker."""

from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import JSONResponse

from headlessslicer.history import (
    HistoryError,
    HistoryJobDetail,
    HistoryPage,
    HistoryService,
)
from headlessslicer.history.service import Source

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
