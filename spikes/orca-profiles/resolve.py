#!/usr/bin/env python3
"""Resolve OrcaSlicer preset inheritance into flat JSON the Orca CLI accepts.

Pure Python (3.9+, standard library only). It reads the same files Orca reads:

* **System (vendor) profiles**: a profiles directory such as Orca's
  ``resources/profiles`` or the desktop's ``<data_dir>/system``. Each vendor is a
  ``<Vendor>.json`` index (``machine_list`` / ``process_list`` / ``filament_list`` of
  ``{name, sub_path}``) plus a ``<Vendor>/`` folder.
* **User presets**: the desktop's ``<data_dir>/user/<id>/{machine,process,filament}/``
  folder, loose JSON files, or an exported bundle (``.orca_printer``,
  ``.orca_filament`` or a ``.zip`` of presets).

and merges every ``inherits`` chain the way Orca 2.4.2 does (see FINDINGS.md):

* a child's keys replace the parent's keys **whole**: lists are never merged
  element-wise, ``"nil"`` is kept as a literal value;
* a system preset's parent is looked up in **its own vendor** (templates such as
  ``fdm_machine_common`` exist in many vendors), then, for filaments, in
  ``OrcaFilamentLibrary`` (the ``"... @System"`` presets);
* a user preset's parent is looked up by name among user presets and **visible**
  (``instantiation: true``) system presets of every vendor, then via
  ``renamed_from``, then via Orca's "Generic X @..." -> "Generic X @System" fallback;
* ``include`` (Orca >= 2.5 vendor profiles) layers the named templates' keys between
  the parent and the preset's own keys.

``build_trio`` then writes a machine + process + filament(s) set for
``orca-slicer --load-settings "machine;process" --load-filaments "filament"``:

* every key flattened in, tree metadata (``inherits`` chain, ``instantiation``,
  ``setting_id``, ``base_id``, ``include``, ``renamed_from``, ...) dropped;
* a user leaf keeps the desktop's identity: ``"from": "User"``, its own name, and
  ``inherits`` = its nearest **system** ancestor, kept only as a label. The CLI then
  reports the same ``printer_settings_id`` / ``print_settings_id`` /
  ``filament_settings_id`` / ``inherits_group`` as the desktop does;
* a system leaf (or a user preset with no system ancestor) is written as
  ``"from": "system"`` with no ``inherits``;
* the process's ``compatible_printers`` is set to ``[<machine system name>]``, which
  is what the CLI checks (an empty list is *not* a wildcard: exit -17).

CLI::

    resolve.py --profiles DIR [--profiles DIR ...] [--user DIR|FILE|BUNDLE ...]
               --machine NAME --process NAME --filament NAME [--filament NAME ...]
               --out OUT_DIR

    resolve.py --profiles DIR --user BUNDLE.orca_printer --list

The first ``--profiles`` directory that has a vendor wins (pass the desktop's
``system`` folder before Orca's ``resources/profiles``, as Orca itself prefers it).
``--out`` gets ``machine.json``, ``process.json``, ``filament_<n>.json`` and
``report.json`` (chains, provenance of every key, warnings).
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

TYPES = ("machine", "process", "filament")
LIBRARY_VENDOR = "OrcaFilamentLibrary"
BUNDLE_STRUCTURE = "bundle_structure.json"

# Keys that place a preset in the tree rather than configure the slicer. Orca keeps them
# out of the config (load_from_json puts them in key_values) or rewrites them on save.
TREE_KEYS = {
    "inherits", "instantiation", "setting_id", "base_id", "renamed_from", "include",
    "description", "is_custom_defined", "user_id", "updated_time", "filament_id_old",
}
# Identity keys that are re-set on the flattened output.
IDENTITY_KEYS = {"name", "type", "from"}
# Keys that name the preset's own type; Orca's importer detects the type from them.
SETTINGS_ID_KEY = {
    "machine": "printer_settings_id",
    "process": "print_settings_id",
    "filament": "filament_settings_id",
}
# Bundle folders (and Orca's PRESET_*_NAME dirs) -> preset type.
DIR_TYPES = {
    "machine": "machine", "printer": "machine",
    "process": "process", "print": "process",
    "filament": "filament",
}
# Orca's PresetCollection::find_preset2 fallback for missing "Generic ..." parents.
GENERIC_RE = re.compile(r"^(?:.*?\b(?:\w+_)?)(Generic)\b\s+([^@]+?)\s*(?:@.*)?$")


class ResolveError(Exception):
    """A preset or one of its ancestors cannot be found, or the tree is inconsistent."""


@dataclass
class Preset:
    name: str
    type: str
    data: dict
    origin: str  # "system" or "user"
    vendor: str | None = None
    source: str = ""

    @property
    def visible(self) -> bool:
        # Orca: vendor presets with instantiation "false" are templates (config_maps only).
        if self.origin == "user":
            return True
        return str(self.data.get("instantiation", "true")).lower() == "true"

    @property
    def inherits(self) -> str:
        return self.data.get("inherits") or ""

    @property
    def includes(self) -> list:
        inc = self.data.get("include")
        if not inc:
            return []
        return [inc] if isinstance(inc, str) else list(inc)

    @property
    def renamed_from(self) -> list:
        ren = self.data.get("renamed_from")
        if not ren:
            return []
        if isinstance(ren, str):
            # Orca stores it c-style escaped ("a";"b" or a;b); good enough for the spike.
            return [s.strip().strip('"') for s in ren.split(";") if s.strip()]
        return list(ren)


@dataclass
class Resolved:
    """A preset with its whole chain merged."""

    leaf: Preset
    config: dict
    chain: list  # [leaf, parent, ..., root] (Preset objects)
    provenance: dict  # key -> name of the preset that set it
    warnings: list = field(default_factory=list)

    @property
    def system_ancestor(self) -> Preset | None:
        """Nearest system preset in the chain (the leaf itself if it is a system preset)."""
        for p in self.chain:
            if p.origin == "system" and p.visible:
                return p
        return None

    @property
    def system_name(self) -> str:
        """What the Orca CLI calls the preset's "system name"."""
        anc = self.system_ancestor
        return anc.name if anc else self.leaf.name


