"""Read-only history, metadata and thumbnails from Moonraker.

Never writes to the printer. A stored connection (settings) is preferred over the
environment; the HTTP client is short-lived per request, and the file listing used for
``file_exists`` is cached briefly so a page of N jobs costs one ``list_files`` call.
"""

import mimetypes
import posixpath
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, ValidationError

from headlessslicer.config import Settings
from headlessslicer.moonraker import (
    FileMetadata,
    MoonrakerAPIError,
    MoonrakerClient,
    MoonrakerUnreachableError,
    client_from_settings,
)
from headlessslicer.moonraker import HistoryJob as MoonrakerJob

SOURCE_FOLDER = "headlessslicer"
FILES_TTL_S = 5.0
MAX_SCAN = 5000
SCAN_CHUNK = 200

Source = Literal["all", "headlessslicer"]
_STATUS_MAP = {
    "completed": "completed",
    "cancelled": "cancelled",
    "error": "error",
    "in_progress": "in_progress",
    "interrupted": "interrupted",
    "server_exit": "interrupted",
    "klippy_shutdown": "error",
    "klippy_disconnect": "error",
}


class HistoryError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class HistoryJobSummary(BaseModel):
    id: str
    file_name: str
    display_name: str
    status: str
    start_time: float
    end_time: float | None = None
    print_duration: float
    total_duration: float
    filament_used_mm: float
    filament_used_g: float | None = None
    thumbnail_url: str | None = None
    file_exists: bool


class JobMetadata(BaseModel):
    slicer: str | None = None
    slicer_version: str | None = None
    layer_height: float | None = None
    first_layer_height: float | None = None
    layer_count: int | None = None
    object_height: float | None = None
    estimated_time: float | None = None
    filament_name: str | None = None
    filament_type: str | None = None
    filament_total_mm: float | None = None
    filament_weight_total_g: float | None = None
    size: int | None = None


class HistoryJobDetail(HistoryJobSummary):
    metadata: JobMetadata


class HistoryPage(BaseModel):
    jobs: list[HistoryJobSummary]
    total: int
    limit: int
    offset: int


class Thumbnail(BaseModel):
    content: bytes
    media_type: str


def thumbnail_url(path: str) -> str:
    return f"/api/history/thumbnail?path={quote(path, safe='/')}"


def validate_gcode_path(path: str) -> str:
    """A normalised path relative to the ``gcodes`` root, or :class:`HistoryError`."""
    bad = (
        not path
        or len(path) > 1024
        or "\x00" in path
        or "\\" in path
        or path.startswith("/")
        or path.startswith("~")
    )
    parts = path.split("/")
    if bad or any(p in ("", ".", "..") for p in parts) or ":" in parts[0]:
        raise HistoryError(400, "invalid_path", "Path must be relative to the gcodes root.")
    return path


def _to_summary(job: MoonrakerJob, exists: bool) -> HistoryJobSummary:
    meta = job.metadata
    grams = None
    if meta.filament_weight_total and meta.filament_total and job.filament_used:
        grams = round(job.filament_used / meta.filament_total * meta.filament_weight_total, 2)
    base = posixpath.basename(job.filename)
    return HistoryJobSummary(
        id=job.job_id,
        file_name=job.filename,
        display_name=posixpath.splitext(base)[0] or base,
        status=_STATUS_MAP.get(job.status, "interrupted"),
        start_time=job.start_time,
        end_time=job.end_time,
        print_duration=job.print_duration,
        total_duration=job.total_duration,
        filament_used_mm=job.filament_used,
        filament_used_g=grams,
        thumbnail_url=thumbnail_url(job.filename) if meta.thumbnails else None,
        file_exists=exists,
    )


def _metadata(meta: FileMetadata) -> JobMetadata:
    return JobMetadata(
        slicer=meta.slicer,
        slicer_version=meta.slicer_version,
        layer_height=meta.layer_height,
        first_layer_height=meta.first_layer_height,
        layer_count=meta.layer_count,
        object_height=meta.object_height,
        estimated_time=meta.estimated_time,
        filament_name=meta.filament_name,
        filament_type=meta.filament_type,
        filament_total_mm=meta.filament_total,
        filament_weight_total_g=meta.filament_weight_total,
        size=meta.size,
    )


