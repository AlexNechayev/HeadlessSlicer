"""Generate the spike's PNG app icons with nothing but the standard library.

    uv run make_icons.py      # writes static/icons/*.png

A dark square with a nozzle, a part being printed and the bed. Everything sits
inside the central 80 % circle, so the same art works as a maskable icon.
iOS ignores transparency in home-screen icons, so the icons are fully opaque.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent / "static" / "icons"

BG = (31, 41, 55)        # slate-800
ORANGE = (249, 115, 22)  # orange-500
PART = (253, 230, 138)   # amber-200
BED = (229, 231, 235)    # gray-200


def color_at(x: float, y: float) -> tuple[int, int, int]:
    """x, y in [0, 1). Later shapes paint over earlier ones."""
    c = BG
    if 0.22 <= x <= 0.78 and 0.72 <= y <= 0.77:  # bed
        c = BED
    if 0.34 <= x <= 0.66 and 0.56 <= y <= 0.72:  # printed part with layer lines
        c = BG if any(abs(y - ly) < 0.006 for ly in (0.6, 0.64, 0.68)) else PART
    if 0.38 <= x <= 0.62 and 0.18 <= y <= 0.36:  # nozzle body
        c = ORANGE
    if 0.36 <= y <= 0.46 and abs(x - 0.5) <= 0.08 * (0.46 - y) / 0.10:  # nozzle tip
        c = ORANGE
    if 0.47 <= y <= 0.55 and abs(x - 0.5) <= 0.012:  # extruded strand
        c = ORANGE
    return c


def render(size: int, ss: int = 4) -> bytes:
    rows = []
    for py in range(size):
        row = bytearray([0])  # PNG filter type 0
        for px in range(size):
            r = g = b = 0
            for sy in range(ss):
                for sx in range(ss):
                    cr, cg, cb = color_at((px + (sx + 0.5) / ss) / size, (py + (sy + 0.5) / ss) / size)
                    r += cr; g += cg; b += cb
            n = ss * ss
            row += bytes((r // n, g // n, b // n))
        rows.append(bytes(row))
    return b"".join(rows)


def png(size: int) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)  # 8-bit RGB
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(render(size), 9)) + chunk(b"IEND", b""))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, size in (("icon-192.png", 192), ("icon-512.png", 512),
                       ("icon-maskable-512.png", 512), ("apple-touch-icon.png", 180)):
        (OUT / name).write_bytes(png(size))
        print(f"wrote {OUT / name} ({size}x{size})")


if __name__ == "__main__":
    main()
