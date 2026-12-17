"""3MF plate handling (HS-22): keep a project's plate layouts, drop its settings.

Usage (HS-20)::

    info = inspect_3mf(path, bed=Bed.from_printable_area(machine["printable_area"]))
    prepared = prepare_3mf(path, job.dir / "prepared.3mf", plate=2, bed=bed)
    # orca-slicer <profiles> --curr-bed-type ... *prepared.slicer_args  prepared.path

The design is in ``spikes/orca-3mf/FINDINGS.md``.
"""

from headlessslicer.threemf.errors import ObjectTooLargeError, PlateNotFoundError, ThreeMfError
from headlessslicer.threemf.models import (
    Bed,
    FitResult,
    PlateDetails,
    PreparedThreeMf,
    ProjectInfo,
    ProjectObject,
)
from headlessslicer.threemf.prepare import prepare_3mf
from headlessslicer.threemf.reader import extract_thumbnails, inspect_3mf

__all__ = [
    "Bed",
    "FitResult",
    "ObjectTooLargeError",
    "PlateDetails",
    "PlateNotFoundError",
    "PreparedThreeMf",
    "ProjectInfo",
    "ProjectObject",
    "ThreeMfError",
    "extract_thumbnails",
    "inspect_3mf",
    "prepare_3mf",
]
