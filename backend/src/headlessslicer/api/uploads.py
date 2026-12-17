"""``/api/uploads`` and ``/api/jobs``: model upload (multipart) and stored ingest results.

The multipart body is parsed incrementally from the request stream and every file part is
written to disk chunk by chunk, so memory use stays flat regardless of upload size and the
per-file limit (``HS_MAX_UPLOAD_MB``) aborts the request as soon as it is exceeded. Any
failure, including a client disconnect, deletes the job directory.

LAN-only and unauthenticated like the rest of the API (see ``backend/README.md``).
"""

import logging
import re
import shutil
from contextlib import ExitStack
from pathlib import Path
from typing import Annotated

import anyio
from fastapi import APIRouter, Request, status
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel
from python_multipart.multipart import MultipartParser, parse_options_header

from headlessslicer.api.deps import SettingsDep
from headlessslicer.ingest import (
    FileTooLargeError,
    IncomingFile,
    IngestError,
    IngestLimits,
    IngestResult,
    LimitExceededError,
    TooManyFilesError,
    UnsafeArchiveError,
    UnsupportedUploadError,
    check_upload_name,
    create_job,
    delete_job,
    get_job,
    ingest,
    load_result,
)
from headlessslicer.ingest.jobs import JOB_ID_RE, Job
from headlessslicer.threemf import ThreeMfError, extract_thumbnails

log = logging.getLogger(__name__)

router = APIRouter(tags=["uploads"])

UPLOAD_SUBDIR = "upload"  # transient: raw parts while the request is being received


class ErrorBody(BaseModel):
    code: str
    message: str
    filename: str | None = None


class InvalidUploadError(IngestError):
    """The request is not a usable multipart upload (HTTP 400)."""

    code = "invalid_request"


def status_for(exc: IngestError) -> int:
    if isinstance(exc, UnsupportedUploadError):
        return status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
    if isinstance(exc, LimitExceededError):
        return status.HTTP_413_CONTENT_TOO_LARGE
    if isinstance(exc, UnsafeArchiveError):
        return status.HTTP_422_UNPROCESSABLE_CONTENT
    return status.HTTP_400_BAD_REQUEST


def error_response(code: str, message: str, http_status: int, filename: str | None = None):
    body = ErrorBody(code=code, message=message, filename=filename)
    return JSONResponse(body.model_dump(exclude_none=True), status_code=http_status)


_ERROR_RESPONSES = {code: {"model": ErrorBody} for code in (400, 413, 415, 422)}


class _PartWriter:
    """Callbacks for python-multipart: stream each file part into ``directory``."""

    def __init__(self, directory: Path, limits: IngestLimits) -> None:
        self.directory = directory
        self.limits = limits
        self.stack = ExitStack()
        self.saved: list[tuple[str, Path]] = []
        self._headers: dict[bytes, bytes] = {}
        self._field = b""
        self._value = b""
        self._out = None
        self._name = ""
        self._written = 0

    def close(self) -> None:
        self.stack.close()

    # header callbacks
    def on_part_begin(self) -> None:
        self._headers = {}
        self._out = None

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        self._field += data[start:end]

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        self._value += data[start:end]

    def on_header_end(self) -> None:
        self._headers[self._field.lower()] = self._value
        self._field = self._value = b""

    def on_headers_finished(self) -> None:
        disposition = self._headers.get(b"content-disposition")
        if disposition is None:
            return
        _, params = parse_options_header(disposition)
        raw = params.get(b"filename")
        if raw is None:
            return  # a plain form field: ignored
        name = raw.decode("utf-8", errors="replace")
        check_upload_name(name)
        if len(self.saved) >= self.limits.max_files:
            raise TooManyFilesError(
                f"more than {self.limits.max_files} files in this job", filename=name
            )
        path = self.directory / str(len(self.saved))
        self._out = self.stack.enter_context(path.open("xb"))
        self.saved.append((name, path))
        self._name = name
        self._written = 0

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        if self._out is None:
            return
        self._written += end - start
        if self._written > self.limits.max_upload_bytes:
            mb = self.limits.max_upload_bytes // (1024 * 1024)
            raise FileTooLargeError(f"{self._name} is larger than {mb} MB", filename=self._name)
        self._out.write(data[start:end])

    def on_part_end(self) -> None:
        if self._out is not None:
            self._out.close()
            self._out = None


async def _receive(request: Request, job: Job, limits: IngestLimits) -> list[tuple[str, Path]]:
    content_type = request.headers.get("content-type", "")
    mime, params = parse_options_header(content_type.encode("latin-1"))
    boundary = params.get(b"boundary")
    if mime != b"multipart/form-data" or not boundary:
        raise InvalidUploadError("Expected a multipart/form-data upload.")
    directory = job.dir / UPLOAD_SUBDIR
    directory.mkdir()
    writer = _PartWriter(directory, limits)
    parser = MultipartParser(
        boundary,
        callbacks={
            "on_part_begin": writer.on_part_begin,
            "on_header_field": writer.on_header_field,
            "on_header_value": writer.on_header_value,
            "on_header_end": writer.on_header_end,
            "on_headers_finished": writer.on_headers_finished,
            "on_part_data": writer.on_part_data,
            "on_part_end": writer.on_part_end,
        },
    )
    try:
        async for chunk in request.stream():
            parser.write(chunk)
        parser.finalize()
    except IngestError:
        raise
    except ValueError as exc:  # python-multipart's MultipartParseError subclasses ValueError
        raise InvalidUploadError(f"Malformed multipart body: {exc}") from exc
    finally:
        writer.close()
    if not writer.saved:
        raise InvalidUploadError("No files were uploaded. Send them as multipart 'files' parts.")
    return writer.saved


