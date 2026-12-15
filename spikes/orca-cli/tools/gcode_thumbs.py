#!/usr/bin/env python3
"""Render an STL and embed it as PrusaSlicer/Orca-style thumbnails in a G-code file.

Why this exists: OrcaSlicer's CLI calls `export_gcode(..., thumbnail_cb=nullptr)`, so
G-code written by the CLI never contains a thumbnail block, whatever the printer
profile's `thumbnails` setting says (see FINDINGS.md). Moonraker/Mainsail/Fluidd read
the standard block below, so the worker has to add it itself.

    gcode_thumbs.py MODEL.stl FILE.gcode [SIZES]

SIZES defaults to the `; thumbnails = 48x48/PNG, 300x300/PNG` line Orca writes into the
G-code config block (i.e. the printer profile's `thumbnails` value). Only PNG is produced.
The block is inserted right after `; HEADER_BLOCK_END`, where Orca puts it in the GUI.

Pure standard library so it runs anywhere; it is a spike-quality z-buffer rasterizer
(fine for small/medium meshes, slow for 500k+ triangles). The real worker should use
numpy (or a GL/offscreen renderer) and render the arranged plate, not the raw STL.
"""
import base64
import math
import re
import struct
import sys
import zlib


def read_stl(path):
    data = open(path, "rb").read()
    tris = []
    if len(data) >= 84:
        n = struct.unpack_from("<I", data, 80)[0]
        if 84 + n * 50 == len(data):
            for i in range(n):
                v = struct.unpack_from("<12f", data, 84 + i * 50)
                tris.append((v[3:6], v[6:9], v[9:12]))
            return tris
    # ASCII fallback
    pts = [tuple(map(float, m)) for m in re.findall(
        rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)]
    return [tuple(pts[i:i + 3]) for i in range(0, len(pts) - 2, 3)]


def png_bytes(w, h, rgba):
    raw = b"".join(b"\0" + bytes(rgba[y * w * 4:(y + 1) * w * 4]) for y in range(h))

    def chunk(tag, payload):
        c = struct.pack(">I", len(payload)) + tag + payload
        return c + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def render(tris, w, h, color=(0x2E, 0x9E, 0x6B), ss=2):
    """Isometric-ish view from front-right-above, flat shaded, transparent background."""
    W, H = w * ss, h * ss
    az, el = math.radians(-35), math.radians(-60)
    ca, sa, ce, se = math.cos(az), math.sin(az), math.cos(el), math.sin(el)

    def xf(p):
        x, y, z = p
        x, y = x * ca - y * sa, x * sa + y * ca          # rotate around Z
        y, z = y * ce - z * se, y * se + z * ce          # tilt around X
        return x, y, z

    proj = [tuple(xf(p) for p in t) for t in tris]
    if not proj:
        return bytes(4 * w * h)
    xs = [p[0] for t in proj for p in t]
    ys = [p[1] for t in proj for p in t]
    span = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
    scale = 0.9 * min(W, H) / span
    cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    zbuf = [-1e30] * (W * H)
    cbuf = [None] * (W * H)
    light = (-0.4, 0.7, 0.6)
    ln = math.sqrt(sum(c * c for c in light))
    light = tuple(c / ln for c in light)

    for t in proj:
        (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = t
        nx = (y1 - y0) * (z2 - z0) - (z1 - z0) * (y2 - y0)
        ny = (z1 - z0) * (x2 - x0) - (x1 - x0) * (z2 - z0)
        nz = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        nl = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        shade = 0.35 + 0.65 * abs(nx * light[0] + ny * light[1] + nz * light[2]) / nl
        rgb = tuple(min(255, int(c * shade)) for c in color)
        sx = [(p[0] - cx) * scale + W / 2 for p in t]
        sy = [H / 2 - (p[1] - cy) * scale for p in t]
        area = (sx[1] - sx[0]) * (sy[2] - sy[0]) - (sx[2] - sx[0]) * (sy[1] - sy[0])
        if abs(area) < 1e-12:
            continue
        minx, maxx = max(0, int(min(sx))), min(W - 1, int(max(sx)) + 1)
        miny, maxy = max(0, int(min(sy))), min(H - 1, int(max(sy)) + 1)
        for py in range(miny, maxy + 1):
            fy = py + 0.5
            for px in range(minx, maxx + 1):
                fx = px + 0.5
                w0 = ((sx[1] - fx) * (sy[2] - fy) - (sx[2] - fx) * (sy[1] - fy)) / area
                w1 = ((sx[2] - fx) * (sy[0] - fy) - (sx[0] - fx) * (sy[2] - fy)) / area
                w2 = 1.0 - w0 - w1
                if w0 < 0 or w1 < 0 or w2 < 0:
                    continue
                z = w0 * t[0][2] + w1 * t[1][2] + w2 * t[2][2]
                i = py * W + px
                if z > zbuf[i]:
                    zbuf[i] = z
                    cbuf[i] = rgb

    out = bytearray(4 * w * h)
    for y in range(h):
        for x in range(w):
            r = g = b = a = 0
            for dy in range(ss):
                for dx in range(ss):
                    c = cbuf[(y * ss + dy) * W + x * ss + dx]
                    if c:
                        r, g, b, a = r + c[0], g + c[1], b + c[2], a + 1
            if a:
                o = 4 * (y * w + x)
                out[o:o + 4] = bytes((r // a, g // a, b // a, 255 * a // (ss * ss)))
    return bytes(out)


def thumbnail_block(png, w, h):
    b64 = base64.b64encode(png).decode()
    lines = [";", "; THUMBNAIL_BLOCK_START", f"; thumbnail begin {w}x{h} {len(b64)}"]
    lines += ["; " + b64[i:i + 78] for i in range(0, len(b64), 78)]
    lines += ["; thumbnail end", "; THUMBNAIL_BLOCK_END", ";", ""]
    return "\n".join(lines)


def main(argv):
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    stl, gcode = argv[1], argv[2]
    text = open(gcode, encoding="utf-8", errors="surrogateescape").read()
    if "; thumbnail begin" in text:
        print(f"{gcode}: already has thumbnails, nothing to do", file=sys.stderr)
        return 0
    sizes = argv[3] if len(argv) > 3 else None
    if sizes is None:
        m = re.search(r"^; thumbnails = (.*)$", text, re.M)
        sizes = m.group(1) if m else "48x48/PNG,300x300/PNG"
    color = (0x2E, 0x9E, 0x6B)
    m = re.search(r"^; filament_colour = #([0-9A-Fa-f]{6})", text, re.M)
    if m:
        color = tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    tris = read_stl(stl)
    blocks = []
    for spec in sizes.split(","):
        m = re.match(r"\s*(\d+)x(\d+)(?:/(\w+))?", spec)
        if not m:
            continue
        w, h, fmt = int(m.group(1)), int(m.group(2)), (m.group(3) or "PNG").upper()
        if fmt != "PNG":
            print(f"skipping {spec.strip()}: only PNG supported", file=sys.stderr)
            continue
        blocks.append(thumbnail_block(png_bytes(w, h, render(tris, w, h, color)), w, h))
    marker = "; HEADER_BLOCK_END\n"
    pos = text.find(marker)
    pos = pos + len(marker) if pos >= 0 else 0
    text = text[:pos] + "\n" + "".join(blocks) + text[pos:]
    open(gcode, "w", encoding="utf-8", errors="surrogateescape").write(text)
    print(f"{gcode}: embedded {len(blocks)} thumbnail(s): {sizes}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
