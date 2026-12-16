#!/usr/bin/env python3
"""Generate small Bambu Studio / OrcaSlicer-style project 3MFs (no third-party models).

    make_3mf.py OUT_DIR            write every fixture below into OUT_DIR

Fixtures (all tiny, deterministic):

  bambu_multiplate.3mf   "BambuStudio-01.10.01.50", X1C 256x256 bed with its 18x28 exclude
                         area, production-extension layout (3D/Objects/*.model).
                         plate 1 "Cubes": 20 mm cube rotated 30 deg at (70,90) and a 15 mm
                                 cube at (190,170) with a per-object wall_loops=5 override;
                                 plate-level print_sequence = by object
                         plate 2 "Cylinder": d30 x 10 mm cylinder at (128,128)
                         plate 3 "Small": 10 mm cube at (40,40)
  orca_multiplate.3mf    "OrcaSlicer-2.3.1", 250x250 bed (same as our fixture printer), inline
                         meshes; plate 1: cubes at (60,60) and (180,150); plate 2: cylinder
                         at (125,125)
  orca_small_bed.3mf     same objects, but saved for a 180x180 printer
  bambu_multicolour.3mf  2 filaments: a two-part "badge" (base on filament 1, top block on
                         filament 2), a cube painted with filament 2 on its top face
                         (paint_color), and a cube assigned to filament 2. Prime tower on.
  bambu_wide_layout.3mf  two 30 mm cubes at x=16 and x=240: fits the 256 bed, not a 250 one.

Every project_settings.config carries "canary" values that our profiles must override
(layer_height 0.28, wall_loops 6, sparse_infill_density 40%) and canaries for keys our
flattened profiles do NOT define (wall_generator classic, seam_gap 15%, fuzzy_skin
external, only_one_wall_top 1), to show which embedded settings leak into the slice.
"""

from __future__ import annotations

import json
import math
import os
import struct
import sys
import zipfile
import zlib

# ---------------------------------------------------------------- meshes ------------


def box(sx, sy, sz):
    """Axis-aligned box with its min corner at the origin: (vertices, triangles)."""
    v = [(x * sx, y * sy, z * sz) for z in (0, 1) for y in (0, 1) for x in (0, 1)]
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    t = []
    for a, b, c, d in quads:
        t += [(a, b, c), (a, c, d)]
    return v, t


def cylinder(r, h, n=32):
    v = [(0.0, 0.0, 0.0), (0.0, 0.0, h)]
    for i in range(n):
        a = 2 * math.pi * i / n
        v += [(r * math.cos(a), r * math.sin(a), 0.0), (r * math.cos(a), r * math.sin(a), h)]
    t = []
    for i in range(n):
        b0, t0 = 2 + 2 * i, 3 + 2 * i
        b1, t1 = 2 + 2 * ((i + 1) % n), 3 + 2 * ((i + 1) % n)
        t += [(0, b1, b0), (1, t0, t1), (b0, b1, t1), (b0, t1, t0)]
    return v, t


def centred(mesh):
    """Move a mesh so its XY bbox centre is at 0,0 and it sits on z=0 (as slicers store it)."""
    v, t = mesh
    xs, ys, zs = zip(*v)
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    return [(x - cx, y - cy, z - min(zs)) for x, y, z in v], t


def tf(tx=0.0, ty=0.0, tz=0.0, rz_deg=0.0):
    c, s = math.cos(math.radians(rz_deg)), math.sin(math.radians(rz_deg))
    # 3MF row-vector form: x' = x*m00 + y*m10 + ..., so row 0 is the image of the x axis
    return (c, s, 0, -s, c, 0, 0, 0, 1, tx, ty, tz)


def fmt(t):
    return " ".join(f"{x:.9g}" for x in t)


# ---------------------------------------------------------------- PNG ---------------


