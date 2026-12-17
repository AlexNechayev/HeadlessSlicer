"""Resolve an uploaded bundle into flattened presets.

Input is a *raw* directory, exactly as stored for the set (so it can be re-resolved after an
Orca upgrade)::

    raw/bundle.orca_printer     the uploaded bundle
    raw/vendor/<Vendor>.json    the optional extracted vendor profile folder
    raw/vendor/<Vendor>/...
"""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from headlessslicer.profiles.errors import (
    InvalidBundleError,
    InvalidVendorError,
    ProfileError,
    UnresolvedInheritanceError,
)
from headlessslicer.profiles.resolver import (
    SETTINGS_ID_KEY,
    TYPES,
    Json,
    PresetType,
    ProfileLibrary,
    Resolved,
    flatten,
)
from headlessslicer.profiles.safezip import ZipLimits, read_members

BUNDLE_FILE = "bundle.orca_printer"
VENDOR_DIR = "vendor"
BUNDLE_STRUCTURE = "bundle_structure.json"

_DIR_TYPES: dict[str, PresetType] = {
    "machine": "machine",
    "printer": "machine",
    "process": "process",
    "print": "process",
    "filament": "filament",
}
_STRUCTURE_KEYS: tuple[tuple[str, PresetType], ...] = (
    ("printer_config", "machine"),
    ("process_config", "process"),
    ("filament_config", "filament"),
)


@dataclass
class BuiltPreset:
    type: PresetType
    name: str
    data: Json
    """The flattened preset, ready for ``--load-settings`` / ``--load-filaments``."""
    provenance: dict[str, str]
    """Key -> name of the preset in the chain that set it."""
    system_name: str
    chain: list[str]


@dataclass
class BuiltSet:
    machine: BuiltPreset
    processes: list[BuiltPreset]
    filaments: list[BuiltPreset]
    warnings: list[str] = field(default_factory=list)
    printer_vendor: str | None = None
    """Vendor of the printer's system ancestor."""
    vendors: dict[str, str] = field(default_factory=dict)
    """Vendor profiles used for resolving: name -> version."""

    def all(self) -> list[BuiltPreset]:
        return [self.machine, *self.processes, *self.filaments]


def _classify(member: str, data: Json, structure: dict[str, PresetType]) -> PresetType | None:
    if member in structure:
        return structure[member]
    top = member.split("/")[0]
    if member.count("/") and top in _DIR_TYPES:
        return _DIR_TYPES[top]
    for ptype in TYPES:  # Orca's importer detects the type from these keys
        if SETTINGS_ID_KEY[ptype] in data:
            return ptype
    return None


def read_bundle(path: Path, limits: ZipLimits) -> list[tuple[PresetType, Json, str]]:
    """The presets of an ``.orca_printer`` as (type, data, member name)."""
    members = read_members(path, limits)
    structure_map: dict[str, PresetType] = {}
    if BUNDLE_STRUCTURE in members:
        try:
            structure: Any = json.loads(members.pop(BUNDLE_STRUCTURE))
        except ValueError as exc:
            raise InvalidBundleError(f"{BUNDLE_STRUCTURE} is not valid JSON") from exc
        if isinstance(structure, dict):
            for key, ptype in _STRUCTURE_KEYS:
                for member in structure.get(key) or []:
                    structure_map[str(member)] = ptype
    presets: list[tuple[PresetType, Json, str]] = []
    for member, raw in sorted(members.items()):
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise InvalidBundleError(f"{member} is not valid JSON") from exc
        if not isinstance(data, dict):
            raise InvalidBundleError(f"{member} is not a JSON object")
        ptype = _classify(member, data, structure_map)
        if ptype is None:
            raise InvalidBundleError(f"{member}: cannot tell what kind of preset this is")
        presets.append((ptype, data, member))
    return presets


def _built(res: Resolved, system_name: str) -> BuiltPreset:
    flat = flatten(res)
    return BuiltPreset(
        res.leaf.type,
        res.leaf.name,
        flat,
        res.provenance,
        res.system_name,
        [p.name for p in res.chain],
    )


