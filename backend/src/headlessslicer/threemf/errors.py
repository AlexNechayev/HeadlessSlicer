"""Errors of the 3MF package. Limit and archive-safety problems reuse the ingest errors."""

from headlessslicer.ingest.errors import IngestError


class ThreeMfError(IngestError):
    """The 3MF can't be read or prepared. ``code`` is a stable identifier for API responses."""

    code = "invalid_3mf"


class PlateNotFoundError(ThreeMfError):
    """The requested plate does not exist in the project."""

    code = "plate_not_found"


class ObjectTooLargeError(ThreeMfError):
    """A single object is larger than the print bed: no arrangement can make it fit."""

    code = "object_too_large"
