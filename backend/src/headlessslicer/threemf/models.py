"""Result types of the 3MF package (pydantic, JSON-serialisable)."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

FitStatus = Literal["fits", "does_not_fit", "object_too_large"]


class Bed(BaseModel):
    """Print bed of the *target* printer (from its machine profile ``printable_area``)."""

    x0: float = 0.0
    y0: float = 0.0
    width: float
    depth: float
    exclude_area: list[str] = Field(default_factory=list)
    """Raw ``bed_exclude_area`` points. Only compared with the source's, never subtracted."""

    @classmethod
    def from_printable_area(
        cls, printable_area: list[str], exclude_area: list[str] | None = None
    ) -> "Bed":
        """``["0x0", "250x0", "250x250", "0x250"]`` -> Bed. Raises ``ValueError`` if malformed."""
        try:
            pts = [tuple(float(c) for c in p.split("x")) for p in printable_area]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            width, depth = max(xs) - min(xs), max(ys) - min(ys)
            x0, y0 = min(xs), min(ys)
        except (ValueError, IndexError) as exc:
            raise ValueError(f"invalid printable_area: {printable_area!r}") from exc
        if width <= 0 or depth <= 0:
            raise ValueError(f"empty printable_area: {printable_area!r}")
        return cls(x0=x0, y0=y0, width=width, depth=depth, exclude_area=exclude_area or [])


class ProjectObject(BaseModel):
    object_id: str
    instance_id: str
    name: str | None = None
    printable: bool = True
    extruders: list[int] = []
    """Filament slots the object and its parts use (1-based)."""
    painted: bool = False
    """Has multi-colour paint (``paint_color``) on some triangles."""
    parts: int = 0
    overrides: dict[str, str] = {}
    """Per-object print settings that survive preparation (e.g. ``wall_loops``)."""
    bbox: tuple[float, float, float, float] | None = None
    """``(x0, y0, x1, y1)`` in mm, relative to the plate's own origin."""
    height: float | None = None


class FitResult(BaseModel):
    status: FitStatus
    recommendation: Literal["arrange"] | None = None
    """``"arrange"``: slice with ``--arrange 1`` (the layout is lost)."""
    layout_size: tuple[float, float] | None = None
    """Width and depth of the plate's objects together."""
    too_large: list[str] = []
    """Names of objects that are bigger than the bed on their own."""
    message: str | None = None


class PlateDetails(BaseModel):
    index: int
    """1-based plate number: the value for ``orca-slicer --slice``."""
    name: str | None = None
    thumbnail: str | None = None
    """Member path inside the 3MF, e.g. ``Metadata/plate_1.png``."""
    object_count: int = 0
    objects: list[ProjectObject] = []
    filaments: list[int] = []
    """Filament slots used on the plate."""
    multi_filament: bool = False
    """Printing it needs the multi-colour flattening (see ``PreparedThreeMf.warnings``)."""
    settings: dict[str, str] = {}
    """Plate-level settings that survive preparation, e.g. ``print_sequence``."""
    fit: FitResult | None = None
    """Only when a bed was given."""


class ProjectInfo(BaseModel):
    is_project: bool
    """Orca keeps layouts only if ``Application`` starts with ``BambuStudio-``/``OrcaSlicer-``."""
    application: str | None = None
    printer: str | None = None
    source_bed: tuple[float, float] | None = None
    plates: list[PlateDetails]


class PreparedThreeMf(BaseModel):
    path: Path
    """The prepared copy, safe to slice together with our flattened profiles."""
    is_project: bool
    plate: int | None
    """Plate to slice; ``None`` for a plain 3MF (Orca arranges it and ignores ``--slice``)."""
    arrange: bool
    warnings: list[str] = []
    fit: FitResult | None = None
    flattened_multicolour: bool = False

    @property
    def slicer_args(self) -> list[str]:
        """Arguments for ``orca-slicer`` besides the profiles, the output options and the file.

        The prepared 3MF must be the first input file. The caller still adds
        ``--curr-bed-type`` (Orca defaults to "Cool Plate") and never ``--allow-newer-file 1``.
        """
        args = ["--allow-newer-file"]
        if self.plate is not None:
            args += ["--slice", str(self.plate)]
        if self.arrange:
            args += ["--arrange", "1"]
        return args
