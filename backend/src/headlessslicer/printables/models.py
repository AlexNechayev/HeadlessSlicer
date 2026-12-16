"""What a lookup returns to the app (the API contract, not Printables' own shapes)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from headlessslicer.printables.errors import ErrorCode

FileCategory = Literal["model", "gcode", "sla", "other"]


class PrintablesAuthor(BaseModel):
    name: str
    """Display name, e.g. ``Prusa Research``."""
    handle: str | None = None
    """Profile handle without the ``@``, e.g. ``Prusa3D``."""


class PrintablesLicense(BaseModel):
    name: str
    """e.g. ``Creative Commons — Public Domain``."""
    abbreviation: str | None = None
    """e.g. ``CC0``, ``CC BY-NC-SA``."""


class PrintablesFile(BaseModel):
    id: str
    name: str
    """File name as shown on Printables, e.g. ``3dbenchy.stl``."""
    category: FileCategory
    """Which list it came from: models (STL/3MF/OBJ/STEP...), G-code, SLA or other files."""
    type: str | None
    """Lower-case file extension (``stl``, ``3mf``, ``bgcode``...), ``None`` when absent."""
    size_bytes: int | None
    preview_url: str | None = None
    """Rendered preview on ``media.printables.com`` (model files only, when available)."""


class PrintablesModel(BaseModel):
    id: str
    name: str
    url: str
    """Canonical model page, e.g. ``https://www.printables.com/model/3161-3d-benchy``."""
    author: PrintablesAuthor | None
    license: PrintablesLicense | None
    preview_url: str | None
    """Main image on ``media.printables.com``; load it directly, no proxy needed."""
    images: list[str]
    """All gallery images, main image first."""
    files: list[PrintablesFile]


class PrintablesHealth(BaseModel):
    status: Literal["ok", "blocked", "error"]
    checked_at: datetime
    """When Printables was last actually asked (results are cached)."""
    model_id: str
    """The known public model the check resolves."""
    code: ErrorCode | None = None
    message: str | None = None