def _load_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def detect_type(data: dict, hint: str | None = None) -> str | None:
    """Preset type: explicit ``type``, else the folder hint, else Orca's *_settings_id rule."""
    t = data.get("type")
    if t in TYPES:
        return t
    if hint in TYPES:
        return hint
    # PresetBundle::import_json_presets checks these keys in this order.
    for ptype in TYPES:
        if SETTINGS_ID_KEY[ptype] in data:
            return ptype
    return None


class ProfileLibrary:
    """System vendor profiles plus user presets, indexed the way Orca looks them up."""

    def __init__(self) -> None:
        # vendor -> type -> name -> Preset (all presets, templates included)
        self.vendors: dict = {}
        self.vendor_versions: dict = {}
        # type -> name -> Preset
        self.user: dict = {t: {} for t in TYPES}
        self.bundles: list = []
        self.warnings: list = []

    # ---------------------------------------------------------------- loading
    def add_system_dir(self, root: Path | str, vendors: Iterable[str] | None = None) -> list:
        """Load every vendor in ``root`` that is not loaded yet. Returns vendors added."""
        root = Path(root)
        added = []
        wanted = set(vendors) if vendors else None
        for index in sorted(root.glob("*.json")):
            vendor = index.stem
            if wanted is not None and vendor not in wanted:
                continue
            if vendor in self.vendors or not (root / vendor).is_dir():
                continue
            try:
                meta = _load_json(index)
            except (OSError, ValueError, UnicodeDecodeError):
                self.warnings.append(f"{index}: unreadable vendor index, skipped")
                continue
            if not isinstance(meta, dict):
                continue
            self._load_vendor(root, vendor, meta)
            added.append(vendor)
        return added

    def _load_vendor(self, root: Path, vendor: str, meta: dict) -> None:
        presets = {t: {} for t in TYPES}
        listed = False
        for list_key, ptype in (("machine_list", "machine"), ("process_list", "process"),
                                ("filament_list", "filament")):
            for entry in meta.get(list_key) or []:
                listed = True
                sub = entry.get("sub_path")
                if not sub:
                    continue
                path = root / vendor / sub
                try:
                    data = _load_json(path)
                except (OSError, ValueError, UnicodeDecodeError):
                    self.warnings.append(f"{path}: listed in {vendor}.json but unreadable")
                    continue
                # Orca 2.5 lets a nameless include template go by its index name.
                name = data.get("name") or entry.get("name")
                presets[ptype].setdefault(name, Preset(name, ptype, data, "system", vendor, str(path)))
        if not listed:
            # Not an Orca vendor index layout; fall back to scanning the folders.
            for ptype in TYPES:
                for path in sorted((root / vendor / ptype).rglob("*.json")):
                    try:
                        data = _load_json(path)
                    except (OSError, ValueError, UnicodeDecodeError):
                        continue
                    if data.get("type") == ptype and data.get("name"):
                        presets[ptype].setdefault(
                            data["name"], Preset(data["name"], ptype, data, "system", vendor, str(path)))
        self.vendors[vendor] = presets
        self.vendor_versions[vendor] = meta.get("version", "")

    def add_user_preset(self, data: dict, source: str = "", type_hint: str | None = None) -> Preset:
        ptype = detect_type(data, type_hint)
        name = data.get("name")
        if ptype is None or not name:
            raise ResolveError(f"{source or 'preset'}: cannot tell the preset type or name")
        preset = Preset(name, ptype, data, "user", None, source)
        if name in self.user[ptype]:
            self.warnings.append(f"user {ptype} {name!r} from {source} replaces the one from "
                                 f"{self.user[ptype][name].source}")
        self.user[ptype][name] = preset
        return preset

    def add_user_path(self, path: Path | str) -> list:
        """A desktop user folder, a single JSON file, or a bundle/zip. Returns presets added."""
        path = Path(path)
        if path.is_dir():
            added = []
            for sub in sorted(path.iterdir()):
                hint = DIR_TYPES.get(sub.name)
                if not (sub.is_dir() and hint):
                    continue
                for f in sorted(sub.glob("*.json")):
                    added.append(self.add_user_preset(_load_json(f), str(f), hint))
            return added
        if zipfile.is_zipfile(path):
            return self.add_bundle(path)
        return [self.add_user_preset(_load_json(path), str(path))]

    def add_bundle(self, path: Path | str) -> list:
        """Import an Orca export: .orca_printer / .orca_filament (with bundle_structure.json)
        or a plain "Printer/Filament/Process presets.zip" (JSON files only)."""
        path = Path(path)
        added = []
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            structure = None
            if BUNDLE_STRUCTURE in names:
                structure = json.loads(z.read(BUNDLE_STRUCTURE).decode("utf-8"))
            hints = {}
            if structure:
                for key, ptype in (("printer_config", "machine"), ("process_config", "process"),
                                   ("filament_config", "filament")):
                    for member in structure.get(key) or []:
                        hints[member] = ptype
                for vendor_entry in structure.get("printer_vendor") or []:  # .orca_filament
                    for member in vendor_entry.get("filament_path") or []:
                        hints[member] = "filament"
            for member in names:
                if member == BUNDLE_STRUCTURE or not member.lower().endswith(".json"):
                    continue
                if member.endswith("/"):
                    continue
                hint = hints.get(member) or DIR_TYPES.get(member.split("/")[0])
                try:
                    data = json.loads(z.read(member).decode("utf-8"))
                except (ValueError, UnicodeDecodeError) as e:
                    raise ResolveError(f"{path}!{member}: invalid JSON ({e})") from e
                added.append(self.add_user_preset(data, f"{path.name}!{member}", hint))
        self.bundles.append({"file": str(path), "structure": structure,
                             "presets": [(p.type, p.name) for p in added]})
        return added

    # ---------------------------------------------------------------- lookup
    def _vendor_order(self, hint: str | None) -> list:
        order = []
        if hint and hint in self.vendors:
            order.append(hint)
        if LIBRARY_VENDOR in self.vendors and LIBRARY_VENDOR not in order:
            order.append(LIBRARY_VENDOR)
        order += sorted(v for v in self.vendors if v not in order)
        return order

    def _find_visible(self, ptype: str, name: str, vendor_hint: str | None) -> Preset | None:
        if name in self.user[ptype]:
            return self.user[ptype][name]
        hits = [self.vendors[v][ptype][name] for v in self._vendor_order(vendor_hint)
                if name in self.vendors[v][ptype] and self.vendors[v][ptype][name].visible]
        if len(hits) > 1:
            self.warnings.append(f"{ptype} {name!r} exists in vendors "
                                 f"{[h.vendor for h in hits]}; using {hits[0].vendor}")
        return hits[0] if hits else None

    def _renamed(self, ptype: str, name: str) -> str | None:
        for vendor in self._vendor_order(None):
            for p in self.vendors[vendor][ptype].values():
                if name in p.renamed_from:
                    return p.name
        return None

    def find(self, ptype: str, name: str, vendor_hint: str | None = None) -> Preset | None:
        """Look a preset up the way the desktop does for a *user* preset's parent
        (PresetCollection::find_preset2): user + visible system presets, renamed_from,
        then the Generic -> "@System" fallback."""
        seen = set()
        while name and name not in seen:
            seen.add(name)
            hit = self._find_visible(ptype, name, vendor_hint)
            if hit:
                return hit
            renamed = self._renamed(ptype, name)
            if not renamed:
                break
            self.warnings.append(f"{ptype} {name!r} was renamed to {renamed!r}")
            name = renamed
        if "Generic" in name:
            alt = GENERIC_RE.sub(r"Generic \2 @System", name)
            if alt != name:
                hit = self._find_visible(ptype, alt, vendor_hint)
                if hit:
                    self.warnings.append(f"{ptype} {name!r} not found; Orca falls back to {alt!r}")
                    return hit
        return None

    def _find_system_parent(self, child: Preset, name: str) -> Preset | None:
        # PresetBundle::load_vendor_configs_from_json: config_maps of the same vendor, then
        # the base bundle (OrcaFilamentLibrary) for filaments.
        own = self.vendors.get(child.vendor, {}).get(child.type, {})
        if name in own:
            return own[name]
        if child.type == "filament" and LIBRARY_VENDOR in self.vendors:
            lib = self.vendors[LIBRARY_VENDOR]["filament"]
            if name in lib:
                return lib[name]
        return None

    def get(self, ptype: str, name: str, vendor_hint: str | None = None) -> Preset:
        p = self.find(ptype, name, vendor_hint)
        if p is None:
            raise ResolveError(self._missing(ptype, name, []))
        return p

    def _missing(self, ptype: str, name: str, chain: list) -> str:
        where = " -> ".join(p.name for p in chain) or "(top level)"
        msg = f"cannot find {ptype} preset {name!r} (chain: {where})"
        templates = [v for v, t in self.vendors.items() if name in t[ptype]]
        if templates:
            msg += f"; it exists only as a non-visible template in {templates}"
        elif self.vendors:
            msg += (f"; loaded vendors: {', '.join(sorted(self.vendors))}. The vendor that "
                    "defines it may be missing from this Orca version")
        return msg

    # ---------------------------------------------------------------- resolve
    def resolve(self, ptype: str, name: str, vendor_hint: str | None = None) -> Resolved:
        return self.resolve_preset(self.get(ptype, name, vendor_hint), vendor_hint)

    def resolve_preset(self, leaf: Preset, vendor_hint: str | None = None) -> Resolved:
        chain = [leaf]
        warnings: list = []
        config, provenance = self._merge(leaf, chain, warnings, vendor_hint)
        return Resolved(leaf, config, chain, provenance, warnings)

    def _merge(self, preset: Preset, chain: list, warnings: list, vendor_hint: str | None):
        parent_name = preset.inherits
        if parent_name:
            if preset.origin == "system":
                parent = self._find_system_parent(preset, parent_name)
            else:
                parent = self.find(preset.type, parent_name, vendor_hint)
            if parent is None:
                raise ResolveError(self._missing(preset.type, parent_name, chain))
            if parent in chain:
                raise ResolveError("inheritance cycle: " + " -> ".join(p.name for p in chain + [parent]))
            chain.append(parent)
            config, provenance = self._merge(parent, chain, warnings, vendor_hint or parent.vendor)
        else:
            config, provenance = {}, {}
        for inc in preset.includes:
            target = self._find_system_parent(preset, inc) if preset.origin == "system" else None
            if target is None:
                raise ResolveError(f"{preset.name!r} includes {inc!r}, which cannot be found")
            inc_res = self.resolve_preset(target, vendor_hint)
            for k, v in inc_res.config.items():
                if k in TREE_KEYS or k in IDENTITY_KEYS:
                    continue
                config[k] = copy.deepcopy(v)
                provenance[k] = f"{inc} (include)"
        for k, v in preset.data.items():
            if k in TREE_KEYS:
                continue
            config[k] = copy.deepcopy(v)
            provenance[k] = preset.name
        variants = config.get("printer_extruder_variant") or config.get("filament_extruder_variant")
        if isinstance(variants, list) and len(variants) > 1:
            warnings.append(f"{preset.name!r} has {len(variants)} extruder variants; per-variant "
                            "merging (Orca's set_with_nil) is not implemented, lists were replaced whole")
        return config, provenance


