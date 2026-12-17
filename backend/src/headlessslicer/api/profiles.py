"""``/api/profiles``: import an Orca bundle, preview the diff, activate, list active presets."""

from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, File, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.requests import HTTPConnection

from headlessslicer.api.deps import DatabaseDep, SettingsDep
from headlessslicer.profiles import ProfileError, ProfileService
from headlessslicer.profiles.models import ActiveProfiles, ImportPreview
from headlessslicer.threemf.models import Bed

router = APIRouter(prefix="/profiles", tags=["profiles"])

ERROR_STATUS = {
    "not_found": status.HTTP_404_NOT_FOUND,
    "limit_exceeded": status.HTTP_413_CONTENT_TOO_LARGE,
    "unsafe_archive": status.HTTP_400_BAD_REQUEST,
}


class ProfileErrorBody(BaseModel):
    code: str
    message: str
    details: list[dict] = []


def get_profiles(conn: HTTPConnection, settings: SettingsDep, db: DatabaseDep) -> ProfileService:
    service = getattr(conn.app.state, "profiles", None)
    if service is None:
        service = conn.app.state.profiles = ProfileService(settings, db)
    return service


ProfilesDep = Annotated[ProfileService, Depends(get_profiles)]


def error_response(exc: ProfileError) -> JSONResponse:
    body = ProfileErrorBody(code=exc.code, message=exc.message, details=exc.details)
    code = ERROR_STATUS.get(exc.code, status.HTTP_422_UNPROCESSABLE_CONTENT)
    return JSONResponse(body.model_dump(), status_code=code)


_errors = {c: {"model": ProfileErrorBody} for c in (400, 404, 413, 422)}


@router.get("", response_model=ActiveProfiles)
async def list_active(profiles: ProfilesDep) -> ActiveProfiles:
    """Names of the active printer, process and filament presets (empty before the first import)."""
    return await profiles.active()


class BedBody(BaseModel):
    x0: float
    y0: float
    width: float
    depth: float
    height: float | None = None
    """``printable_height`` of the printer preset, when it has one."""


def _no_bed(message: str) -> JSONResponse:
    body = ProfileErrorBody(code="not_found", message=message)
    return JSONResponse(body.model_dump(), status_code=status.HTTP_404_NOT_FOUND)


@router.get("/bed", response_model=BedBody, responses=_errors)
async def get_bed(profiles: ProfilesDep) -> BedBody | JSONResponse:
    """Bed size (mm) of the active printer, from ``printable_area`` and ``printable_height``."""
    active = await profiles.active_set()
    if active is None:
        return _no_bed("No active printer profile.")
    try:
        flat = await anyio.to_thread.run_sync(active.flat, "machine")
        bed = Bed.from_printable_area(flat.get("printable_area") or [])
    except (ProfileError, KeyError, OSError, ValueError, TypeError, AttributeError):
        return _no_bed("The printer profile has no usable bed size.")
    try:
        height = float(flat.get("printable_height"))
    except (TypeError, ValueError):
        height = None
    return BedBody(x0=bed.x0, y0=bed.y0, width=bed.width, depth=bed.depth, height=height)


@router.post(
    "/import", status_code=status.HTTP_201_CREATED, response_model=ImportPreview, responses=_errors
)
async def import_bundle(
    profiles: ProfilesDep,
    bundle: Annotated[UploadFile, File(description="An .orca_printer bundle")],
    vendor: Annotated[
        UploadFile | None,
        File(description="ZIP of the vendor profile folder (<Vendor>.json and <Vendor>/)"),
    ] = None,
) -> ImportPreview | JSONResponse:
    """Stage and resolve a bundle. Returns a preview with an id; nothing is active yet."""
    try:
        return await profiles.import_bundle(bundle.file, vendor.file if vendor else None)
    except ProfileError as exc:
        return error_response(exc)


@router.get("/import/{import_id}", response_model=ImportPreview, responses=_errors)
async def get_import(import_id: str, profiles: ProfilesDep) -> ImportPreview | JSONResponse:
    """The preview of a staged import, diffed against the currently active set."""
    try:
        return await profiles.preview(import_id)
    except ProfileError as exc:
        return error_response(exc)


@router.post("/import/{import_id}/activate", response_model=ActiveProfiles, responses=_errors)
async def activate(import_id: str, profiles: ProfilesDep) -> ActiveProfiles | JSONResponse:
    """Make a staged import the active set (atomic)."""
    try:
        return await profiles.activate(import_id)
    except ProfileError as exc:
        return error_response(exc)