class HistoryService:
    def __init__(self, app_state: Any, *, files_ttl: float = FILES_TTL_S) -> None:
        self._state = app_state
        self._files_ttl = files_ttl
        self._files: tuple[float, frozenset[str]] | None = None

    def _settings(self) -> Settings:
        connection = getattr(self._state, "printer_connection", None)
        return getattr(connection, "settings", None) or self._state.settings

    async def _call[T](self, fn: Callable[[MoonrakerClient], Awaitable[T]]) -> T:
        settings = self._settings()
        if settings.moonraker_url is None:
            raise HistoryError(503, "printer_offline", "Moonraker is not configured.")
        try:
            async with client_from_settings(settings) as client:
                return await fn(client)
        except MoonrakerUnreachableError as exc:
            raise HistoryError(503, "printer_offline", "Moonraker is unreachable.") from exc
        except MoonrakerAPIError as exc:
            if exc.status == 404:
                raise HistoryError(404, "not_found", exc.message) from exc
            raise HistoryError(502, "moonraker_error", exc.message) from exc

    async def _existing_files(self, client: MoonrakerClient) -> frozenset[str] | None:
        now = time.monotonic()
        if self._files and now - self._files[0] < self._files_ttl:
            return self._files[1]
        try:
            paths = frozenset(entry.path for entry in await client.list_files("gcodes"))
        except MoonrakerAPIError:
            return None  # fall back to Moonraker's own ``exists`` flag
        self._files = (now, paths)
        return paths

    async def list(self, *, limit: int, offset: int, source: Source) -> HistoryPage:
        async def run(client: MoonrakerClient) -> tuple[list[MoonrakerJob], int]:
            if source == "all":
                page = await client.list_history(limit=limit, start=offset)
                return page.jobs, page.count
            matched: list[MoonrakerJob] = []
            start = 0
            while start < MAX_SCAN:
                page = await client.list_history(limit=SCAN_CHUNK, start=start)
                matched += [j for j in page.jobs if j.filename.startswith(f"{SOURCE_FOLDER}/")]
                start += SCAN_CHUNK
                if start >= page.count or not page.jobs:
                    break
            return matched[offset : offset + limit], len(matched)

        async def with_files(client: MoonrakerClient) -> HistoryPage:
            jobs, total = await run(client)
            files = await self._existing_files(client)
            return HistoryPage(
                jobs=[
                    _to_summary(j, j.exists if files is None else j.filename in files) for j in jobs
                ],
                total=total,
                limit=limit,
                offset=offset,
            )

        return await self._call(with_files)

    async def detail(self, uid: str) -> HistoryJobDetail:
        async def run(client: MoonrakerClient) -> HistoryJobDetail:
            try:
                job = await client.history_job(uid)
            except (ValidationError, TypeError, KeyError) as exc:  # Moonraker: "job": null
                raise HistoryError(404, "job_not_found", "No such history job.") from exc
            files = await self._existing_files(client)
            summary = _to_summary(job, job.exists if files is None else job.filename in files)
            return HistoryJobDetail(**summary.model_dump(), metadata=_metadata(job.metadata))

        try:
            return await self._call(run)
        except HistoryError as exc:
            if exc.code == "not_found":
                raise HistoryError(404, "job_not_found", "No such history job.") from exc
            raise

    async def totals(self) -> dict[str, Any]:
        async def run(client: MoonrakerClient) -> dict[str, Any]:
            result = await client.request("GET", "/server/history/totals")
            totals = result.get("job_totals", result) if isinstance(result, dict) else {}
            return dict(totals)

        return await self._call(run)

    async def thumbnail(self, path: str) -> Thumbnail:
        path = validate_gcode_path(path)

        async def run(client: MoonrakerClient) -> Thumbnail:
            meta = await client.file_metadata(path)
            if not meta.thumbnails:
                raise HistoryError(404, "thumbnail_not_found", "No thumbnail for this file.")
            best = max(meta.thumbnails, key=lambda t: t.width * t.height)
            directory = posixpath.dirname(path)
            rel = best.relative_path
            if not rel or any(p in ("", ".", "..") for p in rel.split("/")) or rel.startswith("/"):
                raise HistoryError(404, "thumbnail_not_found", "No thumbnail for this file.")
            full = posixpath.join(directory, rel) if directory else rel
            content = await client.download_file(full)
            media = mimetypes.guess_type(rel)[0] or "image/png"
            return Thumbnail(content=content, media_type=media)

        try:
            return await self._call(run)
        except HistoryError as exc:
            if exc.code == "not_found":
                raise HistoryError(
                    404, "thumbnail_not_found", "No thumbnail for this file."
                ) from exc
            raise
