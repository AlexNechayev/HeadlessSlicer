"""Result models of an ingest. Serialised to ``<job>/ingest.json``."""

from dataclasses import dataclass
from typing import BinaryIO, Literal

from pydantic import BaseModel

from headlessslicer.config import Settings

MiB = 1024 * 1024

FileType = Literal[
    "stl", "obj", "3mf", "zip", "step", "iges", "f3d", "scad", "pdf", "image", "other"
]
ReasonCode = Literal[
    "unsupported_type",  # known CAD format we can't slice yet (STEP, F3D, SCAD, ...)
    "not_a_model",  # PDF, image, text, ...
    "corrupt",  # content doesn't parse as its type
    "empty_model",  # 3MF without a model, STL with no triangles, OBJ with no faces
    "nested_archive",  # ZIP inside a ZIP: not extracted
    "encrypted",  # password-protected archive
]


@dataclass(frozen=True)
class IngestLimits:
    """Safety limits. Build from settings with :meth:`from_settings`."""

    max_upload_bytes: int = 200 * MiB
    max_extract_bytes: int = 1024 * MiB
    max_files: int = 500
    max_ratio: int = 100
    """Largest allowed uncompressed/compressed ratio of an archive entry..."""
    ratio_min_bytes: int = MiB
    """...checked only for entries that extract to more than this."""

    @classmethod
    def from_settings(cls, settings: Settings) -> "IngestLimits":
        return cls(
            max_upload_bytes=settings.max_upload_mb * MiB,
            max_extract_bytes=settings.max_extract_mb * MiB,
            max_files=settings.max_files_per_job,
        )


@dataclass(frozen=True)
class IncomingFile:
    """One uploaded file: its client-side name and a readable binary stream.

    For FastAPI, ``IncomingFile(upload.filename or "", upload.file)``.
    """

    filename: str
    file: BinaryIO


class StlInfo(BaseModel):
    format: Literal["binary", "ascii"]
    triangles: int


class ObjInfo(BaseModel):
    vertices: int
    faces: int


class Plate(BaseModel):
    index: int
    """1-based plate number (Bambu/Orca ``plater_id``)."""
    name: str | None = None
    thumbnail: str | None = None
    """Member path of the plate thumbnail inside the 3MF, e.g. ``Metadata/plate_1.png``."""
    objects: int | None = None
    """Object instances on the plate, when the project says."""


class ThreeMfInfo(BaseModel):
    objects: int
    """Distinct objects placed on the build plate(s)."""
    instances: int
    """Build items (placed copies)."""
    plates: list[Plate]
    """Always at least one plate; plain 3MFs have exactly one without a thumbnail."""
    is_project: bool
    """Bambu Studio / OrcaSlicer project (``Metadata/project_settings.config`` present)."""
    application: str | None = None


class ModelFile(BaseModel):
    id: str
    """Stable within the job (hash of ``path``)."""
    name: str
    """Display name: path inside the archive, or the upload's file name."""
    archive: str | None = None
    """Upload name of the ZIP the file came from, if any."""
    path: str
    """Location relative to ``<job>/source/`` (POSIX). Absent on disk for rejected archives."""
    type: FileType
    """Detected from content. Use this, not the file extension."""
    size: int
    supported: bool
    reason_code: ReasonCode | None = None
    reason: str | None = None
    stl: StlInfo | None = None
    obj: ObjInfo | None = None
    three_mf: ThreeMfInfo | None = None


class IngestResult(BaseModel):
    job_id: str
    files: list[ModelFile]
    ignored: list[str] = []
    """Junk skipped inside archives (``__MACOSX``, ``.DS_Store``, hidden files)."""

    @property
    def supported(self) -> list[ModelFile]:
        return [f for f in self.files if f.supported]
