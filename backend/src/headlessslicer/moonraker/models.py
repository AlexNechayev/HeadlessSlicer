"""Pydantic models for the Moonraker HTTP responses we use.

Only the fields the app needs are modelled; anything else Moonraker sends is ignored, so
newer Moonraker versions that add fields keep working.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

KlippyState = Literal["disconnected", "startup", "ready", "error", "shutdown"]
"""Klippy's state as Moonraker reports it (``server.info``)."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ServerInfo(_Model):
    """``GET /server/info``."""

    klippy_connected: bool
    klippy_state: KlippyState
    components: list[str] = Field(default_factory=list)
    failed_components: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    moonraker_version: str | None = None
    api_version_string: str | None = None

    @property
    def spoolman_available(self) -> bool:
        """True when Moonraker's ``spoolman`` component is loaded."""
        return "spoolman" in self.components


class PrinterInfo(_Model):
    """``GET /printer/info``."""

    state: Literal["startup", "ready", "error", "shutdown"]
    state_message: str = ""
    hostname: str | None = None
    software_version: str | None = None


class ObjectsQueryResult(_Model):
    """``GET /printer/objects/query``: ``status`` maps object name to its fields."""

    eventtime: float
    status: dict[str, dict[str, Any]]


class FileItem(_Model):
    """A file in a Moonraker root, as returned by an upload."""

    path: str
    root: str
    modified: float | None = None
    size: int | None = None
    permissions: str | None = None


class UploadResult(_Model):
    """``POST /server/files/upload``."""

    item: FileItem
    print_started: bool = False
    print_queued: bool = False
    action: str | None = None


class FileEntry(_Model):
    """One entry of ``GET /server/files/list``; ``path`` is relative to the root."""

    path: str
    modified: float
    size: int
    permissions: str | None = None


class Thumbnail(_Model):
    width: int
    height: int
    size: int | None = None
    relative_path: str
    """Relative to the G-code file's directory; fetch with ``download_file``."""


class FileMetadata(_Model):
    """``GET /server/files/metadata`` (also embedded in history jobs)."""

    filename: str | None = None
    size: int | None = None
    modified: float | None = None
    slicer: str | None = None
    slicer_version: str | None = None
    layer_count: int | None = None
    object_height: float | None = None
    estimated_time: float | None = None
    layer_height: float | None = None
    first_layer_height: float | None = None
    filament_name: str | None = None
    filament_type: str | None = None
    filament_total: float | None = None
    """Millimetres of filament."""
    filament_weight_total: float | None = None
    """Grams of filament."""
    thumbnails: list[Thumbnail] = Field(default_factory=list)
    print_start_time: float | None = None
    job_id: str | None = None


HistoryStatus = str
"""``completed``, ``cancelled``, ``error``, ``klippy_shutdown``, ``klippy_disconnect``,
``interrupted``, ``in_progress`` or ``server_exit``."""


class HistoryJob(_Model):
    """One job of ``GET /server/history/list`` / ``GET /server/history/job``."""

    job_id: str
    filename: str
    status: HistoryStatus
    start_time: float
    end_time: float | None = None
    print_duration: float = 0.0
    total_duration: float = 0.0
    filament_used: float = 0.0
    exists: bool = True
    """False when the G-code file has since been deleted from the printer."""
    metadata: FileMetadata = Field(default_factory=FileMetadata)


class HistoryList(_Model):
    count: int
    jobs: list[HistoryJob]


class SpoolmanVendor(_Model):
    id: int
    name: str


class SpoolmanFilament(_Model):
    id: int
    name: str | None = None
    material: str | None = None
    color_hex: str | None = None
    vendor: SpoolmanVendor | None = None
    weight: float | None = None
    diameter: float | None = None
    density: float | None = None


class SpoolmanSpool(_Model):
    """A Spoolman spool (``GET /v1/spool/{id}`` through Moonraker's proxy)."""

    id: int
    filament: SpoolmanFilament
    remaining_weight: float | None = None
    used_weight: float | None = None
    remaining_length: float | None = None
    archived: bool = False
