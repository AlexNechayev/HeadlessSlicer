#!/usr/bin/env python3
"""Flatten an OrcaSlicer system preset into a self-contained JSON file.

Orca's bundled presets (resources/profiles/<Vendor>/{machine,process,filament}/*.json)
form an `inherits` chain by preset *name*, e.g.

    MyKlipper 0.4 nozzle -> fdm_klipper_common -> fdm_machine_common

This walks the chain (same vendor first, then OrcaFilamentLibrary as Orca itself
does for filaments), merges parent-first so child keys win, and writes one JSON
with no `inherits` and `"from": "system"`, suitable for `orca-slicer --load-settings/--load-filaments`.

Usage:
    flatten_profile.py PROFILES_DIR VENDOR TYPE "PRESET NAME" OUT.json [key=value ...]

    TYPE is machine | process | filament. Extra key=value pairs override keys in
    the flattened result (value parsed as JSON if possible, else kept as string).
"""
import json
import sys
from pathlib import Path

# Keys that describe the preset's place in the system tree rather than settings.
DROP_KEYS = {"inherits", "instantiation", "setting_id", "base_id", "filament_id_old"}
FALLBACK_VENDORS = ["OrcaFilamentLibrary"]


def index_vendor(profiles: Path, vendor: str, ptype: str) -> dict:
    out = {}
    root = profiles / vendor / ptype
    if not root.is_dir():
        return out
    for f in sorted(root.rglob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        name = data.get("name")
        if name and data.get("type") == ptype:
            out.setdefault(name, data)
    return out


def resolve(name: str, indexes: list, chain: list) -> dict:
    for idx in indexes:
        if name in idx:
            data = idx[name]
            break
    else:
        raise SystemExit(f"unresolved preset {name!r} (chain: {' -> '.join(chain)})")
    if name in chain:
        raise SystemExit(f"inheritance cycle: {' -> '.join(chain + [name])}")
    chain = chain + [name]
    parent = data.get("inherits")
    merged = resolve(parent, indexes, chain) if parent else {"_chain": chain}
    merged.update(data)
    return merged


def main(argv):
    if len(argv) < 6:
        print(__doc__, file=sys.stderr)
        return 2
    profiles, vendor, ptype, name, out = Path(argv[1]), argv[2], argv[3], argv[4], Path(argv[5])
    indexes = [index_vendor(profiles, v, ptype) for v in [vendor] + FALLBACK_VENDORS]
    flat = resolve(name, indexes, [])
    chain = flat.pop("_chain")
    for k in DROP_KEYS:
        flat.pop(k, None)
    flat["name"] = name
    flat["type"] = ptype
    # The CLI checks process.compatible_printers against the machine's "system name":
    # the machine's own name when from == "system", else its `inherits` value. A flattened
    # file has no inherits, so mark it "system" (pass from=User inherits="..." to mimic a
    # desktop user preset instead; see FINDINGS.md).
    flat["from"] = "system"
    for kv in argv[6:]:
        k, _, v = kv.partition("=")
        try:
            flat[k] = json.loads(v)
        except json.JSONDecodeError:
            flat[k] = v
    out.write_text(json.dumps(dict(sorted(flat.items())), indent=4) + "\n", encoding="utf-8")
    print(f"{out}: {len(flat)} keys, chain {' -> '.join(reversed(chain))}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
