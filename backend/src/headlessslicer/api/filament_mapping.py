"""``/api/filament-mapping``: Spoolman filament to Orca filament preset."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.requests import HTTPConnection

from headlessslicer.api.deps import DatabaseDep
from headlessslicer.api.profiles import ProfilesDep
from headlessslicer.api.spool import _service as spoolman_service
from headlessslicer.filamentmap import FilamentMappingService, MappingError, MappingStore
from headlessslicer.filamentmap.service import ActiveMapping, Mapping, MappingOverview

router = APIRouter(prefix="/filament-mapping", tags=["filament-mapping"])


class MappingPut(BaseModel):
    key: str = Field(min_length=1, max_length=300)
    preset: str | None = None
    """The Orca filament preset name; null clears the mapping."""


class MappingPutResult(BaseModel):
    key: str
    mapping: Mapping | None


class MappingErrorBody(BaseModel):
    code: str
    message: str


def get_mapping_service(
    conn: HTTPConnection, db: DatabaseDep, profiles: ProfilesDep
) -> FilamentMappingService:
    return FilamentMappingService(MappingStore(db), profiles, spoolman_service(conn))  # type: ignore[arg-type]


MappingDep = Annotated[FilamentMappingService, Depends(get_mapping_service)]


@router.get("", response_model=MappingOverview)
async def overview(service: MappingDep) -> MappingOverview:
    """Saved mappings plus suggestions for Spoolman filaments without a valid one."""
    return await service.overview()


@router.get("/active", response_model=ActiveMapping)
async def active(service: MappingDep) -> ActiveMapping:
    """The Orca preset for the active spool's filament."""
    return await service.active()


@router.put(
    "",
    response_model=MappingPutResult,
    responses={409: {"model": MappingErrorBody}, 422: {"model": MappingErrorBody}},
)
async def put_mapping(body: MappingPut, service: MappingDep) -> MappingPutResult | JSONResponse:
    try:
        mapping = await service.put(body.key, body.preset)
    except MappingError as exc:
        code = (
            status.HTTP_409_CONFLICT
            if exc.code == "no_profiles"
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        return JSONResponse({"code": exc.code, "message": exc.message}, status_code=code)
    return MappingPutResult(key=body.key, mapping=mapping)