# -------------------------------------------------------------------- output
def flatten(res: Resolved) -> dict:
    """One self-contained preset JSON for the CLI (see module docstring for the shape)."""
    out = {k: v for k, v in res.config.items() if k not in IDENTITY_KEYS}
    out["name"] = res.leaf.name
    out["type"] = res.leaf.type
    anc = res.system_ancestor
    if res.leaf.origin == "user" and anc is not None:
        out["from"] = "User"
        out["inherits"] = anc.name  # label only: what the CLI calls the system name
    else:
        out["from"] = "system"
    # The *_settings_id keys of a user preset copied from its parent would otherwise name
    # the parent; the CLI overwrites printer_settings_id but not the others in every path.
    sid = SETTINGS_ID_KEY[res.leaf.type]
    out[sid] = [res.leaf.name] if res.leaf.type == "filament" else res.leaf.name
    return dict(sorted(out.items()))


def build_trio(lib: ProfileLibrary, machine: str, process: str, filaments: list) -> dict:
    """Resolve and flatten a machine + process + filament(s) set the CLI will accept."""
    m = lib.resolve("machine", machine)
    vendor = (m.system_ancestor.vendor if m.system_ancestor else None)
    p = lib.resolve("process", process, vendor)
    fs = [lib.resolve("filament", f, vendor) for f in filaments]
    machine_json = flatten(m)
    process_json = flatten(p)
    filament_jsons = [flatten(f) for f in fs]

    system_name = m.system_name
    original = process_json.get("compatible_printers")
    process_json["compatible_printers"] = [system_name]
    warnings = list(lib.warnings) + m.warnings + p.warnings + [w for f in fs for w in f.warnings]
    if original and system_name not in original:
        warnings.append(f"process {process!r} did not list {system_name!r} in compatible_printers "
                        f"({original}); set explicitly")
    for f, fj in zip(fs, filament_jsons):
        if fj.get("compatible_printers"):
            fj["compatible_printers"] = [system_name]
    if not machine_json.get("printer_model"):
        warnings.append(f"machine {machine!r} has no printer_model after resolving")
    # Orca's default is "48x48/PNG,300x300/PNG", so only an explicit empty value disables them.
    if machine_json.get("thumbnails", None) == "":
        warnings.append("machine profile sets thumbnails to empty (F4 requires G-code thumbnails)")

    def describe(r: Resolved) -> dict:
        return {
            "name": r.leaf.name,
            "origin": r.leaf.origin,
            "system_name": r.system_name,
            "chain": [{"name": c.name, "origin": c.origin, "vendor": c.vendor,
                       "visible": c.visible} for c in r.chain],
            "keys": len(r.config),
            "provenance": r.provenance,
        }

    return {
        "machine": machine_json,
        "process": process_json,
        "filaments": filament_jsons,
        "report": {
            "machine_system_name": system_name,
            "vendor_versions": {v: lib.vendor_versions.get(v, "") for v in sorted(lib.vendors)},
            "machine": describe(m),
            "process": describe(p),
            "filaments": [describe(f) for f in fs],
            "warnings": warnings,
        },
    }