def _run_ingest(saved: list[tuple[str, Path]], job: Job, limits: IngestLimits) -> IngestResult:
    with ExitStack() as stack:
        incoming = [
            IncomingFile(name, stack.enter_context(path.open("rb"))) for name, path in saved
        ]
        result = ingest(job, incoming, limits)
    shutil.rmtree(job.dir / UPLOAD_SUBDIR, ignore_errors=True)
    return result


@router.post(
    "/uploads",
    response_model=IngestResult,
    responses=_ERROR_RESPONSES,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "files": {
                                "type": "array",
                                "items": {"type": "string", "format": "binary"},
                            }
                        },
                    }
                }
            },
        }
    },
)
async def upload(request: Request, settings: SettingsDep) -> IngestResult | JSONResponse:
    """Upload one or more STL/3MF/OBJ/ZIP files; returns the job id and the models found."""
    limits = IngestLimits.from_settings(settings)
    job = create_job(settings.data_dir)
    try:
        saved = await _receive(request, job, limits)
        # shielded: finishing (or failing) ingest must not be cut short half-way
        result = await anyio.to_thread.run_sync(_run_ingest, saved, job, limits)
    except IngestError as exc:
        await _cleanup(job)
        log.info("upload rejected", extra={"code": exc.code, "upload_filename": exc.filename})
        return error_response(exc.code, exc.message, status_for(exc), exc.filename)
    except BaseException:  # client disconnect, cancellation, bug: leave nothing behind
        await _cleanup(job)
        raise
    return result


async def _cleanup(job: Job) -> None:
    with anyio.CancelScope(shield=True):
        await anyio.to_thread.run_sync(delete_job, job)


def _find_job(settings, job_id: str) -> Job | None:
    if not JOB_ID_RE.fullmatch(job_id):
        return None
    try:
        return get_job(settings.data_dir, job_id)
    except (ValueError, FileNotFoundError):
        return None


def _not_found(job_id: str) -> JSONResponse:
    return error_response("job_not_found", "No such job.", status.HTTP_404_NOT_FOUND)


JobId = Annotated[str, PathParam(max_length=64)]


@router.get(
    "/jobs/{job_id}",
    response_model=IngestResult,
    responses={404: {"model": ErrorBody}},
)
async def get_job_result(job_id: JobId, settings: SettingsDep) -> IngestResult | JSONResponse:
    """The stored ingest result of a job."""
    job = _find_job(settings, job_id)
    if job is None:
        return _not_found(job_id)
    try:
        return await anyio.to_thread.run_sync(load_result, job)
    except (FileNotFoundError, ValueError):  # no result yet (upload still running) or damaged
        return _not_found(job_id)


@router.delete("/jobs/{job_id}", status_code=204, responses={404: {"model": ErrorBody}})
async def delete_job_endpoint(job_id: JobId, settings: SettingsDep) -> Response:
    """Delete a job and everything stored for it."""
    job = _find_job(settings, job_id)
    if job is None:
        return _not_found(job_id)
    await anyio.to_thread.run_sync(delete_job, job)
    return Response(status_code=204)


THUMB_CACHE_DIR = (
    "plate_thumbs"  # <job>/plate_thumbs/<file_id>/plate_N.png, filled on first request
)
_FILE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _plate_thumbnail(job: Job, file_id: str, n: int, limits: IngestLimits) -> Path | None:
    result = load_result(job)
    model = next((f for f in result.files if f.id == file_id), None)
    if model is None or model.three_mf is None:
        return None
    plate = next((p for p in model.three_mf.plates if p.index == n), None)
    if plate is None or not plate.thumbnail:
        return None
    base = job.source_dir.resolve()
    source = (base / model.path).resolve()
    if not source.is_relative_to(base) or not source.is_file():
        return None
    cache = job.dir / THUMB_CACHE_DIR / file_id
    target = cache / f"plate_{n}.png"
    if target.is_file():
        return target
    try:
        found = extract_thumbnails(source, cache, limits)
    except (ThreeMfError, OSError):
        return None
    return found.get(n)


@router.get(
    "/jobs/{job_id}/files/{file_id}/plates/{n}/thumbnail",
    response_class=FileResponse,
    responses={200: {"content": {"image/png": {}}}, 404: {"model": ErrorBody}},
)
async def get_plate_thumbnail(
    job_id: JobId,
    file_id: Annotated[str, PathParam(max_length=64)],
    n: Annotated[int, PathParam(ge=1, le=10000)],
    settings: SettingsDep,
) -> Response:
    """The preview PNG of plate ``n`` of an uploaded 3MF (404 when there is none)."""
    job = _find_job(settings, job_id)
    if job is None:
        return _not_found(job_id)
    missing = error_response("thumbnail_not_found", "No thumbnail for this plate.", 404)
    if not _FILE_ID_RE.fullmatch(file_id):
        return missing
    limits = IngestLimits.from_settings(settings)
    try:
        path = await anyio.to_thread.run_sync(_plate_thumbnail, job, file_id, n, limits)
    except (FileNotFoundError, ValueError):
        return _not_found(job_id)
    if path is None:
        return missing
    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400, immutable"},
    )
