"""API models of the profile import."""

from typing import Any

from pydantic import BaseModel

from headlessslicer.profiles.resolver import PresetType


class PresetRef(BaseModel):
    type: PresetType
    name: str


class KeyChange(BaseModel):
    key: str
    old: Any
    new: Any
    old_set_by: str | None
    """Preset of the old inheritance chain that set the key (None if it was not set)."""
    new_set_by: str | None


class PresetChange(BaseModel):
    type: PresetType
    name: str
    keys: list[KeyChange]


class ProfileDiff(BaseModel):
    added: list[PresetRef]
    removed: list[PresetRef]
    changed: list[PresetChange]


class PresetSummary(BaseModel):
    name: str
    system_name: str
    """The vendor (system) preset this one derives from; what the CLI calls its system name."""


class PrinterSummary(PresetSummary):
    vendor: str | None
    default_bed_type: str | None


class ProfileSummary(BaseModel):
    """What a set holds, by preset name."""

    printer: PrinterSummary
    processes: list[PresetSummary]
    filaments: list[PresetSummary]


class ImportPreview(ProfileSummary):
    id: str
    created_at: str
    warnings: list[str]
    vendors: dict[str, str]
    """Vendor profiles the import was resolved against: name -> version."""
    diff: ProfileDiff
    """Against the active set (everything is ``added`` when none is active)."""
    active_set_id: str | None


class ActiveProfiles(BaseModel):
    set_id: str | None
    activated_at: str | None
    printer: PrinterSummary | None
    processes: list[PresetSummary]
    filaments: list[PresetSummary]