def diff_presets(old: dict, new: dict) -> dict:
    """Summary for an import screen: preset dicts are {(type, name): flat_json}."""
    added = sorted(k for k in new if k not in old)
    removed = sorted(k for k in old if k not in new)
    changed = {}
    for k in sorted(set(old) & set(new)):
        keys = sorted(x for x in set(old[k]) | set(new[k]) if old[k].get(x) != new[k].get(x))
        if keys:
            changed[k] = {x: {"old": old[k].get(x), "new": new[k].get(x)} for x in keys}
    return {"added": added, "removed": removed, "changed": changed}


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profiles", action="append", default=[], type=Path,
                    help="system profiles dir (repeatable; the first one that has a vendor wins)")
    ap.add_argument("--user", action="append", default=[], type=Path,
                    help="user preset dir, JSON file, .orca_printer/.orca_filament or .zip (repeatable)")
    ap.add_argument("--machine")
    ap.add_argument("--process")
    ap.add_argument("--filament", action="append", default=[])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--list", action="store_true", help="list user presets and their system ancestors")
    args = ap.parse_args(argv)

    lib = ProfileLibrary()
    for d in args.profiles:
        lib.add_system_dir(d)
    for u in args.user:
        lib.add_user_path(u)

    if args.list:
        for ptype in TYPES:
            for name in sorted(lib.user[ptype]):
                try:
                    r = lib.resolve(ptype, name)
                    print(f"{ptype:8} {name!r}: {len(r.config)} keys, system name {r.system_name!r}, "
                          f"chain {' -> '.join(c.name for c in r.chain)}")
                except ResolveError as e:
                    print(f"{ptype:8} {name!r}: UNRESOLVED: {e}")
        return 0

    if not (args.machine and args.process and args.filament and args.out):
        ap.error("--machine, --process, --filament and --out are required (or use --list)")
    try:
        trio = build_trio(lib, args.machine, args.process, args.filament)
    except ResolveError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    write_json(args.out / "machine.json", trio["machine"])
    write_json(args.out / "process.json", trio["process"])
    for i, f in enumerate(trio["filaments"], 1):
        write_json(args.out / f"filament_{i}.json", f)
    write_json(args.out / "report.json", trio["report"])
    rep = trio["report"]
    for kind in ("machine", "process"):
        print(f"{kind:8} {len(trio[kind])} keys  " + " -> ".join(c["name"] for c in rep[kind]["chain"]))
    for f, d in zip(trio["filaments"], rep["filaments"]):
        print(f"filament {len(f)} keys  " + " -> ".join(c["name"] for c in d["chain"]))
    for w in rep["warnings"]:
        print(f"warning: {w}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
