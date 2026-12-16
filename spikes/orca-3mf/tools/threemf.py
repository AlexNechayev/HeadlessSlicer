"""Minimal reader for Bambu Studio / OrcaSlicer project 3MFs (HS-02 spike).

Standard library only. Reads what the slicer worker needs to know about a project
*before* slicing it: plates, the objects on each plate and where they sit, the
extruders/filaments they use, embedded thumbnails and the embedded settings.

Files from the internet are untrusted. This uses xml.etree, which does not resolve
external entities; production code (HS-22) should use defusedxml and cap the
uncompressed size of each entry before reading it.
"""

from __future__ import annotations

import json
import math
import re
import zipfile
import xml.etree.ElementTree as ET

CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
PROD = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
NS = {"m": CORE, "p": PROD}

MODEL = "3D/3dmodel.model"
MODEL_SETTINGS = "Metadata/model_settings.config"
PROJECT_SETTINGS = "Metadata/project_settings.config"

# Orca/Bambu lay plates out in a grid in one world coordinate system:
# plate i (0-based) has origin (col * 1.2 * W, -row * 1.2 * D), cols = ceil(sqrt(n)).
# (PartPlate.cpp: LOGICAL_PART_PLATE_GAP = 1/5, compute_colum_count.)
PLATE_GAP = 1.0 / 5.0

IDENTITY = (1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)


def parse_transform(s: str | None):
    """3MF transform "m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32" (row vectors)."""
    if not s:
        return IDENTITY
    v = tuple(float(x) for x in s.split())
    if len(v) == 16:  # model_settings "matrix" is a 4x4 column-major-ish row list
        # "1 0 0 tx 0 1 0 ty 0 0 1 tz 0 0 0 1" -> rows of a 4x4 acting on column vectors
        return (v[0], v[4], v[8], v[1], v[5], v[9], v[2], v[6], v[10], v[3], v[7], v[11])
    return v


def apply(t, p):
    x, y, z = p
    return (
        x * t[0] + y * t[3] + z * t[6] + t[9],
        x * t[1] + y * t[4] + z * t[7] + t[10],
        x * t[2] + y * t[5] + z * t[8] + t[11],
    )


def compose(a, b):
    """Transform that applies a, then b."""
    o = apply(b, (a[9], a[10], a[11]))
    cols = []
    for i in range(3):
        r = apply(b, (a[3 * i], a[3 * i + 1], a[3 * i + 2]))
        cols.extend(r[k] - apply(b, (0, 0, 0))[k] for k in range(3))
    return tuple(cols) + o


def plate_cols(count: int) -> int:
    return max(1, math.ceil(math.sqrt(count) - 1e-9))


def plate_origin(index0: int, count: int, width: float, depth: float):
    cols = plate_cols(count)
    row, col = divmod(index0, cols)
    return (col * width * (1 + PLATE_GAP), -row * depth * (1 + PLATE_GAP))


def bed_size(printable_area):
    """printable_area like ["0x0","256x0","256x256","0x256"] -> (x0, y0, w, d)."""
    pts = [tuple(float(c) for c in p.split("x")) for p in printable_area]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


