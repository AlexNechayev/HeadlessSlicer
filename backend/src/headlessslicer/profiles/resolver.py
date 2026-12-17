"""Resolve OrcaSlicer preset inheritance (HS-03 findings, Orca 2.4.2 rules).

* A child's keys replace the parent's keys whole: lists never merge element-wise and
  ``"nil"`` is a real value.
* A system preset's parent is looked up in its own vendor first (templates such as
  ``fdm_machine_common`` exist in many vendors), then, for filaments, in
  ``OrcaFilamentLibrary``.
* A user preset's parent is looked up by name among user presets and visible
  (``instantiation: "true"``) system presets of every vendor, then via ``renamed_from``,
  then via Orca's ``Generic X @Anything`` -> ``Generic X @System`` fallback.
* ``include`` (Orca 2.5 vendor profiles) layers the named templates' keys between the
  parent and the preset's own keys.
"""

import copy
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from headlessslicer.profiles.errors import InvalidBundleError, UnresolvedInheritanceError

log = logging.getLogger(__name__)

PresetType = Literal["machine", "process", "filament"]
Json = dict[str, Any]

TYPES: tuple[PresetType, ...] = ("machine", "process", "filament")
LIBRARY_VENDOR = "OrcaFilamentLibrary"

# Keys that place a preset in the tree rather than configure the slicer.
TREE_KEYS = frozenset(
    {
        "inherits",
        "instantiation",
        "setting_id",
        "base_id",
        "renamed_from",
        "include",
        "description",
        "is_custom_defined",
        "user_id",
        "updated_time",
        "filament_id_old",
    }
)
IDENTITY_KEYS = frozenset({"name", "type", "from"})
SETTINGS_ID_KEY: dict[PresetType, str] = {
    "machine": "printer_settings_id",
    "process": "print_settings_id",
    "filament": "filament_settings_id",
}
# Orca's PresetCollection::find_preset2 fallback for missing "Generic ..." parents.
_GENERIC_RE = re.compile(r"^(?:.*?\b(?:\w+_)?)(Generic)\b\s+([^@]+?)\s*(?:@.*)?$")


@dataclass
class Preset:
    name: str
    type: PresetType
    data: Json
    origin: Literal["system", "user"]
    vendor: str | None = None
    source: str = ""

    @property
    def visible(self) -> bool:
        """Vendor presets with ``instantiation: "false"`` are templates, not selectable."""
        if self.origin == "user":
            return True
        return str(self.data.get("instantiation", "true")).lower() == "true"

    @property
    def inherits(self) -> str:
        return self.data.get("inherits") or ""

    @property
    def includes(self) -> list[str]:
        inc = self.data.get("include")
        if not inc:
            return []
        return [inc] if isinstance(inc, str) else list(inc)

    @property
    def renamed_from(self) -> list[str]:
        ren = self.data.get("renamed_from")
        if not ren:
            return []
        if isinstance(ren, str):
            return [s.strip().strip('"') for s in ren.split(";") if s.strip()]
        return list(ren)


@dataclass
class Resolved:
    """A preset with its whole inheritance chain merged."""

    leaf: Preset
    config: Json
    chain: list[Preset]  # [leaf, parent, ..., root]
    provenance: dict[str, str]  # key -> name of the preset that set it
    warnings: list[str] = field(default_factory=list)

    @property
    def system_ancestor(self) -> Preset | None:
        """Nearest visible system preset in the chain (the leaf itself if it is one)."""
        return next((p for p in self.chain if p.origin == "system" and p.visible), None)

    @property
    def system_name(self) -> str:
        """What the Orca CLI calls the preset's "system name"."""
        anc = self.system_ancestor
        return anc.name if anc else self.leaf.name


def load_json_file(path: Path) -> Json | None:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


