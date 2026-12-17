"""Read plates, objects and layout of a Bambu Studio / OrcaSlicer project 3MF.

Ported from the HS-02 spike (``spikes/orca-3mf/tools/threemf.py``) with defusedxml, member
size caps and streaming mesh parsing. Orca's plate and bed-shift rules are documented in
``spikes/orca-3mf/FINDINGS.md``.
"""

import json
import math
import re
import zipfile
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any
from xml.etree.ElementTree import Element, ParseError  # noqa: S405 - types only

import defusedxml.ElementTree as SafeET
from defusedxml import DefusedXmlException

from headlessslicer.ingest.models import IngestLimits
from headlessslicer.threemf.errors import ThreeMfError
from headlessslicer.threemf.models import (
    Bed,
    FitResult,
    PlateDetails,
    ProjectInfo,
    ProjectObject,
)
from headlessslicer.threemf.safezip import CONFIG_LIMIT, THUMBNAIL_LIMIT, open_3mf, read_member

MODEL = "3D/3dmodel.model"
MODEL_SETTINGS = "Metadata/model_settings.config"
PROJECT_SETTINGS = "Metadata/project_settings.config"
PROJECT_APPLICATIONS = ("BambuStudio-", "OrcaSlicer-")
DEFAULT_SOURCE_BED = (256.0, 256.0)
PLATE_GAP = 1.0 / 5.0
_MAX_DEPTH = 16
_PLATE_PNG = re.compile(r"^Metadata/plate_(\d+)\.png$", re.IGNORECASE)
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_IDENTITY = (1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0, 0, 0, 0)
_PLATE_ONLY_KEYS = {
    "plater_id", "plater_name", "locked", "thumbnail_file", "thumbnail_no_light_file",
    "top_file", "pick_file", "gcode_file", "pattern_bbox_file", "filament_map_mode",
    "filament_maps", "filament_volume_maps",
}  # fmt: skip
Transform = tuple[float, ...]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_transform(s: str | None) -> Transform:
    """3MF ``transform``: 12 numbers, row vectors (``m00 m01 m02 m10 ... m30 m31 m32``)."""
    if not s:
        return _IDENTITY
    try:
        v = tuple(float(x) for x in s.split())
    except ValueError as exc:
        raise ThreeMfError(f"invalid transform {s!r}") from exc
    if len(v) != 12:
        raise ThreeMfError(f"invalid transform {s!r}")
    return v


def _apply(t: Transform, x: float, y: float, z: float) -> tuple[float, float, float]:
    return (
        x * t[0] + y * t[3] + z * t[6] + t[9],
        x * t[1] + y * t[4] + z * t[7] + t[10],
        x * t[2] + y * t[5] + z * t[8] + t[11],
    )


def _compose(a: Transform, b: Transform) -> Transform:
    """Transform that applies ``a`` first, then ``b``."""
    o = _apply(b, a[9], a[10], a[11])
    z = _apply(b, 0, 0, 0)
    cols: list[float] = []
    for i in range(3):
        r = _apply(b, a[3 * i], a[3 * i + 1], a[3 * i + 2])
        cols.extend(r[k] - z[k] for k in range(3))
    return (*cols, *o)


@dataclass
class _Object:
    vertices: array = field(default_factory=lambda: array("f"))
    components: list[tuple[str, str, Transform]] = field(default_factory=list)
    painted: int = 0


@dataclass
class _Model:
    application: str | None = None
    build: list[tuple[str, Transform, bool]] = field(default_factory=list)
    objects: dict[tuple[str, str], _Object] = field(default_factory=dict)


