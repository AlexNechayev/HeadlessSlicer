#!/usr/bin/env python3
"""Generated test models (no third-party meshes) for the fidelity check.

    make_models.py box OUT.stl SX SY SZ [CX CY]   box SX x SY x SZ mm, centred on (CX, CY), z from 0
    make_models.py boxes OUT.stl SX SY SZ CX,CY [CX,CY ...]
                                                  several such boxes in one STL (one object)
    make_models.py tower OUT.stl                  40 mm "feature tower": overhang shelf, a bridge
                                                  and a hole, centred on (0, 0) (arrange it)

The 20 mm cube and the 60 mm sphere come from spikes/orca-cli/tools/make_stl.py (HS-01).
"""
import struct
import sys


def box_tris(x0, y0, z0, x1, y1, z1):
    v = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
    quads = [((0, 2, 3, 1), (0, 0, -1)), ((4, 5, 7, 6), (0, 0, 1)), ((0, 1, 5, 4), (0, -1, 0)),
             ((2, 6, 7, 3), (0, 1, 0)), ((0, 4, 6, 2), (-1, 0, 0)), ((1, 3, 7, 5), (1, 0, 0))]
    tris = []
    for (a, b, c, d), n in quads:
        tris.append((n, v[a], v[b], v[c]))
        tris.append((n, v[a], v[c], v[d]))
    return tris


def write_stl(path, tris):
    with open(path, "wb") as f:
        f.write(b"headlessslicer generated".ljust(80, b" "))
        f.write(struct.pack("<I", len(tris)))
        f.writelines(struct.pack("<12fH", *n, *a, *b, *c, 0) for n, a, b, c in tris)


def tower_tris():
    # A union of touching boxes (Orca merges the shells when slicing):
    # 20x20 base column 40 mm tall, a 10 mm overhang shelf at z 20..24 on +X,
    # two 6x20 pillars 15 mm apart joined by a 3 mm bridge deck at z 12..15 on -X.
    t = []
    t += box_tris(-10, -10, 0, 10, 10, 40)          # column
    t += box_tris(10, -10, 20, 20, 10, 24)          # unsupported shelf (overhang)
    t += box_tris(-37, -10, 0, -31, 10, 15)         # far pillar
    t += box_tris(-16, -10, 0, -10, 10, 15)         # near pillar (touches the column)
    t += box_tris(-31, -10, 12, -16, 10, 15)        # bridge deck between the pillars
    return t


def main(argv):
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    kind, out = argv[1], argv[2]
    if kind == "box":
        sx, sy, sz = (float(a) for a in argv[3:6])
        cx, cy = (float(a) for a in argv[6:8]) if len(argv) >= 8 else (sx / 2, sy / 2)
        tris = box_tris(cx - sx / 2, cy - sy / 2, 0, cx + sx / 2, cy + sy / 2, sz)
    elif kind == "boxes":
        sx, sy, sz = (float(a) for a in argv[3:6])
        tris = []
        for c in argv[6:]:
            cx, cy = (float(a) for a in c.split(","))
            tris += box_tris(cx - sx / 2, cy - sy / 2, 0, cx + sx / 2, cy + sy / 2, sz)
    elif kind == "tower":
        tris = tower_tris()
    else:
        print(__doc__, file=sys.stderr)
        return 2
    write_stl(out, tris)
    print(f"{out}: {len(tris)} triangles", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