def png(width, height, pixels):
    """pixels: list of rows of (r,g,b,a)."""
    raw = b"".join(b"\0" + bytes(c for px in row for c in px) for row in pixels)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def plate_png(bed_w, bed_d, footprints, size=128):
    """Top-down plate thumbnail: grey bed, each object's XY triangles filled in its colour."""
    px = [[(60, 60, 64, 255)] * size for _ in range(size)]
    for tris, colour in footprints:
        for (ax, ay), (bx, by), (cx, cy) in tris:
            pts = [(ax / bed_w * size, (1 - ay / bed_d) * size), (bx / bed_w * size, (1 - by / bed_d) * size),
                   (cx / bed_w * size, (1 - cy / bed_d) * size)]
            x0, x1 = int(max(0, min(p[0] for p in pts))), int(min(size - 1, max(p[0] for p in pts)))
            y0, y1 = int(max(0, min(p[1] for p in pts))), int(min(size - 1, max(p[1] for p in pts)))
            (p0x, p0y), (p1x, p1y), (p2x, p2y) = pts
            den = (p1y - p2y) * (p0x - p2x) + (p2x - p1x) * (p0y - p2y)
            if abs(den) < 1e-12:
                continue
            for y in range(y0, y1 + 1):
                for x in range(x0, x1 + 1):
                    qx, qy = x + 0.5, y + 0.5
                    w0 = ((p1y - p2y) * (qx - p2x) + (p2x - p1x) * (qy - p2y)) / den
                    w1 = ((p2y - p0y) * (qx - p2x) + (p0x - p2x) * (qy - p2y)) / den
                    if w0 >= 0 and w1 >= 0 and w0 + w1 <= 1:
                        px[y][x] = colour
    return png(size, size, px)


def hex_rgba(h):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255)


# ---------------------------------------------------------------- 3MF writer --------


def project_settings(printer, process, bed_w, bed_d, exclude, filaments, plates, **extra):
    """A minimal project_settings.config: identity keys, bed geometry, filaments, canaries."""
    s = {
        "from": "project",
        "name": "project_settings",
        "version": extra.pop("version", "1.10.1.50"),
        "printer_settings_id": printer,
        "printer_model": extra.pop("printer_model", printer.rsplit(" ", 2)[0]),
        "print_settings_id": process,
        "filament_settings_id": [f["preset"] for f in filaments],
        "filament_colour": [f["colour"] for f in filaments],
        "filament_type": ["PLA"] * len(filaments),
        "inherits_group": [""] * (len(filaments) + 2),
        "printable_area": [f"0x0", f"{bed_w:g}x0", f"{bed_w:g}x{bed_d:g}", f"0x{bed_d:g}"],
        "printable_height": "250",
        "bed_exclude_area": exclude,
        "nozzle_diameter": ["0.4"],
        "curr_bed_type": "Textured PEI Plate",
        "enable_prime_tower": "1" if len(filaments) > 1 else "0",
        "wipe_tower_x": ["165"] * plates,
        "wipe_tower_y": ["215"] * plates,
        # canaries our process DOES define: must come out as ours (0.2 / 3 / 15%)
        "layer_height": "0.28",
        "wall_loops": "6",
        "sparse_infill_density": "40%",
        # canaries our flattened profiles do NOT define: show what leaks from the 3MF
        "wall_generator": "classic",
        "seam_gap": "15%",
        "fuzzy_skin": "external",
        "only_one_wall_top": "1",
    }
    s.update(extra)
    return s


