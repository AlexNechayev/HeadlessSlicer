"""``GET /api/jobs/{job_id}/files/{file_id}/model``: the uploaded model for the 3D viewer."""

from pathlib import Path

import anyio
from fastapi import APIRouter, status
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from headlessslicer.api.deps import SettingsDep
from headlessslicer.api.uploads import JobId
from headlessslicer.ingest import get_job
from headlessslicer.ingest.core import load_result
from headlessslicer.ingest.models import MiB

router = APIRouter(prefix="/jobs", tags=["models"])

MAX_VIEW_BYTES = 100 * MiB
"""Larger models are refused: the viewer would not cope with them on a phone anyway."""

MEDIA_TYPES = {"stl": "model/stl", "obj": "text/plain", "3mf": "model/3mf"}


class ModelErrorBody(BaseModel):
    code: str
    message: str


def _error(code: str, message: str, http_status: int) -> JSONResponse:
    return JSONResponse({"code": code, "message": message}, status_code=http_status)


def _find(data_dir: Path, job_id: str, file_id: str) -> tuple[Path, str] | JSONResponse:
    try:
        job = get_job(data_dir, job_id)
        result = load_result(job)
    except (ValueError, FileNotFoundError, OSError):
        return _error("job_not_found", "No such job.", status.HTTP_404_NOT_FOUND)
    file = next((f for f in result.files if f.id == file_id), None)
    if file is None or file.type not in MEDIA_TYPES or not file.supported:
        return _error("file_not_found", "No such model file.", status.HTTP_404_NOT_FOUND)
    root = job.source_dir.resolve()
    path = (root / file.path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return _error("file_not_found", "No such model file.", status.HTTP_404_NOT_FOUND)
    if path.stat().st_size > MAX_VIEW_BYTES:
        return _error("too_large", "This model is too large to preview.", 413)
    return path, file.type


@router.get(
    "/{job_id}/files/{file_id}/model",
    response_class=FileResponse,
    responses={c: {"model": ModelErrorBody} for c in (404, 413)},
)
async def get_model(job_id: JobId, file_id: JobId, settings: SettingsDep):
    """The original STL, OBJ or 3MF of an uploaded file (read-only, for previewing)."""
    found = await anyio.to_thread.run_sync(_find, settings.data_dir, job_id, file_id)
    if isinstance(found, JSONResponse):
        return found
    path, kind = found
    return FileResponse(path, media_type=MEDIA_TYPES[kind], content_disposition_type="inline")
