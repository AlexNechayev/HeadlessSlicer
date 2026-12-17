"""Request and response models of the slice job API."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from headlessslicer.overrides import JobOverrides

SliceState = Literal["queued", "running", "done", "failed"]


class SliceJobRequest(BaseModel):
    """Body of ``POST /api/jobs/{job_id}/slice``."""

    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(description="``files[].id`` of the job's ingest result.")
    plate: int | None = Field(default=None, ge=1, description="3MF projects only; default 1.")
    process: str = Field(min_length=1, description="Process preset name of the active set.")
    filament: str = Field(min_length=1, description="Filament preset name of the active set.")
    overrides: JobOverrides | None = None
    arrange: bool = Field(
        default=False, description="Re-arrange a 3MF plate that does not fit the bed."
    )


class SliceSubmitted(BaseModel):
    job_id: str
    state: SliceState
    queue_position: int | None = Field(description="0 running, 1 next, 2 after that, ...")


class SliceError(BaseModel):
    code: str
    message: str


class SliceStatus(BaseModel):
    """Progress while the slice runs, plus the outcome once it ended.

    Also the payload of the ``slice.done`` and ``slice.failed`` events.
    """

    job_id: str
    state: SliceState
    queue_position: int | None = None
    stage: str | None = None
    percent: float | None = None
    elapsed_s: float | None = None
    ok: bool | None = Field(default=None, description="None until the slice ended.")
    metadata: dict[str, Any] | None = Field(
        default=None,
        description="estimated_time_s, estimated_time, filament_mm, filament_g, layer_height, "
        "layer_count (each only when Orca reported it).",
    )
    warnings: list[str] = []
    error: SliceError | None = None
    log_tail: list[str] = []
    gcode_url: str | None = None
    log_url: str | None = None
    thumbnail_url: str | None = None
    file_id: str | None = None
    plate: int | None = None
    process: str | None = None
    filament: str | None = None
