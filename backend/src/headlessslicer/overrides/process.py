"""Derive a per-job Orca process JSON from a base process preset plus overrides.

Orca 2.4.2 key/value formats (as in its shipped process profiles):
``enable_support`` "0"/"1", ``support_type`` "normal(auto)"/"tree(auto)", ``brim_type``
"no_brim"/"auto_brim"/"outer_only", ``sparse_infill_density`` "15%", ``curr_bed_type`` a plate name.
"""

import copy
import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

SupportMode = Literal["off", "normal", "tree"]
BrimMode = Literal["off", "auto", "outer"]
BedType = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]

DEFAULT_BED_TYPE = "Textured PEI Plate"

_SUPPORT_TYPE = {"normal": "normal(auto)", "tree": "tree(auto)"}
_BRIM_TYPE = {"off": "no_brim", "auto": "auto_brim", "outer": "outer_only"}


class JobOverrides(BaseModel):
    """Overrides chosen on the New Print Job sheet. ``None`` keeps the profile's value."""

    model_config = ConfigDict(extra="forbid")

    supports: SupportMode | None = None
    brim: BrimMode | None = None
    infill: int | None = Field(default=None, ge=0, le=100, description="Sparse infill, percent")
    bed_type: BedType | None = Field(default=None, description="Orca plate name")


def resolve_bed_type(overrides: JobOverrides | None, profile_default: str | None = None) -> str:
    """Override, else the profile set's default bed type, else :data:`DEFAULT_BED_TYPE`."""
    return (overrides.bed_type if overrides else None) or profile_default or DEFAULT_BED_TYPE


def build_process_json(
    base_process: dict[str, Any], overrides: JobOverrides | None, bed_type: str | None = None
) -> dict[str, Any]:
    """Return a derived process dict; ``base_process`` is not mutated.

    ``curr_bed_type`` is always set (the CLI otherwise defaults to Cool Plate: 35 C bed).
    ``overrides.bed_type`` wins over the ``bed_type`` argument.
    """
    ov = overrides or JobOverrides()
    out = copy.deepcopy(base_process)
    if ov.supports is not None:
        out["enable_support"] = "0" if ov.supports == "off" else "1"
        if ov.supports != "off":
            out["support_type"] = _SUPPORT_TYPE[ov.supports]
    if ov.brim is not None:
        out["brim_type"] = _BRIM_TYPE[ov.brim]
    if ov.infill is not None:
        out["sparse_infill_density"] = f"{ov.infill}%"
    out["curr_bed_type"] = resolve_bed_type(ov, bed_type)
    return out


def write_derived_process(
    job_dir: Path,
    base_path: Path,
    overrides: JobOverrides | None,
    bed_type: str | None = None,
) -> Path:
    """Write ``job_dir/process.json`` derived from the base preset file; base stays untouched."""
    base = json.loads(base_path.read_text("utf-8"))
    derived = build_process_json(base, overrides, bed_type)
    job_dir.mkdir(parents=True, exist_ok=True)
    dest = job_dir / "process.json"
    dest.write_text(json.dumps(derived, indent=2, ensure_ascii=False) + "\n", "utf-8")
    return dest
