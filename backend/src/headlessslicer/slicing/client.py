"""File-based client of the slicer worker. See the package docstring."""

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from headlessslicer.events import EventBus
from headlessslicer.ingest.jobs import Job

REQUEST = "slice-request.json"
PROGRESS = "slice-progress.json"
RESULT = "slice-result.json"
HEARTBEAT = "slicer-worker.json"

# The worker rewrites its heartbeat every ~2 s, also while slicing.
HEARTBEAT_MAX_AGE_S = 15.0


class SliceRequest(BaseModel):
    """What to slice. Paths are relative to the job directory or absolute inside the data dir."""

    model: str = Field(description="Model file, e.g. 'source/cube.stl'.")
    machine: str = Field(description="Flattened machine profile JSON.")
    process: str = Field(description="Flattened process profile JSON.")
    filaments: list[str] = Field(min_length=1, description="Flattened filament profile JSONs.")
    thumbnail_png: str | None = Field(default=None, description="PNG to embed (3MF plate_N.png).")
    timeout_s: float | None = Field(default=None, gt=0, description="Overrides the worker default.")
    args: list[str] | None = Field(
        default=None,
        description="Extra orca-slicer options such as PreparedThreeMf.slicer_args "
        "('--slice N' picks the plate; without it the worker slices with '--slice 0').",
    )


class SliceResult(BaseModel):
    """The worker's slice-result.json (extra fields such as exit_code are kept)."""

    model_config = {"extra": "allow"}

    ok: bool
    job_id: str
    error_code: str | None = None
    error: str | None = None
    gcode: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    log_tail: list[str] = Field(default_factory=list)


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text)
    os.replace(tmp, path)  # the worker never sees a half-written request


def submit_slice(job: Job, request: SliceRequest) -> None:
    """Queue a slice (FIFO, one at a time). A queued job's progress file appears within ~1 s."""
    for stale in (RESULT, PROGRESS):
        (job.dir / stale).unlink(missing_ok=True)
    _write_atomic(job.dir / REQUEST, request.model_dump_json(exclude_none=True, indent=2))


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_progress(job: Job) -> dict[str, Any] | None:
    """state (queued|running|done|failed), queue_position (0 running, 1 next), stage, percent,
    elapsed_s; None before the worker has picked the request up."""
    return _read(job.dir / PROGRESS)


def read_result(job: Job) -> SliceResult | None:
    """The final outcome, or None while the slice is still queued or running."""
    data = _read(job.dir / RESULT)
    return SliceResult.model_validate(data) if data else None


def worker_status(data_dir: Path) -> dict[str, Any] | None:
    """The worker's heartbeat (pid, busy_job) if it is fresh, else None (not running)."""
    beat = _read(data_dir / HEARTBEAT)
    if beat and time.time() - float(beat.get("ts", 0)) <= HEARTBEAT_MAX_AGE_S:
        return beat
    return None


async def watch_slice(
    job: Job, bus: EventBus, *, interval_s: float = 0.5, event: str = "slice.progress"
) -> SliceResult:
    """Publish a ``slice.progress`` event on every change of the job's progress, until the
    result appears; return it. Cancel the task to stop watching (the slice keeps running).

    Payload: job_id, state, queue_position, stage, percent, elapsed_s, and on the last event
    ok / error_code / error. Raises ``FileNotFoundError`` if the job directory is deleted
    while the slice has no result."""
    last: dict[str, Any] | None = None
    while True:
        result = await asyncio.to_thread(read_result, job)
        progress = await asyncio.to_thread(read_progress, job)
        if progress is not None:
            progress = {k: v for k, v in progress.items() if k != "updated_at"}
            if result is not None:
                progress.update(ok=result.ok, error_code=result.error_code, error=result.error)
            if progress != last:
                bus.publish(event, progress)
                last = progress
        if result is not None:
            return result
        if not job.dir.is_dir():
            raise FileNotFoundError(job.dir)
        await asyncio.sleep(interval_s)