def _parse_model_file(stream: IO[bytes], fname: str, model: _Model, *, root_file: bool) -> None:
    cur: _Object | None = None
    cur_id = ""
    for event, el in SafeET.iterparse(stream, events=("start", "end")):
        tag = _local(el.tag)
        if event == "start":
            if tag == "object":
                cur, cur_id = _Object(), el.get("id", "")
            continue
        if tag == "vertex" and cur is not None:
            try:
                cur.vertices.extend((float(el.get("x")), float(el.get("y")), float(el.get("z"))))  # type: ignore[arg-type]
            except (TypeError, ValueError) as exc:
                raise ThreeMfError(f"{fname}: invalid vertex") from exc
            el.clear()
        elif tag == "triangle" and cur is not None:
            if el.get("paint_color"):
                cur.painted += 1
            el.clear()
        elif tag == "component" and cur is not None:
            path = next((v for k, v in el.attrib.items() if _local(k) == "path"), None)
            cur.components.append(
                (
                    path.lstrip("/") if path else fname,
                    el.get("objectid", ""),
                    parse_transform(el.get("transform")),
                )
            )
        elif tag == "object" and cur is not None:
            model.objects[(fname, cur_id)] = cur
            cur = None
        elif tag == "item" and root_file:
            model.build.append(
                (el.get("objectid", ""), parse_transform(el.get("transform")),
                 el.get("printable", "1") != "0")
            )  # fmt: skip
        elif tag == "metadata" and root_file and el.get("name") == "Application":
            model.application = (el.text or "").strip() or None


def _xml_root(data: bytes, name: str) -> Element:
    try:
        return SafeET.fromstring(data)
    except (ParseError, DefusedXmlException, ValueError) as exc:
        raise ThreeMfError(f"{name} is not valid XML: {exc}") from exc


def plate_origin(index0: int, count: int, width: float, depth: float) -> tuple[float, float]:
    """Plates sit in one world coordinate system (PartPlate.cpp): a grid with 20% gaps."""
    cols = max(1, math.ceil(math.sqrt(count) - 1e-9))
    row, col = divmod(index0, cols)
    return col * width * (1 + PLATE_GAP), -row * depth * (1 + PLATE_GAP)