class Fixture:
    def __init__(self, app, bed_w, bed_d, production=False):
        self.app, self.bed_w, self.bed_d, self.production = app, bed_w, bed_d, production
        self.meshes = []  # [(mesh_id, vertices, triangles, paint)]
        self.objects = []  # dicts
        self.plates = []  # [{name, settings, objects:[obj index]}]
        self.next_id = 1

    def _id(self):
        self.next_id += 1
        return self.next_id - 1

    def add_object(self, plate, name, parts, x, y, rz=0.0, extruder=1, overrides=None, colour="#E0E0E0"):
        """parts: [(mesh, part_transform, extruder or None, paint or None)]; x,y = plate coords."""
        while len(self.plates) < plate:
            self.plates.append({"name": "", "settings": {}, "objects": []})
        comps = []
        for mesh, ptf, pext, paint in parts:
            mid = self._id()
            self.meshes.append((mid, mesh[0], mesh[1], paint))
            comps.append((mid, ptf, pext))
        oid = self._id()
        self.objects.append({"id": oid, "name": name, "comps": comps, "plate": plate, "x": x, "y": y,
                             "rz": rz, "extruder": extruder, "overrides": overrides or {},
                             "colour": colour, "identify": 100 + oid})
        self.plates[plate - 1]["objects"].append(len(self.objects) - 1)

    def plate_origin(self, plate):
        n = len(self.plates)
        cols = max(1, math.ceil(math.sqrt(n) - 1e-9))
        row, col = divmod(plate - 1, cols)
        return col * self.bed_w * 1.2, -row * self.bed_d * 1.2

    def _mesh_xml(self, mid, v, t, paint):
        out = [f'  <object id="{mid}" type="model">\n   <mesh>\n    <vertices>\n']
        out += [f'     <vertex x="{x:.6g}" y="{y:.6g}" z="{z:.6g}"/>\n' for x, y, z in v]
        out.append("    </vertices>\n    <triangles>\n")
        for i, (a, b, c) in enumerate(t):
            p = paint(i, v, (a, b, c)) if paint else None
            extra = f' paint_color="{p}"' if p else ""
            out.append(f'     <triangle v1="{a}" v2="{b}" v3="{c}"{extra}/>\n')
        out.append("    </triangles>\n   </mesh>\n  </object>\n")
        return "".join(out)

    def write(self, path, settings):
        head = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<model unit="millimeter" xml:lang="en-US" '
                'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
                'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021"'
                + (' xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" '
                   'requiredextensions="p"' if self.production else "") + ">\n"
                f' <metadata name="Application">{self.app}</metadata>\n'
                ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
                ' <metadata name="Title">HeadlessSlicer HS-02 fixture</metadata>\n'
                ' <metadata name="Thumbnail_Middle">/Metadata/plate_1.png</metadata>\n'
                ' <resources>\n')
        files = {}
        body = []
        rels = []
        for obj in self.objects:
            comp_xml = []
            for mid, ptf, _ in obj["comps"]:
                v, t, paint = next((m[1], m[2], m[3]) for m in self.meshes if m[0] == mid)
                mesh_xml = self._mesh_xml(mid, v, t, paint)
                if self.production:
                    fname = f"3D/Objects/object_{mid}.model"
                    files[fname] = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" '
                                    'xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
                                    ' <resources>\n' + mesh_xml + ' </resources>\n <build/>\n</model>\n')
                    rels.append(fname)
                    comp_xml.append(f'    <component p:path="/{fname}" objectid="{mid}" transform="{fmt(ptf)}"/>\n')
                else:
                    body.append(mesh_xml)
                    comp_xml.append(f'    <component objectid="{mid}" transform="{fmt(ptf)}"/>\n')
            body.append(f'  <object id="{obj["id"]}" type="model">\n   <components>\n' + "".join(comp_xml)
                        + "   </components>\n  </object>\n")
        build = [" </resources>\n <build>\n"]
        for obj in self.objects:
            ox, oy = self.plate_origin(obj["plate"])
            t = tf(ox + obj["x"], oy + obj["y"], 0, obj["rz"])
            build.append(f'  <item objectid="{obj["id"]}" transform="{fmt(t)}" printable="1"/>\n')
        build.append(" </build>\n</model>\n")
        files["3D/3dmodel.model"] = head + "".join(body) + "".join(build)
        if rels:
            files["3D/_rels/3dmodel.model.rels"] = (
                '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
                + "".join(f' <Relationship Target="/{r}" Id="rel-{i + 1}" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
                          for i, r in enumerate(rels)) + "</Relationships>\n")

        # model_settings.config: per-object name/extruder/overrides, parts, plates
        ms = ['<?xml version="1.0" encoding="UTF-8"?>\n<config>\n']
        for obj in self.objects:
            ms.append(f'  <object id="{obj["id"]}">\n    <metadata key="name" value="{obj["name"]}"/>\n'
                      f'    <metadata key="extruder" value="{obj["extruder"]}"/>\n')
            for k, v in obj["overrides"].items():
                ms.append(f'    <metadata key="{k}" value="{v}"/>\n')
            for i, (mid, ptf, pext) in enumerate(obj["comps"]):
                m = ptf
                matrix = f"{m[0]:g} {m[3]:g} {m[6]:g} {m[9]:g} {m[1]:g} {m[4]:g} {m[7]:g} {m[10]:g} {m[2]:g} {m[5]:g} {m[8]:g} {m[11]:g} 0 0 0 1"
                ms.append(f'    <part id="{mid}" subtype="normal_part">\n'
                          f'      <metadata key="name" value="{obj["name"]}_part{i + 1}"/>\n'
                          f'      <metadata key="matrix" value="{matrix}"/>\n')
                if pext:
                    ms.append(f'      <metadata key="extruder" value="{pext}"/>\n')
                ms.append("    </part>\n")
            ms.append("  </object>\n")
        for pi, plate in enumerate(self.plates, start=1):
            ms.append(f'  <plate>\n    <metadata key="plater_id" value="{pi}"/>\n'
                      f'    <metadata key="plater_name" value="{plate["name"]}"/>\n'
                      '    <metadata key="locked" value="false"/>\n')
            for k, v in plate["settings"].items():
                ms.append(f'    <metadata key="{k}" value="{v}"/>\n')
            ms.append(f'    <metadata key="thumbnail_file" value="Metadata/plate_{pi}.png"/>\n')
            for oi in plate["objects"]:
                obj = self.objects[oi]
                ms.append(f'    <model_instance>\n      <metadata key="object_id" value="{obj["id"]}"/>\n'
                          '      <metadata key="instance_id" value="0"/>\n'
                          f'      <metadata key="identify_id" value="{obj["identify"]}"/>\n    </model_instance>\n')
            ms.append("  </plate>\n")
        ms.append("</config>\n")
        files["Metadata/model_settings.config"] = "".join(ms)
        files["Metadata/project_settings.config"] = json.dumps(settings, indent=4) + "\n"
        files["Metadata/slice_info.config"] = (
            '<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <header>\n'
            '    <header_item key="X-BBL-Client-Type" value="slicer"/>\n'
            f'    <header_item key="X-BBL-Client-Version" value="{settings["version"]}"/>\n'
            "  </header>\n</config>\n")

        # plate thumbnails (top-down footprints in plate coordinates)
        for pi, plate in enumerate(self.plates, start=1):
            fps = []
            for oi in plate["objects"]:
                obj = self.objects[oi]
                t_obj = tf(obj["x"], obj["y"], 0, obj["rz"])
                for mid, ptf, _ in obj["comps"]:
                    v, t, _ = next((m[1], m[2], m[3]) for m in self.meshes if m[0] == mid)
                    w = [_apply(t_obj, _apply(ptf, p)) for p in v]
                    fps.append(([tuple((w[i][0], w[i][1]) for i in tri) for tri in t], hex_rgba(obj["colour"])))
            files[f"Metadata/plate_{pi}.png"] = plate_png(self.bed_w, self.bed_d, fps)

        files["[Content_Types].xml"] = (
            '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
            ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
            ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
            ' <Default Extension="png" ContentType="image/png"/>\n'
            ' <Default Extension="gcode" ContentType="text/x.gcode"/>\n</Types>\n')
        files["_rels/.rels"] = (
            '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
            ' <Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
            ' <Relationship Target="/Metadata/plate_1.png" Id="rel-2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"/>\n'
            "</Relationships>\n")

        order = ["[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"]
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for name in order + sorted(k for k in files if k not in order):
                info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                data = files[name]
                z.writestr(info, data if isinstance(data, bytes) else data.encode())