class ProfileLibrary:
    """System vendor profiles plus user presets, indexed the way Orca looks them up."""

    def __init__(self) -> None:
        self.vendors: dict[str, dict[PresetType, dict[str, Preset]]] = {}
        self.vendor_versions: dict[str, str] = {}
        self.user: dict[PresetType, dict[str, Preset]] = {t: {} for t in TYPES}
        self.warnings: list[str] = []

    # ---------------------------------------------------------------- loading
    def add_system_dir(self, root: Path) -> list[str]:
        """Load every vendor in ``root`` not loaded yet (the first dir with a vendor wins)."""
        added: list[str] = []
        for index in sorted(root.glob("*.json")):
            vendor = index.stem
            if vendor in self.vendors or not (root / vendor).is_dir():
                continue
            meta = load_json_file(index)
            if meta is None:
                self.warnings.append(f"{index.name}: unreadable vendor index, skipped")
                continue
            self._load_vendor(root, vendor, meta)
            added.append(vendor)
        return added

    def _load_vendor(self, root: Path, vendor: str, meta: Json) -> None:
        presets: dict[PresetType, dict[str, Preset]] = {t: {} for t in TYPES}
        lists: tuple[tuple[str, PresetType], ...] = (
            ("machine_list", "machine"),
            ("process_list", "process"),
            ("filament_list", "filament"),
        )
        for list_key, ptype in lists:
            for entry in meta.get(list_key) or []:
                sub = entry.get("sub_path") if isinstance(entry, dict) else None
                if not sub:
                    continue
                path = root / vendor / sub
                if not path.resolve().is_relative_to(root.resolve()):
                    self.warnings.append(
                        f"{vendor}.json: {sub!r} leaves the vendor folder, skipped"
                    )
                    continue
                data = load_json_file(path)
                if data is None:
                    self.warnings.append(f"{vendor}/{sub}: listed in {vendor}.json but unreadable")
                    continue
                name = data.get("name") or entry.get("name")
                if name:
                    presets[ptype].setdefault(
                        name, Preset(name, ptype, data, "system", vendor, f"{vendor}/{sub}")
                    )
        self.vendors[vendor] = presets
        self.vendor_versions[vendor] = str(meta.get("version", ""))

    def add_user_preset(self, data: Json, source: str, ptype: PresetType) -> Preset:
        name = data.get("name")
        if not isinstance(name, str) or not name:
            raise InvalidBundleError(f"{source}: preset has no name")
        if name in self.user[ptype]:
            self.warnings.append(f"{ptype} preset {name!r} in {source} replaces an earlier one")
        preset = Preset(name, ptype, data, "user", None, source)
        self.user[ptype][name] = preset
        return preset

    # ---------------------------------------------------------------- lookup
    def _vendor_order(self, hint: str | None) -> list[str]:
        order = [hint] if hint and hint in self.vendors else []
        if LIBRARY_VENDOR in self.vendors and LIBRARY_VENDOR not in order:
            order.append(LIBRARY_VENDOR)
        return order + sorted(v for v in self.vendors if v not in order)

    def _find_visible(self, ptype: PresetType, name: str, hint: str | None) -> Preset | None:
        if name in self.user[ptype]:
            return self.user[ptype][name]
        hits = [
            self.vendors[v][ptype][name]
            for v in self._vendor_order(hint)
            if name in self.vendors[v][ptype] and self.vendors[v][ptype][name].visible
        ]
        if len(hits) > 1:
            self.warnings.append(
                f"{ptype} {name!r} exists in vendors {[h.vendor for h in hits]}; "
                f"using {hits[0].vendor}"
            )
        return hits[0] if hits else None

    def _renamed(self, ptype: PresetType, name: str) -> str | None:
        for vendor in self._vendor_order(None):
            for p in self.vendors[vendor][ptype].values():
                if name in p.renamed_from:
                    return p.name
        return None

    def find(self, ptype: PresetType, name: str, hint: str | None = None) -> Preset | None:
        """Orca's ``find_preset2``: user + visible system presets, ``renamed_from``, Generic."""
        seen: set[str] = set()
        while name and name not in seen:
            seen.add(name)
            if hit := self._find_visible(ptype, name, hint):
                return hit
            renamed = self._renamed(ptype, name)
            if not renamed:
                break
            self.warnings.append(f"{ptype} {name!r} was renamed to {renamed!r}")
            name = renamed
        if "Generic" in name:
            alt = _GENERIC_RE.sub(r"Generic \2 @System", name)
            if alt != name and (hit := self._find_visible(ptype, alt, hint)):
                self.warnings.append(f"{ptype} {name!r} not found; Orca falls back to {alt!r}")
                return hit
        return None

    def _find_system_parent(self, child: Preset, name: str) -> Preset | None:
        own = self.vendors.get(child.vendor or "", {}).get(child.type, {})
        if name in own:
            return own[name]
        if child.type == "filament" and LIBRARY_VENDOR in self.vendors:
            return self.vendors[LIBRARY_VENDOR]["filament"].get(name)
        return None

    def _missing(self, ptype: PresetType, name: str, chain: list[Preset]) -> str:
        where = " -> ".join(p.name for p in chain) or "(top level)"
        msg = f"cannot find {ptype} preset {name!r} (chain: {where})"
        templates = [v for v, t in self.vendors.items() if name in t[ptype]]
        if templates:
            msg += f"; it exists only as a non-selectable template in {templates}"
        else:
            msg += (
                ". The vendor that defines it is not part of this Orca version: upload its "
                "profile folder (<Orca data dir>/system/<Vendor>.json and <Vendor>/) as a ZIP"
            )
        return msg

    # ---------------------------------------------------------------- resolve
    def resolve_preset(self, leaf: Preset, hint: str | None = None) -> Resolved:
        chain = [leaf]
        warnings: list[str] = []
        config, provenance = self._merge(leaf, chain, warnings, hint)
        return Resolved(leaf, config, chain, provenance, warnings)

    def _merge(
        self, preset: Preset, chain: list[Preset], warnings: list[str], hint: str | None
    ) -> tuple[Json, dict[str, str]]:
        config: Json = {}
        provenance: dict[str, str] = {}
        if parent_name := preset.inherits:
            if preset.origin == "system":
                parent = self._find_system_parent(preset, parent_name)
            else:
                parent = self.find(preset.type, parent_name, hint)
            if parent is None:
                raise UnresolvedInheritanceError(self._missing(preset.type, parent_name, chain))
            if parent in chain:
                names = " -> ".join(p.name for p in [*chain, parent])
                raise UnresolvedInheritanceError(f"inheritance cycle: {names}")
            chain.append(parent)
            config, provenance = self._merge(parent, chain, warnings, hint or parent.vendor)
        for inc in preset.includes:
            target = self._find_system_parent(preset, inc) if preset.origin == "system" else None
            if target is None:
                raise UnresolvedInheritanceError(
                    f"{preset.name!r} includes {inc!r}, which cannot be found"
                )
            for k, v in self.resolve_preset(target, hint).config.items():
                if k not in TREE_KEYS and k not in IDENTITY_KEYS:
                    config[k] = copy.deepcopy(v)
                    provenance[k] = f"{inc} (include)"
        for k, v in preset.data.items():
            if k not in TREE_KEYS:
                config[k] = copy.deepcopy(v)
                provenance[k] = preset.name
        variants = config.get("printer_extruder_variant") or config.get("filament_extruder_variant")
        if isinstance(variants, list) and len(variants) > 1:
            warnings.append(
                f"{preset.name!r} has {len(variants)} extruder variants; per-variant merging "
                "is not implemented, lists were replaced whole"
            )
        return config, provenance


def flatten(res: Resolved) -> Json:
    """One self-contained preset JSON for the Orca CLI (HS-03 output shape)."""
    out = {k: v for k, v in res.config.items() if k not in IDENTITY_KEYS}
    out["name"] = res.leaf.name
    out["type"] = res.leaf.type
    anc = res.system_ancestor
    if res.leaf.origin == "user" and anc is not None:
        out["from"] = "User"
        out["inherits"] = anc.name  # a label only: what the CLI calls the system name
    else:
        out["from"] = "system"
    # The *_settings_id of a user preset copied from its parent would name the parent.
    sid = SETTINGS_ID_KEY[res.leaf.type]
    out[sid] = [res.leaf.name] if res.leaf.type == "filament" else res.leaf.name
    return dict(sorted(out.items()))
