"""Blocking helpers behind the slice endpoints (run them in a worker thread)."""

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from headlessslicer.config import Settings
from headlessslicer.ingest import IngestError, IngestLimits, IngestResult, load_result
from headlessslicer.ingest.jobs import Job
from headlessslicer.overrides import write_derived_process
from headlessslicer.profiles.errors import NotFoundError
from headlessslicer.profiles.store import ProfileSet
from headlessslicer.slicejobs.errors import SliceJobError
from headlessslicer.slicejobs.models import (
    SliceError,
    SliceJobRequest,
    SliceState,
    SliceStatus,
    SliceSubmitted,
)
from headlessslicer.slicing import SliceRequest, read_progress, read_result, submit_slice
from headlessslicer.slicing.client import PROGRESS, REQUEST, RESULT
from headlessslicer.threemf import (
    Bed,
    ObjectTooLargeError,
    PlateNotFoundError,
    ThreeMfError,
    extract_thumbnails,
    prepare_3mf,
)

META = "slice-job.json"
SLICEABLE = {"stl", "obj", "3mf"}
# A request without result older than this is a slice nobody is working on (worker lost it).
STALE_REQUEST_S = 6 * 3600


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_meta(job: Job) -> dict[str, Any]:
    """What ``submit_job`` recorded: file_id, model_name, plate, presets, warnings, thumbnail."""
    return _read_json(job.dir / META) or {}


def is_in_flight(job_dir: Path, now: float | None = None) -> bool:
    """True while a slice was requested and has no result yet (queued or running)."""
    now = time.time() if now is None else now
    try:
        age = now - (job_dir / REQUEST).stat().st_mtime
    except OSError:
        return False
    if (job_dir / RESULT).exists() or age > STALE_REQUEST_S:
        return False
    progress = _read_json(job_dir / PROGRESS)
    # no progress file yet: the worker has not noticed the request (busy, or restarting)
    return progress is None or progress.get("state") in ("queued", "running")


def _queue_position(job: Job) -> int:
    progress = read_progress(job)
    if progress and isinstance(progress.get("queue_position"), int):
        return progress["queue_position"]
    others = sum(
        1 for d in job.dir.parent.iterdir() if d != job.dir and d.is_dir() and is_in_flight(d)
    )
    return others + 1  # the worker (FIFO) has not published a position yet


def _model_path(job: Job, relative: str) -> Path:
    path = (job.source_dir / relative).resolve()
    if not path.is_relative_to(job.source_dir.resolve()) or not path.is_file():
        raise SliceJobError("file_not_found", "The model file is no longer on disk.", 404)
    return path


def _preset(profiles: ProfileSet, kind: str, name: str | None = None) -> Path:
    try:
        return profiles.preset_path(kind, name)  # type: ignore[arg-type]
    except NotFoundError as exc:
        raise SliceJobError("preset_not_found", exc.message, 404) from exc