def _apply(t, p):
    x, y, z = p
    return (x * t[0] + y * t[3] + z * t[6] + t[9], x * t[1] + y * t[4] + z * t[7] + t[10],
            x * t[2] + y * t[5] + z * t[8] + t[11])


IDENT = tf()
BAMBU = dict(printer="Bambu Lab X1 Carbon 0.4 nozzle", process="0.20mm Standard @BBL X1C",
             exclude=["0x0", "18x0", "18x28", "0x28"])
PLA1 = [{"preset": "Bambu PLA Basic @BBL X1C", "colour": "#F2F2F2"}]


def bambu_multiplate(out):
    f = Fixture("BambuStudio-01.10.01.50", 256, 256, production=True)
    f.add_object(1, "cube_a_20mm_rot30", [(centred(box(20, 20, 20)), IDENT, None, None)], 70, 90, rz=30,
                 colour="#4C9BE8")
    f.add_object(1, "cube_b_15mm", [(centred(box(15, 15, 15)), IDENT, None, None)], 190, 170,
                 overrides={"wall_loops": "5"}, colour="#E8A04C")
    f.add_object(2, "cylinder_d30", [(centred(cylinder(15, 10)), IDENT, None, None)], 128, 128, colour="#6CC56C")
    f.add_object(3, "cube_c_10mm", [(centred(box(10, 10, 10)), IDENT, None, None)], 40, 40, colour="#C56CC5")
    f.plates[0].update(name="Cubes", settings={"print_sequence": "by object"})
    f.plates[1]["name"] = "Cylinder"
    f.plates[2]["name"] = "Small"
    f.write(out, project_settings(BAMBU["printer"], BAMBU["process"], 256, 256, BAMBU["exclude"], PLA1, 3))