def build_set(raw_dir: Path, orca_profiles: Path | None, limits: ZipLimits) -> BuiltSet:
    """Resolve the raw bundle against the uploaded vendor, then Orca's shipped profiles."""
    bundle = raw_dir / BUNDLE_FILE
    presets = read_bundle(bundle, limits)
    printers = [p for p in presets if p[0] == "machine"]
    if not printers:
        raise InvalidBundleError("the bundle has no printer preset")
    if len(printers) > 1:
        names = ", ".join(repr(p[1].get("name")) for p in printers)
        raise InvalidBundleError(
            f"the bundle has {len(printers)} printer presets ({names}); export one printer"
        )

    lib = ProfileLibrary()
    # The uploaded vendor wins: it is the desktop's (newer) cache, like Orca's data dir.
    vendor_dir = raw_dir / VENDOR_DIR
    if vendor_dir.is_dir():
        lib.add_system_dir(_find_vendor_root(vendor_dir))
    if orca_profiles is not None and orca_profiles.is_dir():
        lib.add_system_dir(orca_profiles)
    for ptype, data, member in presets:
        lib.add_user_preset(data, member, ptype)

    errors: list[dict[str, Any]] = []
    resolved: dict[PresetType, list[Resolved]] = {t: [] for t in TYPES}

    def resolve(ptype: PresetType, name: str, hint: str | None) -> Resolved | None:
        try:
            return lib.resolve_preset(lib.user[ptype][name], hint)
        except UnresolvedInheritanceError as exc:
            errors.append({"type": ptype, "name": name, "message": exc.message})
            return None

    machine_name = printers[0][1]["name"]
    machine = resolve("machine", machine_name, None)
    hint = None
    if machine is not None:
        resolved["machine"].append(machine)
        anc = machine.system_ancestor
        hint = anc.vendor if anc else None
    for ptype in ("process", "filament"):
        for name in lib.user[ptype]:
            if (res := resolve(ptype, name, hint)) is not None:
                resolved[ptype].append(res)
    if errors:
        summary = "; ".join(f"{e['type']} {e['name']!r}" for e in errors)
        raise UnresolvedInheritanceError(
            f"cannot resolve inheritance of {summary}. {errors[0]['message']}", details=errors
        )
    if machine is None:  # unreachable: no machine means an error was recorded
        raise ProfileError("printer could not be resolved")

    system_name = machine.system_name
    warnings = list(dict.fromkeys(lib.warnings + [w for r in _flat(resolved) for w in r.warnings]))
    machine_built = _built(machine, system_name)
    if machine_built.data.get("thumbnails") == "":
        warnings.append(
            "the printer profile turns G-code thumbnails off (thumbnails is empty); "
            "the print preview on the printer's screen will be blank"
        )
    if not machine_built.data.get("printer_model"):
        warnings.append(f"printer {machine_name!r} has no printer_model after resolving")

    built: dict[PresetType, list[BuiltPreset]] = {"process": [], "filament": []}  # type: ignore[assignment]
    for ptype in ("process", "filament"):
        for res in resolved[ptype]:
            item = _built(res, system_name)
            original = item.data.get("compatible_printers")
            if original and system_name not in original:
                warnings.append(
                    f"{ptype} {item.name!r} did not list {system_name!r} in compatible_printers "
                    "(it was set explicitly)"
                )
            # An empty list is not a wildcard for the CLI (error -17).
            item.data["compatible_printers"] = [system_name]
            item.provenance["compatible_printers"] = "import"
            built[ptype].append(item)
    return BuiltSet(
        machine=machine_built,
        processes=built["process"],
        filaments=built["filament"],
        warnings=warnings,
        printer_vendor=hint,
        vendors={v: lib.vendor_versions[v] for v in sorted(lib.vendors)},
    )


def _flat(resolved: dict[PresetType, list[Resolved]]) -> list[Resolved]:
    return [r for rs in resolved.values() for r in rs]


def _find_vendor_root(extracted: Path) -> Path:
    """The folder that holds ``<Vendor>.json`` next to ``<Vendor>/``.

    Users zip the vendor profile in several ways: the ``system`` folder itself, a folder
    named ``system`` around it, or a single vendor's index and folder at the top.
    """
    candidates = [extracted, extracted / "system", *sorted(extracted.glob("*/system"))]
    candidates += sorted(p for p in extracted.iterdir() if p.is_dir())
    for root in candidates:
        if root.is_dir() and any(
            f.suffix == ".json" and (root / f.stem).is_dir() for f in root.iterdir()
        ):
            return root
    raise InvalidVendorError(
        "the vendor ZIP has no <Vendor>.json next to a <Vendor>/ folder; zip the vendor's "
        "files from <Orca data dir>/system"
    )
