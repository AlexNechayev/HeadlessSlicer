"""``/api/printables``: paste-link metadata lookup and its health check.

The router's lifespan owns the :class:`PrintablesClient` (``app.state.printables``), so the
app factory needs no Printables-specific code. Tests override :func:`get_printables`.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.requests import HTTPConnection

from headlessslicer.printables import (
    ErrorCode,
    PrintablesClient,
    PrintablesError,
    PrintablesHealth,
    PrintablesModel,
)

ERROR_STATUS: dict[ErrorCode, int] = {
    "invalid_url": status.HTTP_400_BAD_REQUEST,
    "not_found": status.HTTP_404_NOT_FOUND,
    "blocked": status.HTTP_503_SERVICE_UNAVAILABLE,
    "upstream_error": status.HTTP_502_BAD_GATEWAY,
}


class PrintablesErrorBody(BaseModel):
    code: ErrorCode
    message: str


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with PrintablesClient() as client:
        app.state.printables = client
        yield


router = APIRouter(prefix="/printables", tags=["printables"], lifespan=_lifespan)


def get_printables(conn: HTTPConnection) -> PrintablesClient:
    return conn.app.state.printables


PrintablesDep = Annotated[PrintablesClient, Depends(get_printables)]


@router.get(
    "/resolve",
    response_model=PrintablesModel,
    responses={code: {"model": PrintablesErrorBody} for code in set(ERROR_STATUS.values())},
)
async def resolve(printables: PrintablesDep, url: str = "") -> PrintablesModel | JSONResponse:
    """Metadata for a pasted Printables model link (or bare id). Never downloads files."""
    try:
        return await printables.resolve(url)
    except PrintablesError as exc:
        body = PrintablesErrorBody(code=exc.code, message=exc.message)
        return JSONResponse(body.model_dump(), status_code=ERROR_STATUS[exc.code])


@router.get("/health", response_model=PrintablesHealth)
async def health(printables: PrintablesDep) -> PrintablesHealth:
    """Whether the metadata lookup works right now (cached). Always HTTP 200."""
    return await printables.health()
