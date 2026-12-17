"""Prepare a project 3MF so ``orca-slicer --slice N`` uses *our* profiles only.

Ported from the HS-02 spike (``spikes/orca-3mf/tools/prepare_3mf.py``); every step is
justified in ``spikes/orca-3mf/FINDINGS.md``. Short version: the CLI lets a 3MF's embedded
``project_settings.config`` fill every key our flattened profiles don't define (and some
Bambu values make Orca fail with -18), and it keeps multi-colour filament assignments, which
makes Orca emit ``T1`` tool changes. So we replace the embedded settings with a skeleton,
flatten to one filament and drop stale slice results. Plates, object transforms, part
matrices, per-object overrides, plate names and thumbnails are kept.
"""

import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET  # noqa: S405 - serialising only; parsing is defusedxml

import defusedxml.ElementTree as SafeET
from defusedxml import DefusedXmlException

from headlessslicer.ingest.models import IngestLimits
from headlessslicer.threemf.errors import ObjectTooLargeError, PlateNotFoundError, ThreeMfError
from headlessslicer.threemf.models import Bed, PreparedThreeMf
from headlessslicer.threemf.reader import (
    MODEL_SETTINGS,
    PROJECT_SETTINGS,
    read_project,
)
from headlessslicer.threemf.safezip import CONFIG_LIMIT, read_member

CUSTOM_GCODE = "Metadata/custom_gcode_per_layer.xml"
LAYER_RANGES = "Metadata/layer_config_ranges.xml"
# Keys the Orca 2.4.2 CLI reads from a project's config before loading ours, or uses for the
# bed-shift logic (FINDINGS "Q6").
SKELETON_KEYS = (
    "from", "name", "version", "printer_settings_id", "printer_model", "printer_variant",
    "print_settings_id", "filament_settings_id", "inherits_group", "nozzle_diameter",
    "printable_area", "bed_exclude_area", "printable_height",
)  # fmt: skip
OBJECT_KEEP_KEYS = {
    "name", "extruder", "matrix", "source_file", "source_object_id", "source_volume_id",
    "source_offset_x", "source_offset_y", "source_offset_z",
}  # fmt: skip
PLATE_STRIP_KEYS = re.compile(
    r"^(print_sequence|first_layer_print_sequence|other_layers_print_sequence.*|spiral_mode)$"
)
STALE_PLATE_KEYS = {"gcode_file", "pattern_bbox_file"}
FILAMENT_PLATE_KEYS = {"filament_maps", "filament_volume_maps", "filament_map_mode"}
DROP_FILES = re.compile(
    r"^Metadata/(plate_\d+\.gcode(\.md5)?|plate_\d+\.json|filament_sequence\.json"
    r"|print_profile\.config|(process|filament|machine)_settings_\d+\.config)$",
    re.IGNORECASE,
)
_PAINT = re.compile(
    rb"""\s+(?:slic3rpe:)?(?:paint_color|mmu_segmentation)\s*=\s*(?:"[^"]*"|'[^']*')"""
)


def prepare_3mf(
    source: Path,
    out: Path,
    plate: int = 1,
    *,
    bed: Bed | None = None,
    arrange: bool = False,
    strip_object_settings: bool = False,
    limits: IngestLimits | None = None,
) -> PreparedThreeMf:
    """Write a prepared copy of ``source`` to ``out`` (never modifies ``source``).

    - Not a Bambu/Orca project (see ``Application``): copied unchanged, ``plate=None``; Orca
      arranges it and ignores ``--slice``.
    - Project: embedded settings replaced by a skeleton, flattened to one filament (a warning
      says so when ``plate`` was multi-colour), stale results removed.
    - ``bed`` (the printer profile's bed): checks the plate fits. ``does_not_fit`` is returned
      in ``fit`` with ``recommendation="arrange"`` and a warning; call again with
      ``arrange=True`` to get ``--arrange 1`` (layout lost). An object larger than the bed
      raises :class:`ObjectTooLargeError`.
    - ``strip_object_settings`` also removes per-object / per-plate setting overrides.

    Raises :class:`PlateNotFoundError`, :class:`ThreeMfError` (damaged file), and the ingest
    errors for size limits and unsafe archives. Blocking; run it in a worker thread.
    """
    limits = limits or IngestLimits()
    warnings: list[str] = []
    with read_project(source, limits) as project:
        if not project.is_project:
            _copy(source, out)
            return PreparedThreeMf(path=out, is_project=False, plate=None, arrange=False)
        info = project.info(bed)
        details = next((p for p in info.plates if p.index == plate), None)
        if details is None:
            have = ", ".join(str(p.index) for p in info.plates)
            raise PlateNotFoundError(f"plate {plate} not found (plates: {have})")
        fit = details.fit
        if fit and fit.status == "object_too_large":
            raise ObjectTooLargeError(fit.message or "an object is larger than the bed")
        if fit and fit.status == "does_not_fit":
            warnings.append(
                "Layout loses its arrangement: objects will be re-arranged on the bed."
                if arrange
                else (fit.message or "The plate layout does not fit the bed.")
            )
        flattened = details.multi_filament
        zin = project.zip
        report = _Report()
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".tmp")
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
                for zi in zin.infolist():
                    name = zi.filename
                    if zi.is_dir() or DROP_FILES.match(name):
                        continue
                    if strip_object_settings and name == LAYER_RANGES:
                        continue
                    data = _rewrite(zin, name, report, plate, strip_object_settings, limits)
                    zout.writestr(name, data)
            tmp.replace(out)
        finally:
            tmp.unlink(missing_ok=True)
    if report.dropped_changes_on_plate or flattened:
        flattened = True
        warnings.append(
            "Multi-colour project: it will be printed in a single filament "
            "(colour changes and tool changes were removed)."
        )
    return PreparedThreeMf(
        path=out,
        is_project=True,
        plate=plate,
        arrange=arrange,
        warnings=warnings,
        fit=fit,
        flattened_multicolour=flattened,
    )


