#!/usr/bin/env python3
"""Generate small binary STL test fixtures (no third-party models).

    make_stl.py cube  OUT.stl SIZE_MM          axis-aligned cube, min corner at origin
    make_stl.py broken OUT.stl                 cube with two faces removed (open mesh)
    make_stl.py sphere OUT.stl DIAMETER_MM N   UV sphere, N segments (2*N*N triangles), for timing
"""
import math
import struct
import sys


def cube_tris(s):
    v = [(x * s, y * s, z * s) for z in (0, 1) for y in (0, 1) for x in (0, 1)]
    # vertex index = x + 2y + 4z; faces wound counter-clockwise seen from outside
    quads = {
        "bottom": (0, 2, 3, 1), "top": (4, 5, 7, 6),
        "front": (0, 1, 5, 4), "back": (2, 6, 7, 3),
        "left": (0, 4, 6, 2), "right": (1, 3, 7, 5),
    }
    normals = {"bottom": (0, 0, -1), "top": (0, 0, 1), "front": (0, -1, 0),
               "back": (0, 1, 0), "left": (-1, 0, 0), "right": (1, 0, 0)}
    tris = []
    for face, (a, b, c, d) in quads.items():
        n = normals[face]
        tris.append((face, n, v[a], v[b], v[c]))
        tris.append((face, n, v[a], v[c], v[d]))
    return tris


def sphere_tris(r, n):
    def p(i, j):
        th, ph = math.pi * i / n, 2 * math.pi * j / n
        return (r * math.sin(th) * math.cos(ph), r * math.sin(th) * math.sin(ph), r + r * math.cos(th))
    tris = []
    for i in range(n):
        for j in range(n):
            a, b, c, d = p(i, j), p(i + 1, j), p(i + 1, j + 1), p(i, j + 1)
            if i != n - 1:
                tris.append(("s", (0, 0, 0), a, b, c))
            if i != 0:
                tris.append(("s", (0, 0, 0), a, c, d))
    return tris


def write(path, tris, header):
    with open(path, "wb") as f:
        f.write(header.encode().ljust(80, b"\0")[:80])
        f.write(struct.pack("<I", len(tris)))
        for _, n, *pts in tris:
            f.write(struct.pack("<3f", *n))
            for p in pts:
                f.write(struct.pack("<3f", *p))
            f.write(b"\0\0")


def main(argv):
    if len(argv) >= 4 and argv[1] == "cube":
        size = float(argv[3])
        write(argv[2], cube_tris(size), f"HeadlessSlicer test cube {size:g} mm")
    elif len(argv) >= 3 and argv[1] == "broken":
        tris = [t for t in cube_tris(20.0) if t[0] not in ("top", "right")]
        write(argv[2], tris, "HeadlessSlicer broken open cube")
    elif len(argv) >= 5 and argv[1] == "sphere":
        d, n = float(argv[3]), int(argv[4])
        write(argv[2], sphere_tris(d / 2, n), f"HeadlessSlicer test sphere {d:g} mm n={n}")
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
