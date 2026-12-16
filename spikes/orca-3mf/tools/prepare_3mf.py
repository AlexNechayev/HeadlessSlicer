#!/usr/bin/env python3
"""Pre-process a Bambu/Orca project 3MF so the Orca CLI slices it with *our* settings only.

    prepare_3mf.py IN.3mf OUT.3mf [--keep-filaments] [--strip-object-settings]
                                  [--bed-from machine.json] [--report]

What it does (each step is justified in ../FINDINGS.md):

1. Replaces Metadata/project_settings.config with a skeleton that keeps only the keys the
   CLI needs to recognise the source printer and its bed (names, printable_area,
   bed_exclude_area, printable_height, nozzle_diameter, version). Every other embedded
   setting is dropped, so any key our flattened profiles do not define falls back to
   Orca's built-in default (exactly as for an STL), instead of leaking from the 3MF.
   With --bed-from, the skeleton gets *our* bed geometry instead, so Orca applies no
   re-centring shift at all (absolute source coordinates are kept).
2. Flattens to one filament (default): every object/part "extruder" becomes 1, all
   paint_color attributes (multi-material painting) are removed, colour-change and
   tool-change entries are dropped from Metadata/custom_gcode_per_layer.xml (pauses and
   custom G-code are kept), the filament lists in the skeleton have one entry.
   --keep-filaments skips this step (then pass one --load-filaments entry per slot).
3. Removes stale or foreign extras: old sliced G-code and its JSON/MD5 per plate,
   filament_sequence.json, embedded user presets (Metadata/*_settings_*.config, print_profile).
4. --strip-object-settings also removes per-object / per-part setting overrides (e.g. an
   object-level wall_loops) and layer_config_ranges.xml. Without it they are KEPT: they
   are part of the designer's layout intent and Orca applies them on top of our process.

Plates, object transforms, part matrices, modifiers, support/seam painting, plate names and
plate thumbnails are untouched. Select the plate with the CLI (--slice N).
"""

from __future__ import annotations

import json
import re
import sys
import zipfile

# Keys the Orca 2.4.2 CLI reads from a project's config before loading ours
# (OrcaSlicer.cpp, after Model::read_from_file) or uses for the bed-shift logic.
SKELETON_KEYS = [
    "from", "name", "version",
    "printer_settings_id", "printer_model", "printer_variant", "print_settings_id",
    "filament_settings_id", "inherits_group", "nozzle_diameter",
    "printable_area", "bed_exclude_area", "printable_height",
]
FILAMENT_LIST_KEYS = ["filament_settings_id"]
OBJECT_KEEP_KEYS = {"name", "extruder", "matrix", "source_file", "source_object_id",
                    "source_volume_id", "source_offset_x", "source_offset_y", "source_offset_z"}
DROP_FILES = re.compile(
    r"^Metadata/(plate_\d+\.gcode(\.md5)?|plate_\d+\.json|filament_sequence\.json"
    r"|print_profile\.config|(process|filament|machine)_settings_\d+\.config)$"
)


def skeleton(settings: dict, single_filament: bool, bed: dict | None) -> dict:
    s = {k: settings[k] for k in SKELETON_KEYS if k in settings}
    if single_filament:
        for k in FILAMENT_LIST_KEYS:
            if isinstance(s.get(k), list):
                s[k] = s[k][:1]
        if isinstance(s.get("inherits_group"), list) and len(s["inherits_group"]) >= 2:
            g = s["inherits_group"]
            s["inherits_group"] = [g[0], g[1], g[-1]]
    if bed:
        for k in ("printable_area", "bed_exclude_area", "printable_height"):
            if k in bed:
                s[k] = bed[k]
    return s


def rewrite_model_settings(xml: str, single_filament: bool, strip_settings: bool, report: list) -> str:
    def meta(m):
        key = m.group(1)
        if single_filament and key == "extruder" and m.group(2) != "1":
            report.append(f"extruder {m.group(2)} -> 1")
            return m.group(0).replace(f'value="{m.group(2)}"', 'value="1"')
        return m.group(0)

    out = re.sub(r'<metadata key="([^"]+)" value="([^"]*)"\s*/>', meta, xml)
    if strip_settings:
        # inside <object> ... </object> only (plate-level metadata is not a print setting
        # we strip here, except print_sequence, handled below)
        def strip_obj(block):
            def drop(m):
                if m.group(1) in OBJECT_KEEP_KEYS:
                    return m.group(0)
                report.append(f"object setting {m.group(1)}={m.group(2)} removed")
                return ""
            return re.sub(r'[ \t]*<metadata key="([^"]+)" value="([^"]*)"\s*/>\n?', drop, block.group(0))
        out = re.sub(r"<object id=.*?</object>", strip_obj, out, flags=re.S)

        def plate_seq(m):
            report.append(f"plate setting {m.group(1)}={m.group(2)} removed")
            return ""
        out = re.sub(r'[ \t]*<metadata key="(print_sequence|first_layer_print_sequence|'
                     r'other_layers_print_sequence[^"]*|spiral_mode)" value="([^"]*)"\s*/>\n?',
                     plate_seq, out)
    # stale slice results referenced from the plates
    out = re.sub(r'[ \t]*<metadata key="(gcode_file|pattern_bbox_file)" value="[^"]*"\s*/>\n?', "", out)
    return out


def rewrite_custom_gcode(xml: str, report: list) -> str:
    # CustomGCode::Type: 0 ColorChange, 1 PausePrint, 2 ToolChange, 3 Template, 4 Custom
    def layer(m):
        t = re.search(r'type="(\d+)"', m.group(0))
        if t and t.group(1) in ("0", "2"):
            report.append("colour/tool change at " + (re.search(r'top_z="([^"]*)"', m.group(0)) or [None, "?"])[1])
            return ""
        return m.group(0)
    return re.sub(r"[ \t]*<layer\b[^>]*/>\n?", layer, xml)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    if len(args) < 2:
        sys.exit(__doc__)
    src, dst = args[0], args[1]
    single = "--keep-filaments" not in flags
    strip = "--strip-object-settings" in flags
    bed = None
    if "--bed-from" in flags:
        bed = json.load(open(args[2]))
    report: list[str] = []
    paint_re = re.compile(rb'\s+paint_color="[^"]*"')
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            name = info.filename
            if DROP_FILES.match(name) or (strip and name == "Metadata/layer_config_ranges.xml"):
                report.append(f"dropped {name}")
                continue
            data = zin.read(name)
            if name == "Metadata/project_settings.config":
                settings = json.loads(data)
                sk = skeleton(settings, single, bed)
                report.append(f"project_settings: kept {len(sk)} of {len(settings)} keys")
                data = (json.dumps(sk, indent=4) + "\n").encode()
            elif name == "Metadata/model_settings.config":
                data = rewrite_model_settings(data.decode(), single, strip, report).encode()
            elif name == "Metadata/custom_gcode_per_layer.xml" and single:
                data = rewrite_custom_gcode(data.decode(), report).encode()
            elif single and name.endswith(".model") and b"paint_color" in data:
                n = len(paint_re.findall(data))
                data = paint_re.sub(b"", data)
                report.append(f"{name}: removed paint_color from {n} triangles")
            zout.writestr(info, data)
    if "--report" in flags:
        counts: dict[str, int] = {}
        for r in report:
            counts[r] = counts.get(r, 0) + 1
        for r, n in counts.items():
            print(f"  {r}" + (f" (x{n})" if n > 1 else ""))


if __name__ == "__main__":
    main()
