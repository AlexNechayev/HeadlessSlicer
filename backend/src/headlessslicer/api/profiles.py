"""``/api/profiles``: import an Orca bundle, preview the diff, activate, list active presets."""

from typing import Annotated

from fastapi import APIRouter, Depends, File, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.requests import HTTPConnection

from headlessslicer.api.deps import DatabaseDep, SettingsDep
from headlessslicer.profiles import ProfileError, ProfileService
from headlessslicer.profiles.models import ActiveProfiles, ImportPreview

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
