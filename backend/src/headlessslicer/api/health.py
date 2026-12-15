"""``GET /api/health``: liveness plus a database check, for Docker and the PWA."""

from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel

from headlessslicer import __version__
from headlessslicer.api.deps import DatabaseDep

router = APIRouter()


class DatabaseHealth(BaseModel):
    reachable: bool
    schema_version: int | None = None


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    database: DatabaseHealth


@router.get(
    "/health",
    response_model=Health,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": Health}},
)
async def health(db: DatabaseDep, response: Response) -> Health:
    """Report the API version and whether SQLite answers. 503 when it does not."""
    reachable = await db.ping()
    database = DatabaseHealth(
        reachable=reachable,
        schema_version=await db.schema_version() if reachable else None,
    )
    if not reachable:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Health(status="ok" if reachable else "degraded", version=__version__, database=database)
