#!/usr/bin/env python3
"""Copy a small vendor-only subset of Orca's bundled profiles into tests/fixtures/profiles.

    make_fixtures.py ORCA_PROFILES_DIR

ORCA_PROFILES_DIR is Orca 2.4.2's resources/profiles (the Mac app's
Contents/Resources/profiles, or /opt/orca/resources/profiles in the HS-01 image).
Only the presets named in WANTED and their inherits chains are copied, with trimmed
vendor index files. Nothing here comes from a user's own presets.
"""
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "fixtures" / "profiles"
WANTED = {
    "Custom": {
        "machine": ["MyKlipper 0.4 nozzle"],
        "process": ["0.20mm Standard @MyKlipper"],
        "filament": [],
    },
    "Voron": {
        "machine": ["Voron 2.4 350 0.4 nozzle"],
        "process": ["0.20mm Standard @Voron"],
        "filament": [],
    },
    "OrcaFilamentLibrary": {
        "machine": [],
        "process": [],
        "filament": ["Generic PLA @System", "Generic PETG @System"],
    },
}
LISTS = {"machine": "machine_list", "process": "process_list", "filament": "filament_list"}


def main(argv):
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    src = Path(argv[1])
    if OUT.exists():
        shutil.rmtree(OUT)
    for vendor, wanted in WANTED.items():
        index = json.loads((src / f"{vendor}.json").read_text(encoding="utf-8"))
        trimmed = {k: v for k, v in index.items() if not isinstance(v, list)}
        for ptype, list_key in LISTS.items():
            by_name = {e["name"]: e["sub_path"] for e in index.get(list_key, [])}
            keep, todo = [], list(wanted[ptype])
            while todo:
                name = todo.pop()
                if name in keep or name not in by_name:
                    continue  # parent in another vendor (OrcaFilamentLibrary)
                keep.append(name)
                data = json.loads((src / vendor / by_name[name]).read_text(encoding="utf-8"))
                if data.get("inherits"):
                    todo.append(data["inherits"])
            # Orca loads the list in order, so keep the index order (parents first).
            entries = [e for e in index.get(list_key, []) if e["name"] in keep]
            trimmed[list_key] = entries
            for e in entries:
                dst = OUT / vendor / e["sub_path"]
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src / vendor / e["sub_path"], dst)
        (OUT / f"{vendor}.json").write_text(json.dumps(trimmed, indent=4) + "\n", encoding="utf-8")
        print(f"{vendor}: " + ", ".join(f"{len(trimmed[k])} {k}" for k in LISTS.values()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
