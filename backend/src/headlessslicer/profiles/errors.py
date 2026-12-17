"""Typed errors of the profile import. ``code`` is a stable identifier for API responses."""

from typing import Any


class ProfileError(Exception):
    """Base class. ``details`` carries structured context (e.g. the unresolved presets)."""

    code = "profile_error"

    def __init__(self, message: str, *, details: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or []


class InvalidBundleError(ProfileError):
    """The upload is not a usable Orca bundle (not a ZIP, bad JSON, no printer, ...)."""

    code = "invalid_bundle"


class InvalidVendorError(ProfileError):
    """The vendor upload holds no ``<Vendor>.json`` + ``<Vendor>/`` profile folder."""

    code = "invalid_vendor"


class UnresolvedInheritanceError(ProfileError):
    """A preset inherits from a preset that is in neither the Orca profiles nor the upload."""

    code = "unresolved_inheritance"


class UnsafeArchiveError(ProfileError):
    """A ZIP tries to escape its folder, holds a symlink, or is encrypted."""

    code = "unsafe_archive"


class LimitExceededError(ProfileError):
    """An upload or the extracted archive is larger than the limits."""

    code = "limit_exceeded"


class NotFoundError(ProfileError):
    """No staged import (or preset) with that id."""

    code = "not_found"