def submit_job(
    job: Job, body: SliceJobRequest, profiles: ProfileSet, settings: Settings
) -> SliceSubmitted:
    """Validate, prepare and queue a slice. Raises :class:`SliceJobError`."""
    try:
        ingested: IngestResult = load_result(job)
    except (OSError, ValueError) as exc:
        raise SliceJobError("job_not_found", "No such job.", 404) from exc
    model = next((f for f in ingested.files if f.id == body.file_id), None)
    if model is None:
        raise SliceJobError("file_not_found", f"No file {body.file_id!r} in this job.", 404)
    if not model.supported or model.type not in SLICEABLE:
        raise SliceJobError(
            "unsupported_file",
            model.reason or f"{model.name} ({model.type}) can't be sliced.",
            422,
        )
    if is_in_flight(job.dir):
        raise SliceJobError("slice_in_progress", "This job is already being sliced.", 409)
    source = _model_path(job, model.path)

    machine = _preset(profiles, "machine")
    process_base = _preset(profiles, "process", body.process)
    filament = _preset(profiles, "filament", body.filament)
    try:
        flat = json.loads(machine.read_text("utf-8"))
        bed = Bed.from_printable_area(flat["printable_area"], flat.get("bed_exclude_area"))
    except (KeyError, ValueError, OSError) as exc:
        raise SliceJobError(
            "invalid_machine_profile", "The active printer profile has no usable bed.", 422
        ) from exc

    process = write_derived_process(
        job.dir, process_base, body.overrides, profiles.summary().printer.default_bed_type
    )
    warnings: list[str] = []
    args: list[str] | None = None
    thumbnail: str | None = None
    plate = body.plate
    if model.type == "3mf":
        plate = plate or 1
        try:
            prepared = prepare_3mf(
                source, job.dir / "prepared.3mf", plate, bed=bed, arrange=body.arrange,
                limits=IngestLimits.from_settings(settings),
            )  # fmt: skip
        except PlateNotFoundError as exc:
            raise SliceJobError("plate_not_found", exc.message, 404) from exc
        except ObjectTooLargeError as exc:
            raise SliceJobError("object_too_large", exc.message, 422) from exc
        except (ThreeMfError, IngestError) as exc:
            raise SliceJobError(exc.code, exc.message, 422) from exc
        if prepared.fit and prepared.fit.status == "does_not_fit" and not body.arrange:
            raise SliceJobError(
                "plate_does_not_fit",
                prepared.fit.message or "The plate layout does not fit the bed.",
                422,
                recommendation="arrange",
            )
        warnings = prepared.warnings
        args = prepared.slicer_args
        model_ref = "prepared.3mf"
        thumbnail = _thumbnail(source, job, prepared.plate or 1, settings)
        plate = prepared.plate
    else:
        plate = None
        model_ref = f"source/{model.path}"

    request = SliceRequest(
        model=model_ref,
        machine=str(machine),
        process=str(process),
        filaments=[str(filament)],
        thumbnail_png=thumbnail,
        args=args,
    )
    meta = {
        "file_id": model.id, "model_name": model.name, "plate": plate,
        "process": body.process, "filament": body.filament,
        "warnings": warnings, "thumbnail": thumbnail,
    }  # fmt: skip
    tmp = job.dir / f".{META}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(meta))
    os.replace(tmp, job.dir / META)
    submit_slice(job, request)
    return SliceSubmitted(job_id=job.id, state="queued", queue_position=_queue_position(job))


def _thumbnail(source: Path, job: Job, plate: int, settings: Settings) -> str | None:
    try:
        found = extract_thumbnails(source, job.dir / "thumbs", IngestLimits.from_settings(settings))
    except Exception:  # noqa: BLE001 - a missing preview never blocks a slice
        return None
    path = found.get(plate)
    return str(path.relative_to(job.dir)) if path else None


def job_file(job: Job, relative: str | None) -> Path | None:
    """A file the worker or we recorded for the job, only if it is a regular file inside the
    job directory (the names come from JSON files, so don't trust them)."""
    if not relative or not isinstance(relative, str):
        return None
    base = job.dir.resolve()
    path = (base / relative).resolve()
    return path if path.is_relative_to(base) and path.is_file() else None


_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def download_name(job: Job) -> str:
    meta = read_meta(job)
    stem = Path(str(meta.get("model_name") or "model")).stem
    return (_SAFE_NAME.sub("_", stem).strip("._") or "model") + ".gcode"


def load_status(job: Job) -> SliceStatus | None:
    """Progress or outcome of the job's slice; None if it was never sliced."""
    meta = read_meta(job)
    progress = read_progress(job)
    result = read_result(job)
    if progress is None and result is None and not (job.dir / REQUEST).exists():
        return None
    state: SliceState = (progress or {}).get("state") or "queued"
    if result is not None:
        state = "done" if result.ok else "failed"
    prefix = f"/api/jobs/{job.id}"
    status = SliceStatus(
        job_id=job.id,
        state=state,
        queue_position=(progress or {}).get("queue_position"),
        stage=(progress or {}).get("stage"),
        percent=(progress or {}).get("percent"),
        elapsed_s=(progress or {}).get("elapsed_s"),
        file_id=meta.get("file_id"),
        plate=meta.get("plate"),
        process=meta.get("process"),
        filament=meta.get("filament"),
        warnings=list(meta.get("warnings") or []),
    )
    if result is None:
        return status
    status.ok = result.ok
    status.warnings += result.warnings
    status.percent = 100
    status.queue_position = None
    status.log_tail = result.log_tail
    if job_file(job, (result.model_extra or {}).get("log")):
        status.log_url = f"{prefix}/log"
    if result.ok:
        status.metadata = result.metadata
        if job_file(job, result.gcode):
            status.gcode_url = f"{prefix}/gcode"
        if job_file(job, meta.get("thumbnail")):
            status.thumbnail_url = f"{prefix}/thumbnail"
    else:
        status.error = SliceError(
            code=result.error_code or "slice_failed", message=result.error or "The slice failed."
        )
    return status