class Project:
    """A parsed 3MF. Use :func:`read_project`; ``close()`` or the context manager when done."""

    def __init__(self, path: Path, limits: IngestLimits | None = None) -> None:
        self.path = path
        self.limits = limits or IngestLimits()
        self.zip = open_3mf(path, self.limits)
        try:
            self._load()
        except BaseException:
            self.zip.close()
            raise

    def __enter__(self) -> "Project":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.zip.close()

    # ---- loading ------------------------------------------------------------------
    def _load(self) -> None:
        names = set(self.zip.namelist())
        self.names = names
        self.model = _Model()
        if MODEL not in names:
            raise ThreeMfError("the 3MF has no 3D/3dmodel.model", filename=self.path.name)
        self._parse_model(MODEL, root_file=True)
        self.application = self.model.application
        self.is_project = bool(
            self.application and self.application.startswith(PROJECT_APPLICATIONS)
        )
        self.settings: dict[str, Any] = {}
        if PROJECT_SETTINGS in names:
            raw = read_member(self.zip, PROJECT_SETTINGS, CONFIG_LIMIT)
            try:
                loaded = json.loads(raw)
            except ValueError as exc:
                raise ThreeMfError(f"{PROJECT_SETTINGS} is not valid JSON") from exc
            self.settings = loaded if isinstance(loaded, dict) else {}
        self.object_meta: dict[str, dict[str, Any]] = {}
        self.plates: list[dict[str, Any]] = []
        if MODEL_SETTINGS in names:
            self._read_model_settings(
                _xml_root(read_member(self.zip, MODEL_SETTINGS, CONFIG_LIMIT), MODEL_SETTINGS)
            )

    def _parse_model(self, fname: str, *, root_file: bool = False) -> None:
        if fname not in self.names:
            raise ThreeMfError(f"component file {fname!r} is missing")
        try:
            with self.zip.open(fname) as f:
                # Cap the stream too: the declared size was checked, but be defensive.
                _parse_model_file(_Capped(f, self.limits.max_extract_bytes), fname, self.model,
                                  root_file=root_file)  # fmt: skip
        except (ParseError, DefusedXmlException) as exc:
            raise ThreeMfError(f"{fname} is not valid XML: {exc}") from exc
        except (zipfile.BadZipFile, EOFError, OSError) as exc:
            raise ThreeMfError(f"cannot read {fname}: {exc}") from exc

    def _read_model_settings(self, root: Element) -> None:
        def meta(el: Element) -> dict[str, str]:
            return {m.get("key", ""): m.get("value", "") for m in el.findall("metadata")}

        for obj in root.findall("object"):
            md = meta(obj)
            parts = []
            for part in obj.findall("part"):
                pm = meta(part)
                ex = pm.get("extruder", "")
                parts.append({"extruder": int(ex) if ex.isdigit() else None})
            self.object_meta[obj.get("id", "")] = {
                "name": md.get("name"),
                "extruder": int(md["extruder"]) if md.get("extruder", "").isdigit() else 1,
                "parts": parts,
                "overrides": {k: v for k, v in md.items() if k not in ("name", "extruder")},
            }
        for plate in root.findall("plate"):
            md = meta(plate)
            insts = [
                (im.get("object_id", ""), im.get("instance_id", "0"))
                for im in (meta(mi) for mi in plate.findall("model_instance"))
            ]
            pid = md.get("plater_id", "")
            self.plates.append(
                {
                    "id": int(pid) if pid.isdigit() else len(self.plates) + 1,
                    "name": md.get("plater_name") or None,
                    "thumbnail": md.get("thumbnail_file"),
                    "instances": insts,
                    "settings": {k: v for k, v in md.items() if k not in _PLATE_ONLY_KEYS},
                }
            )
        self.plates.sort(key=lambda p: p["id"])

    # ---- geometry -------------------------------------------------------------------
    def _bbox(
        self, fname: str, oid: str, t: Transform, depth: int = 0
    ) -> tuple[float, float, float, float, float, float] | None:
        if depth > _MAX_DEPTH:
            raise ThreeMfError("components are nested too deeply")
        if (fname, oid) not in self.model.objects and fname != MODEL:
            self._parse_model(fname)
        obj = self.model.objects.get((fname, oid))
        if obj is None:
            return None
        lo = [math.inf] * 3
        hi = [-math.inf] * 3
        v = obj.vertices
        for i in range(0, len(v), 3):
            p = _apply(t, v[i], v[i + 1], v[i + 2])
            for k in range(3):
                if p[k] < lo[k]:
                    lo[k] = p[k]
                if p[k] > hi[k]:
                    hi[k] = p[k]
        for cfile, cid, ct in obj.components:
            sub = self._bbox(cfile, cid, _compose(ct, t), depth + 1)
            if sub:
                lo = [min(lo[k], sub[k]) for k in range(3)]
                hi = [max(hi[k], sub[k + 3]) for k in range(3)]
        return None if lo[0] == math.inf else (*lo, *hi)  # type: ignore[return-value]

    def _painted(self, fname: str, oid: str, depth: int = 0) -> int:
        obj = self.model.objects.get((fname, oid))
        if obj is None or depth > _MAX_DEPTH:
            return 0
        n = obj.painted
        for cfile, cid, _ in obj.components:
            if (cfile, cid) not in self.model.objects and cfile in self.names:
                self._parse_model(cfile)
            n += self._painted(cfile, cid, depth + 1)
        return n

    def _instance(self, oid: str, instance_id: str) -> tuple[Transform, bool] | None:
        items = [(t, p) for o, t, p in self.model.build if o == oid]
        try:
            return items[int(instance_id)]
        except (IndexError, ValueError):
            return None

    # ---- bed / summary --------------------------------------------------------------
    def source_bed(self) -> Bed | None:
        area = self.settings.get("printable_area")
        if not isinstance(area, list):
            return None
        try:
            excl = self.settings.get("bed_exclude_area")
            return Bed.from_printable_area(
                [str(a) for a in area], [str(e) for e in excl] if isinstance(excl, list) else None
            )
        except ValueError:
            return None

    def thumbnails(self) -> dict[int, str]:
        return {
            int(m.group(1)): n for n in sorted(self.names) if (m := _PLATE_PNG.match(n)) is not None
        }

    def info(self, bed: Bed | None = None, *, geometry: bool = True) -> ProjectInfo:
        """Plates for a picker. Geometry (object boxes, fit) needs a pass over the meshes;
        pass ``geometry=False`` to skip it."""
        src = self.source_bed()
        sw, sd = (src.width, src.depth) if src else DEFAULT_SOURCE_BED
        thumbs = self.thumbnails()
        raw = self.plates
        if not raw:
            ids = sorted(thumbs) or [1]
            raw = [{"id": i, "name": None, "thumbnail": None, "settings": {},
                    "instances": [(o, str(n)) for n, (o, _, _) in enumerate(self.model.build)]
                    if i == ids[0] else []} for i in ids]  # fmt: skip
        plates = []
        for idx, plate in enumerate(raw):
            ox, oy = plate_origin(idx, len(raw), sw, sd)
            thumb = plate["thumbnail"] if plate["thumbnail"] in self.names else None
            objects = [
                self._object(oid, inst, ox, oy, geometry) for oid, inst in plate["instances"]
            ]
            used = sorted({e for o in objects for e in o.extruders})
            details = PlateDetails(
                index=plate["id"],
                name=plate["name"],
                thumbnail=thumb or thumbs.get(plate["id"]),
                object_count=len(objects),
                objects=objects,
                filaments=used,
                multi_filament=len(used) > 1 or any(o.painted for o in objects),
                settings=plate["settings"],
            )
            if bed is not None and geometry:
                details.fit = check_fit(objects, src, bed)
            plates.append(details)
        return ProjectInfo(
            is_project=self.is_project,
            application=self.application,
            printer=str(self.settings["printer_settings_id"])
            if "printer_settings_id" in self.settings
            else None,
            source_bed=(sw, sd) if src else None,
            plates=plates,
        )

    def _object(self, oid: str, inst: str, ox: float, oy: float, geometry: bool) -> ProjectObject:
        om = self.object_meta.get(oid, {})
        parts = om.get("parts", [])
        extruders = {om.get("extruder", 1)} | {p["extruder"] for p in parts if p["extruder"]}
        found = self._instance(oid, inst)
        painted = bool(geometry and self._painted(MODEL, oid))
        obj = ProjectObject(
            object_id=oid,
            instance_id=inst,
            name=om.get("name"),
            printable=found[1] if found else True,
            extruders=sorted(extruders),
            painted=painted,
            parts=len(parts),
            overrides=om.get("overrides", {}),
        )
        if geometry and found:
            b = self._bbox(MODEL, oid, found[0])
            if b:
                obj.bbox = (round(b[0] - ox, 3), round(b[1] - oy, 3),
                            round(b[3] - ox, 3), round(b[4] - oy, 3))  # fmt: skip
                obj.height = round(b[5] - b[2], 3)
        return obj