def orca(out, bed):
    f = Fixture("OrcaSlicer-2.3.1", bed, bed)
    f.add_object(1, "cube_a_20mm", [(centred(box(20, 20, 20)), IDENT, None, None)], 60 * bed / 250, 60 * bed / 250,
                 colour="#4C9BE8")
    f.add_object(1, "cube_b_15mm", [(centred(box(15, 15, 15)), IDENT, None, None)], 180 * bed / 250,
                 150 * bed / 250, colour="#E8A04C")
    f.add_object(2, "cylinder_d30", [(centred(cylinder(15, 10)), IDENT, None, None)], bed / 2, bed / 2,
                 colour="#6CC56C")
    f.plates[0]["name"] = "Cubes"
    f.plates[1]["name"] = "Cylinder"
    f.write(out, project_settings(f"Voron {bed}mm 0.4 nozzle", "0.20mm Standard @Voron", bed, bed, ["0x0"],
                                  [{"preset": "Generic PLA @System", "colour": "#F2F2F2"}], 2,
                                  printer_model=f"Voron {bed}", version="2.3.1"))


def top_face_paint(state):
    """paint_color for triangles whose normal points up (whole-triangle paint)."""
    def paint(i, v, tri):
        a, b, c = (v[k] for k in tri)
        nz = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        return state if nz > 0 and abs(a[2] - b[2]) < 1e-9 and abs(a[2] - c[2]) < 1e-9 and a[2] > 0 else None
    return paint


def bambu_multicolour(out):
    f = Fixture("BambuStudio-01.10.01.50", 256, 256, production=True)
    base = centred(box(40, 20, 3))
    block = centred(box(10, 10, 2))
    f.add_object(1, "badge_two_parts", [(base, IDENT, 1, None), (block, tf(0, 0, 3), 2, None)], 80, 128,
                 colour="#F2F2F2")
    # "8" = whole triangle painted with filament 2 ("4" = 1, "0C" = 3), as Bambu writes it
    f.add_object(1, "cube_top_painted", [(centred(box(20, 20, 20)), IDENT, None, top_face_paint("8"))], 150, 128,
                 colour="#F2F2F2")
    f.add_object(1, "cube_filament2", [(centred(box(10, 10, 10)), IDENT, None, None)], 200, 128, extruder=2,
                 colour="#D03030")
    fil = [{"preset": "Bambu PLA Basic @BBL X1C", "colour": "#F2F2F2"},
           {"preset": "Bambu PLA Basic @BBL X1C", "colour": "#D03030"}]
    f.write(out, project_settings(BAMBU["printer"], BAMBU["process"], 256, 256, BAMBU["exclude"], fil, 1))


def bambu_wide(out):
    f = Fixture("BambuStudio-01.10.01.50", 256, 256, production=True)
    f.add_object(1, "cube_left_30mm", [(centred(box(30, 30, 10)), IDENT, None, None)], 16, 200, colour="#4C9BE8")
    f.add_object(1, "cube_right_30mm", [(centred(box(30, 30, 10)), IDENT, None, None)], 240, 60, colour="#E8A04C")
    f.plates[0]["name"] = "Wide"
    f.write(out, project_settings(BAMBU["printer"], BAMBU["process"], 256, 256, BAMBU["exclude"], PLA1, 1))


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    bambu_multiplate(os.path.join(out, "bambu_multiplate.3mf"))
    orca(os.path.join(out, "orca_multiplate.3mf"), 250)
    orca(os.path.join(out, "orca_small_bed.3mf"), 180)
    bambu_multicolour(os.path.join(out, "bambu_multicolour.3mf"))
    bambu_wide(os.path.join(out, "bambu_wide_layout.3mf"))
    for n in sorted(os.listdir(out)):
        if n.endswith(".3mf"):
            print(f"{os.path.getsize(os.path.join(out, n)):>7}  {n}")


if __name__ == "__main__":
    main()