class _Report:
    def __init__(self) -> None:
        self.dropped_changes_on_plate = False


def _copy(source: Path, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, out)


def _rewrite(
    zin: zipfile.ZipFile,
    name: str,
    report: _Report,
    plate: int,
    strip: bool,
    limits: IngestLimits,
) -> bytes:
    lower = name.lower()
    if name == PROJECT_SETTINGS:
        return _skeleton(read_member(zin, name, CONFIG_LIMIT))
    if name == MODEL_SETTINGS:
        return _model_settings(read_member(zin, name, CONFIG_LIMIT), strip)
    if name == CUSTOM_GCODE:
        return _custom_gcode(read_member(zin, name, CONFIG_LIMIT), plate, report)
    if lower.endswith(".model"):
        data = read_member(zin, name, limits.max_extract_bytes)
        return (
            _PAINT.sub(b"", data)
            if (b"paint_color" in data or b"mmu_segmentation" in data)
            else data
        )
    return read_member(zin, name, limits.max_extract_bytes)


def _skeleton(raw: bytes) -> bytes:
    try:
        settings: Any = json.loads(raw)
    except ValueError as exc:
        raise ThreeMfError(f"{PROJECT_SETTINGS} is not valid JSON") from exc
    if not isinstance(settings, dict):
        raise ThreeMfError(f"{PROJECT_SETTINGS} is not a JSON object")
    sk = {k: settings[k] for k in SKELETON_KEYS if k in settings}
    if isinstance(sk.get("filament_settings_id"), list):
        sk["filament_settings_id"] = sk["filament_settings_id"][:1]
    g = sk.get("inherits_group")
    if isinstance(g, list) and len(g) >= 2:
        sk["inherits_group"] = [g[0], g[1], g[-1]]
    return (json.dumps(sk, indent=4) + "\n").encode()


def _parse(raw: bytes, name: str) -> ET.Element:
    try:
        return SafeET.fromstring(raw)
    except (ET.ParseError, DefusedXmlException, ValueError) as exc:
        raise ThreeMfError(f"{name} is not valid XML: {exc}") from exc


def _dump(root: ET.Element) -> bytes:
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _model_settings(raw: bytes, strip: bool) -> bytes:
    root = _parse(raw, MODEL_SETTINGS)
    for obj in root.findall("object"):
        for parent in (obj, *obj.findall("part")):
            for m in parent.findall("metadata"):
                key = m.get("key", "")
                if key == "extruder":
                    m.set("value", "1")
                elif strip and parent is obj and key not in OBJECT_KEEP_KEYS:
                    parent.remove(m)
    for plate in root.findall("plate"):
        for m in plate.findall("metadata"):
            key = m.get("key", "")
            if (
                key in STALE_PLATE_KEYS
                or key in FILAMENT_PLATE_KEYS
                or (strip and PLATE_STRIP_KEYS.match(key))
            ):
                plate.remove(m)
    return _dump(root)


def _custom_gcode(raw: bytes, plate: int, report: _Report) -> bytes:
    """Drop colour changes (type 0) and tool changes (type 2); keep pauses/custom G-code."""
    root = _parse(raw, CUSTOM_GCODE)
    for parent in list(root.iter()):
        pid = None
        info = parent.find("plate_info")
        if info is not None and (info.get("id") or "").isdigit():
            pid = int(info.get("id", "0"))
        for layer in parent.findall("layer"):
            if layer.get("type") in ("0", "2"):
                parent.remove(layer)
                if pid is None or pid == plate:
                    report.dropped_changes_on_plate = True
    return _dump(root)
