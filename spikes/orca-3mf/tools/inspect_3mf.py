#!/usr/bin/env python3
"""Plate picker data for a project 3MF, and plate thumbnail extraction.

    inspect_3mf.py PROJECT.3mf                 full JSON summary (plates, objects, positions,
                                               filaments/extruders, paint, per-object overrides)
    inspect_3mf.py PROJECT.3mf --brief         one line per plate
    inspect_3mf.py PROJECT.3mf --thumb N OUT   write Metadata/plate_N.png to OUT
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import threemf  # noqa: E402


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    p = threemf.Project(sys.argv[1])
    if "--thumb" in sys.argv:
        i = sys.argv.index("--thumb")
        n, out = int(sys.argv[i + 1]), sys.argv[i + 2]
        plate = next(x for x in p.plates if x["id"] == n)
        name = plate["thumbnail"] if plate["thumbnail"] in p.names else f"Metadata/plate_{n}.png"
        with open(out, "wb") as f:
            f.write(p.zip.read(name))
        print(f"{name} -> {out}")
        return
    s = p.summary()
    if "--brief" in sys.argv:
        print(f"  {s['file']}: {s['application']}, printer {s['printer']!r}, "
              f"{len(s['filaments'])} filament(s), {len(s['plates'])} plate(s)")
        for pl in s["plates"]:
            names = ", ".join(o["name"] + ("" if o["printable"] else " (off)") for o in pl["objects"])
            print(f"    plate {pl['id']} {pl['name']!r}: {len(pl['objects'])} object(s) [{names}]"
                  f" thumb={pl['thumbnail']} multi_filament={pl['multi_filament']}"
                  f" plate_settings={pl['plate_settings']}")
        return
    print(json.dumps(s, indent=2))


if __name__ == "__main__":
    main()