class _Capped:
    """File wrapper that fails once more than ``limit`` bytes were read."""

    def __init__(self, f: IO[bytes], limit: int) -> None:
        self._f, self._left = f, limit

    def read(self, n: int = -1) -> bytes:
        data = self._f.read(n)
        self._left -= len(data)
        if self._left < 0:
            from headlessslicer.ingest.errors import ExtractTooLargeError

            raise ExtractTooLargeError("3MF member exceeds the size limit")
        return data


# ---- fit check ----------------------------------------------------------------------


def _bbox_of(objects: list[ProjectObject]) -> tuple[float, float, float, float] | None:
    boxes = [o.bbox for o in objects if o.bbox]
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))  # fmt: skip


def check_fit(objects: list[ProjectObject], source: Bed | None, bed: Bed) -> FitResult:
    """Will this plate slice on ``bed`` with its layout, or does Orca fail with -50?

    Mirrors Orca's re-positioning (``shrink_to_new_bed``): same bed -> no shift; smaller source
    bed -> offsets from the bed centre are kept; otherwise the bounding box of the plate's
    objects is centred. ``objects`` have boxes relative to the plate origin (see ``Project.info``).
    Exclude areas are not modelled; Orca's own check stays authoritative (-50).
    """
    big = [
        o.name or o.object_id
        for o in objects
        if o.bbox and o.printable
        and (o.bbox[2] - o.bbox[0] > bed.width + 1e-6 or o.bbox[3] - o.bbox[1] > bed.depth + 1e-6)
    ]  # fmt: skip
    if big:
        return FitResult(
            status="object_too_large",
            too_large=big,
            message=f"{', '.join(big)} is larger than the {bed.width:g} x {bed.depth:g} mm bed.",
        )
    box = _bbox_of(objects)
    if box is None:
        return FitResult(status="fits")
    w, d = box[2] - box[0], box[3] - box[1]
    if source is None or (
        source.width == bed.width
        and source.depth == bed.depth
        and source.exclude_area == bed.exclude_area
    ):
        dx = dy = 0.0
        if source is not None:
            dx, dy = bed.x0 - source.x0, bed.y0 - source.y0
    elif source.width <= bed.width and source.depth <= bed.depth:
        dx = (bed.x0 + bed.width / 2) - (source.x0 + source.width / 2)
        dy = (bed.y0 + bed.depth / 2) - (source.y0 + source.depth / 2)
    else:
        dx = (bed.x0 + bed.width / 2) - (box[0] + box[2]) / 2
        dy = (bed.y0 + bed.depth / 2) - (box[1] + box[3]) / 2
    eps = 1e-3
    inside = (
        box[0] + dx >= bed.x0 - eps and box[2] + dx <= bed.x0 + bed.width + eps
        and box[1] + dy >= bed.y0 - eps and box[3] + dy <= bed.y0 + bed.depth + eps
    )  # fmt: skip
    if inside:
        return FitResult(status="fits", layout_size=(round(w, 3), round(d, 3)))
    return FitResult(
        status="does_not_fit",
        recommendation="arrange",
        layout_size=(round(w, 3), round(d, 3)),
        message=(
            f"The plate layout ({w:g} x {d:g} mm) does not fit the {bed.width:g} x "
            f"{bed.depth:g} mm bed. Re-arrange the objects to slice it; the layout is lost."
        ),
    )


def read_project(path: Path, limits: IngestLimits | None = None) -> Project:
    return Project(path, limits)


def inspect_3mf(
    path: Path, bed: Bed | None = None, limits: IngestLimits | None = None, *, geometry: bool = True
) -> ProjectInfo:
    """Plate list (index, name, object count, thumbnail, filaments, fit) of a 3MF."""
    with read_project(path, limits) as project:
        return project.info(bed, geometry=geometry)


def extract_thumbnails(
    path: Path, dest: Path, limits: IngestLimits | None = None
) -> dict[int, Path]:
    """Write each ``Metadata/plate_N.png`` to ``dest/plate_N.png``. Returns ``{N: file}``.

    Members that aren't PNGs or are over 16 MB are skipped.
    """
    out: dict[int, Path] = {}
    with read_project(path, limits) as project:
        for n, member in project.thumbnails().items():
            info = project.zip.getinfo(member)
            if info.file_size > THUMBNAIL_LIMIT:
                continue
            data = read_member(project.zip, member, THUMBNAIL_LIMIT)
            if not data.startswith(_PNG_MAGIC):
                continue
            dest.mkdir(parents=True, exist_ok=True)
            target = dest / f"plate_{n}.png"
            target.write_bytes(data)
            out[n] = target
    return out