class Project:
    """A parsed project 3MF. Meshes are loaded lazily (they can be large)."""

    def __init__(self, path: str):
        self.path = path
        self.zip = zipfile.ZipFile(path)
        self.names = set(self.zip.namelist())
        root = ET.fromstring(self.zip.read(MODEL))
        self.metadata = {
            m.get("name"): (m.text or "") for m in root.findall("m:metadata", NS)
        }
        self.application = self.metadata.get("Application", "")
        # Orca's CLI treats a 3MF as a "BBL 3MF" (keeps layout, reads plates and
        # settings) only when Application starts with BambuStudio- or OrcaSlicer-.
        self.is_project = self.application.startswith(("BambuStudio-", "OrcaSlicer-"))
        self._objects = {}  # (file, id) -> Element
        self._index_objects(MODEL, root)
        self.build = []  # [(objectid, transform)] in file order
        self.printable = []  # build item printable flag (Orca skips printable="0")
        for item in root.findall("m:build/m:item", NS):
            self.build.append(
                (item.get("objectid"), parse_transform(item.get("transform")))
            )
            self.printable.append(item.get("printable", "1") != "0")
        self.settings = {}
        if PROJECT_SETTINGS in self.names:
            self.settings = json.loads(self.zip.read(PROJECT_SETTINGS))
        self.object_meta = {}
        self.plates = []
        if MODEL_SETTINGS in self.names:
            self._read_model_settings(ET.fromstring(self.zip.read(MODEL_SETTINGS)))

    # ---- model ------------------------------------------------------------------
    def _index_objects(self, fname, root):
        for obj in root.findall("m:resources/m:object", NS):
            self._objects[(fname, obj.get("id"))] = obj

    def _object(self, fname, oid):
        key = (fname, oid)
        if key not in self._objects:
            self._index_objects(fname, ET.fromstring(self.zip.read(fname)))
        return self._objects[key]

    def _vertices(self, fname, oid, t):
        """World-space vertices of object oid (recursing into components)."""
        obj = self._object(fname, oid)
        mesh = obj.find("m:mesh", NS)
        if mesh is not None:
            for v in mesh.iterfind("m:vertices/m:vertex", NS):
                yield apply(t, (float(v.get("x")), float(v.get("y")), float(v.get("z"))))
            return
        for c in obj.findall("m:components/m:component", NS):
            path = c.get(f"{{{PROD}}}path")
            cfile = path.lstrip("/") if path else fname
            ct = compose(parse_transform(c.get("transform")), t)
            yield from self._vertices(cfile, c.get("objectid"), ct)

    def triangles_with_paint(self, oid):
        """Count triangles carrying paint_color (multi-material painting) in an object."""
        n = 0
        stack = [(MODEL, oid)]
        while stack:
            fname, cur = stack.pop()
            obj = self._object(fname, cur)
            mesh = obj.find("m:mesh", NS)
            if mesh is not None:
                n += sum(
                    1 for tri in mesh.iterfind("m:triangles/m:triangle", NS)
                    if tri.get("paint_color")
                )
            for c in obj.findall("m:components/m:component", NS):
                path = c.get(f"{{{PROD}}}path")
                stack.append((path.lstrip("/") if path else fname, c.get("objectid")))
        return n

    def instance_printable(self, oid, instance_id=0):
        flags = [f for (o, _), f in zip(self.build, self.printable) if o == oid]
        return flags[int(instance_id)] if int(instance_id) < len(flags) else True

    def instance_bbox(self, oid, instance_id=0):
        """World XY(Z) bounding box of one build instance of object oid."""
        items = [t for o, t in self.build if o == oid]
        t = items[int(instance_id)]
        pts = list(self._vertices(MODEL, oid, t))
        xs, ys, zs = zip(*pts)
        return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))

    # ---- model_settings.config --------------------------------------------------
    def _read_model_settings(self, root):
        def meta(el):
            return {m.get("key"): m.get("value") for m in el.findall("metadata") if m.get("key")}

        for obj in root.findall("object"):
            md = meta(obj)
            parts = []
            for part in obj.findall("part"):
                pm = meta(part)
                parts.append({
                    "id": part.get("id"),
                    "subtype": part.get("subtype"),
                    "name": pm.get("name"),
                    "extruder": int(pm["extruder"]) if "extruder" in pm else None,
                })
            overrides = {k: v for k, v in md.items() if k not in ("name", "extruder")}
            self.object_meta[obj.get("id")] = {
                "name": md.get("name"),
                "extruder": int(md.get("extruder", 1)),
                "parts": parts,
                "overrides": overrides,
            }
        for plate in root.findall("plate"):
            md = meta(plate)
            insts = []
            for mi in plate.findall("model_instance"):
                im = meta(mi)
                insts.append((im.get("object_id"), im.get("instance_id", "0")))
            self.plates.append({
                "id": int(md.get("plater_id", len(self.plates) + 1)),
                "name": md.get("plater_name") or "",
                "thumbnail": md.get("thumbnail_file"),
                "instances": insts,
                "settings": {
                    k: v for k, v in md.items()
                    if k not in ("plater_id", "plater_name", "locked", "thumbnail_file",
                                 "thumbnail_no_light_file", "top_file", "pick_file",
                                 "gcode_file", "pattern_bbox_file", "filament_map_mode",
                                 "filament_maps", "filament_volume_maps")
                },
            })
        self.plates.sort(key=lambda p: p["id"])

    # ---- summary ----------------------------------------------------------------
    def bed(self):
        area = self.settings.get("printable_area") or ["0x0", "256x0", "256x256", "0x256"]
        return bed_size(area)

    def summary(self, with_geometry=True):
        """What a plate picker needs: plates, objects, positions, extruders, thumbnails."""
        x0, y0, w, d = self.bed()
        n = len(self.plates)
        out = {
            "file": self.path.rsplit("/", 1)[-1],
            "application": self.application,
            "is_project_3mf": self.is_project,
            "printer": self.settings.get("printer_settings_id"),
            "source_bed": {"origin": [x0, y0], "size": [w, d],
                           "exclude_area": self.settings.get("bed_exclude_area")},
            "filaments": [
                {"slot": i + 1, "colour": c,
                 "type": (self.settings.get("filament_type") or [None] * 99)[i],
                 "preset": (self.settings.get("filament_settings_id") or [None] * 99)[i]}
                for i, c in enumerate(self.settings.get("filament_colour") or [])
            ],
            "plates": [],
        }
        for idx, plate in enumerate(self.plates):
            ox, oy = plate_origin(idx, n, w, d)
            objs = []
            extruders = set()
            for oid, inst in plate["instances"]:
                om = self.object_meta.get(oid, {})
                ex = {om.get("extruder", 1)} | {
                    p["extruder"] for p in om.get("parts", []) if p["extruder"]
                }
                painted = self.triangles_with_paint(oid) if with_geometry else None
                if painted:
                    ex.add("painted")
                extruders |= ex
                entry = {
                    "object_id": oid, "instance_id": inst, "name": om.get("name"),
                    "printable": self.instance_printable(oid, inst),
                    "extruders": sorted(e for e in ex if e != "painted"),
                    "painted_triangles": painted,
                    "parts": len(om.get("parts", [])),
                    "overrides": om.get("overrides", {}),
                }
                if with_geometry:
                    b = self.instance_bbox(oid, inst)
                    entry["bbox_on_plate"] = [round(b[0] - ox, 3), round(b[1] - oy, 3),
                                              round(b[3] - ox, 3), round(b[4] - oy, 3)]
                    entry["center_on_plate"] = [round((b[0] + b[3]) / 2 - ox, 3),
                                                round((b[1] + b[4]) / 2 - oy, 3)]
                    entry["height"] = round(b[5] - b[2], 3)
                objs.append(entry)
            thumb = plate["thumbnail"]
            out["plates"].append({
                "id": plate["id"],
                "name": plate["name"],
                "origin_in_world": [round(ox, 3), round(oy, 3)],
                "thumbnail": thumb if thumb and thumb in self.names else None,
                "plate_settings": plate["settings"],
                "multi_filament": len([e for e in extruders if e != "painted"]) > 1
                or "painted" in extruders,
                "objects": objs,
            })
        return out


def slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s)
