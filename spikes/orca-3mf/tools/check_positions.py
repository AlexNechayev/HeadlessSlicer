#!/usr/bin/env python3
"""Compare object placement in a project 3MF with EXCLUDE_OBJECT_DEFINE in the G-code.

    check_positions.py PROJECT.3mf PLATE plate_N.gcode [--json]

For each object on PLATE it prints the source centre (plate coordinates, from the build
item transforms + meshes) and the CENTER that Orca wrote into the G-code, and the delta.

It also predicts the shift from Orca 2.4.2's rules (OrcaSlicer.cpp, `shrink_to_new_bed`)
for a project 3MF sliced on a different printer:

  same bed size and same exclude area -> no shift
  source bed smaller than ours         -> shift by (our bed centre - source bed centre)
  source bed larger than ours, or the  -> centre the bbox of the plate's objects (plus the
  exclude area differs                    prime tower, if the plate uses >1 filament) on our
                                          bed (shifted by half our exclude area, if any)

"PASS" means every object moved by the same vector (layout kept), within 0.05 mm, and that
vector matches the prediction.
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import threemf  # noqa: E402

TOL = 0.05


def gcode_objects(path):
    objs, cfg = [], {}
    with open(path, errors="replace") as f:
        for line in f:
            if line.startswith("EXCLUDE_OBJECT_DEFINE"):
                name = re.search(r"NAME=(\S+)", line).group(1)
                cx, cy = (float(v) for v in re.search(r"CENTER=([-\d.]+),([-\d.]+)", line).groups())
                objs.append((name, cx, cy))
            m = re.match(r"; (printable_area|bed_exclude_area|printable_height) = (.*)", line)
            if m:
                cfg[m.group(1)] = m.group(2)
    return objs, cfg


def points(s):
    return [tuple(float(c) for c in p.split("x")) for p in s.replace(";", ",").split(",") if p]


def predict(project, plate_summary, cfg):
    _, _, ow, od = project.bed()
    oh = float(project.settings.get("printable_height", 0) or 0)
    nx0, ny0, nw, nd = threemf.bed_size([f"{x}x{y}" for x, y in points(cfg["printable_area"])])
    nh = float(cfg.get("printable_height", 0) or 0)
    old_ex = project.settings.get("bed_exclude_area") or []
    new_ex = [f"{x:g}x{y:g}" for x, y in points(cfg.get("bed_exclude_area", ""))]
    norm = [f"{x:g}x{y:g}" for x, y in points(",".join(old_ex))] if old_ex else []
    # Orca's plate bbox includes printable="0" instances too (verified on a 7-plate project)
    objs = plate_summary["objects"]
    bx0 = min(o["bbox_on_plate"][0] for o in objs)
    by0 = min(o["bbox_on_plate"][1] for o in objs)
    bx1 = max(o["bbox_on_plate"][2] for o in objs)
    by1 = max(o["bbox_on_plate"][3] for o in objs)
    if ow > nw or od > nd or (oh and nh and oh > nh):
        rule = "source bed larger -> centre layout bbox on our bed"
    elif ow < nw or od < nd:
        rule = "source bed smaller -> keep offset from bed centre"
        return rule, ((nw - ow) / 2, (nd - od) / 2)
    elif new_ex and new_ex != norm:
        rule = "exclude area differs -> centre layout bbox on our bed"
    else:
        return "same bed -> no shift", (0.0, 0.0)
    ex = points(",".join(new_ex)) if new_ex else []
    exw = ex[2][0] - ex[0][0] if len(ex) >= 4 else 0.0
    exd = ex[2][1] - ex[0][1] if len(ex) >= 4 else 0.0
    cx, cy = (nw + exw) / 2, (nd + exd) / 2
    note = ""
    if plate_summary["multi_filament"] and project.settings.get("wipe_tower_x"):
        note = " (prime tower bbox not modelled: expect a mismatch)"
    return rule + note, (cx - (bx0 + bx1) / 2, cy - (by0 + by1) / 2)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 3:
        sys.exit(__doc__)
    path, plate_id, gcode = args[0], int(args[1]), args[2]
    project = threemf.Project(path)
    summary = project.summary()
    plate = next(p for p in summary["plates"] if p["id"] == plate_id)
    gobjs, cfg = gcode_objects(gcode)
    rule, (px, py) = predict(project, plate, cfg)
    rows, deltas = [], []
    for o in plate["objects"]:
        if not o["printable"]:
            rows.append((o["name"] + " [printable=0, skipped]", o["center_on_plate"], "skip", None))
            continue
        prefix = re.sub(r"[^A-Za-z0-9]", "_", o["name"] or "")
        match = [g for g in gobjs if re.sub(r"[^A-Za-z0-9]", "_", g[0]).startswith(prefix + "_id_")]
        if not match:
            rows.append((o["name"], o["center_on_plate"], None, None))
            continue
        g = match.pop(0)
        gobjs.remove(g)
        d = (round(g[1] - o["center_on_plate"][0], 3), round(g[2] - o["center_on_plate"][1], 3))
        deltas.append(d)
        rows.append((o["name"], o["center_on_plate"], (g[1], g[2]), d))
    rigid = bool(deltas) and all(abs(d[0] - deltas[0][0]) <= TOL and abs(d[1] - deltas[0][1]) <= TOL
                                 for d in deltas)
    predicted = bool(deltas) and abs(deltas[0][0] - px) <= TOL and abs(deltas[0][1] - py) <= TOL
    missing = [r[0] for r in rows if r[2] is None]
    rows = [r if r[2] != "skip" else (r[0], r[1], None, None) for r in rows]
    result = {
        "plate": plate_id, "rule": rule, "predicted_shift": [round(px, 3), round(py, 3)],
        "objects": [{"name": r[0], "source_center": r[1], "gcode_center": r[2], "delta": r[3]} for r in rows],
        "layout_kept": rigid and not missing, "matches_prediction": predicted,
    }
    if "--json" in sys.argv:
        print(json.dumps(result, indent=2))
        return
    print(f"plate {plate_id}: {rule}; predicted shift ({px:.3f}, {py:.3f})")
    for name, src, g, d in rows:
        gs = f"({g[0]:8.3f}, {g[1]:8.3f})" if g else "      (not in G-code)"
        ds = f"({d[0]:8.3f}, {d[1]:8.3f})" if d else ""
        print(f"  {name[:34]:34s} source ({src[0]:8.3f}, {src[1]:8.3f})  gcode {gs}  delta {ds}")
    verdict = "PASS" if rigid and predicted and not missing else "FAIL"
    print(f"  layout kept (rigid shift): {rigid and not missing}; shift as predicted: {predicted} -> {verdict}")


if __name__ == "__main__":
    main()
