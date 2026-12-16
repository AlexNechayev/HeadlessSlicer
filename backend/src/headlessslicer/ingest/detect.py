"""Detect a file's type from its content and read cheap metadata (pure Python).

``inspect_file`` returns a partially filled :class:`ModelFile` (no id/name/path) or, for a
plain ZIP archive, ``type="zip"`` with ``supported=True`` so the caller can extract it.
"""

import re
import struct
import zipfile
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

import defusedxml.ElementTree as SafeET
from defusedxml import DefusedXmlException

from headlessslicer.ingest.archive import check_archive_limits
from headlessslicer.ingest.models import (
    FileType,
    IngestLimits,
    ObjInfo,
    Plate,
    ReasonCode,
    StlInfo,
    ThreeMfInfo,
)

_CHUNK = 1024 * 1024
_MAX_LINE = 64 * 1024

UNSUPPORTED_EXTENSIONS: dict[str, tuple[FileType, str]] = {
    ".step": ("step", "STEP"),
    ".stp": ("step", "STEP"),
    ".iges": ("iges", "IGES"),
    ".igs": ("iges", "IGES"),
    ".f3d": ("f3d", "Fusion 360"),
    ".f3z": ("f3d", "Fusion 360"),
    ".scad": ("scad", "OpenSCAD"),
}
NON_MODEL_EXTENSIONS: dict[str, FileType] = {
    ".pdf": "pdf",
    **{ext: "image" for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".bmp", ".svg")},
}
SUPPORTED_EXTENSIONS = (".stl", ".obj", ".3mf", ".zip")

_PLATE_PNG = re.compile(r"^Metadata/plate_(\d+)\.png$")


class Inspection:
    """What we learned about one file."""

    def __init__(
        self,
        type: FileType,
        *,
        reason_code: ReasonCode | None = None,
        reason: str | None = None,
        stl: StlInfo | None = None,
        obj: ObjInfo | None = None,
        three_mf: ThreeMfInfo | None = None,
    ) -> None:
        self.type = type
        self.reason_code = reason_code
        self.reason = reason
        self.stl = stl
        self.obj = obj
        self.three_mf = three_mf

    @property
    def supported(self) -> bool:
        return self.reason_code is None


def _bad(type: FileType, code: ReasonCode, reason: str) -> Inspection:
    return Inspection(type, reason_code=code, reason=reason)


def inspect_file(path: Path, limits: IngestLimits) -> Inspection:
    """Classify ``path``. Raises only for limit violations inside a 3MF."""
    ext = path.suffix.lower()
    size = path.stat().st_size
    with path.open("rb") as f:
        head = f.read(512)
    if size == 0:
        return _bad(_type_for_ext(ext), "corrupt", "The file is empty.")

    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return _inspect_zip(path, ext, limits)

    if ext in UNSUPPORTED_EXTENSIONS:
        type_, label = UNSUPPORTED_EXTENSIONS[ext]
        return _bad(type_, "unsupported_type", f"{label} files are not supported yet.")
    if ext in NON_MODEL_EXTENSIONS or head.startswith(
        (b"%PDF", b"\x89PNG", b"\xff\xd8\xff", b"GIF8")
    ):
        type_ = NON_MODEL_EXTENSIONS.get(ext, "pdf" if head.startswith(b"%PDF") else "image")
        return _bad(type_, "not_a_model", "Not a 3D model file.")

    if ext in (".stl", ""):
        stl = _inspect_stl(path, size, head)
        if stl is not None:
            return stl
    if ext == ".obj":
        return _inspect_obj(path)
    if ext == ".stl":
        return _bad("stl", "corrupt", "Not a valid STL file.")
    if ext in (".3mf", ".zip"):
        return _bad(_type_for_ext(ext), "corrupt", f"Not a valid {ext[1:].upper()} file.")
    return _bad("other", "not_a_model", "Not a 3D model file.")


def _type_for_ext(ext: str) -> FileType:
    if ext in (".stl", ".obj", ".3mf", ".zip"):
        return ext[1:]  # type: ignore[return-value]
    if ext in UNSUPPORTED_EXTENSIONS:
        return UNSUPPORTED_EXTENSIONS[ext][0]
    return NON_MODEL_EXTENSIONS.get(ext, "other")


# --- STL -------------------------------------------------------------------------------


def _inspect_stl(path: Path, size: int, head: bytes) -> Inspection | None:
    """Binary by the size formula (even when the header starts with "solid"), else ASCII."""
    if size >= 84:
        (count,) = struct.unpack_from("<I", head, 80)
        if size == 84 + 50 * count:
            if count == 0:
                return _bad("stl", "empty_model", "The STL has no triangles.")
            return Inspection("stl", stl=StlInfo(format="binary", triangles=count))
    if not head.lstrip().lower().startswith(b"solid") or b"\0" in head:
        return None
    triangles = 0
    saw_end = False
    try:
        with path.open("rb") as f:
            for line in _lines(f):
                token = line.strip().lower()
                if token.startswith(b"endfacet"):
                    triangles += 1
                elif token.startswith(b"endsolid"):
                    saw_end = True
    except ValueError:
        return None
    if not saw_end:
        return _bad("stl", "corrupt", "The ASCII STL is truncated (no endsolid).")
    if triangles == 0:
        return _bad("stl", "empty_model", "The STL has no triangles.")
    return Inspection("stl", stl=StlInfo(format="ascii", triangles=triangles))


# --- OBJ -------------------------------------------------------------------------------


def _inspect_obj(path: Path) -> Inspection:
    vertices = faces = 0
    try:
        with path.open("rb") as f:
            for line in _lines(f):
                parts = line.split(None, 1)
                if not parts:
                    continue
                if parts[0] == b"v":
                    vertices += 1
                elif parts[0] == b"f":
                    faces += 1
    except ValueError:
        return _bad("obj", "corrupt", "Not a valid OBJ file.")
    if vertices < 3:
        return _bad("obj", "corrupt", "Not a valid OBJ file (no vertices).")
    if faces == 0:
        return _bad("obj", "empty_model", "The OBJ has no faces.")
    return Inspection("obj", obj=ObjInfo(vertices=vertices, faces=faces))


def _lines(f: BinaryIO) -> Iterator[bytes]:
    """Yield lines with bounded memory. Raises ValueError for binary data / huge lines."""
    rest = b""
    while chunk := f.read(_CHUNK):
        if b"\0" in chunk:
            raise ValueError("binary data")
        rest += chunk
        *lines, rest = rest.split(b"\n")
        yield from lines
        if len(rest) > _MAX_LINE:
            raise ValueError("line too long")
    if rest:
        yield rest


# --- ZIP / 3MF -------------------------------------------------------------------------


def _inspect_zip(path: Path, ext: str, limits: IngestLimits) -> Inspection:
    try:
        with zipfile.ZipFile(path) as zf:
            names = {n.lower(): n for n in zf.namelist()}
            model = _find_root_model(zf, names)
            if model is None:
                if ext == ".3mf":
                    return _bad("3mf", "empty_model", "The 3MF contains no 3D model.")
                if any(i.flag_bits & 0x1 for i in zf.infolist()):
                    return _bad(
                        "zip", "encrypted", "Password-protected archives are not supported."
                    )
                return Inspection("zip")
            check_archive_limits(zf, path.name, limits)
            return _inspect_3mf(zf, model, names)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, KeyError):
        type_: FileType = "3mf" if ext == ".3mf" else "zip"
        return _bad(type_, "corrupt", f"The {type_.upper()} file is damaged.")
    except (SafeET.ParseError, DefusedXmlException):
        return _bad("3mf", "corrupt", "The 3MF model data is damaged.")


def _find_root_model(zf: zipfile.ZipFile, names: dict[str, str]) -> str | None:
    rels = names.get("_rels/.rels")
    if rels is not None:
        try:
            root = SafeET.fromstring(zf.read(rels))
        except (SafeET.ParseError, DefusedXmlException):
            root = None
        for rel in root.iter() if root is not None else ():
            if rel.get("Type", "").endswith("/3dmodel"):
                target = rel.get("Target", "").lstrip("/").lower()
                if target in names:
                    return names[target]
    return names.get("3d/3dmodel.model")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _inspect_3mf(zf: zipfile.ZipFile, model: str, names: dict[str, str]) -> Inspection:
    object_ids: set[str] = set()
    instances = 0
    application = None
    with zf.open(model) as f:
        for _, elem in SafeET.iterparse(f, events=("end",)):
            tag = _local(elem.tag)
            if tag == "item":
                instances += 1
                object_ids.add(elem.get("objectid", ""))
            elif tag == "metadata" and elem.get("name") == "Application":
                application = (elem.text or "").strip() or None
            if tag in ("vertex", "triangle", "item", "object", "metadata"):
                elem.clear()
    if instances == 0:
        return _bad("3mf", "empty_model", "The 3MF contains no model on the build plate.")

    thumbnails = {
        int(m.group(1)): n for n in zf.namelist() if (m := _PLATE_PNG.match(n)) is not None
    }
    plates = _read_plates(zf, names, thumbnails)
    if not plates:
        indices = sorted(thumbnails) or [1]
        plates = [Plate(index=i, thumbnail=thumbnails.get(i)) for i in indices]
    info = ThreeMfInfo(
        objects=len(object_ids),
        instances=instances,
        plates=plates,
        is_project="metadata/project_settings.config" in names,
        application=application,
    )
    return Inspection("3mf", three_mf=info)


def _read_plates(
    zf: zipfile.ZipFile, names: dict[str, str], thumbnails: dict[int, str]
) -> list[Plate]:
    """Plates from Bambu/Orca ``Metadata/model_settings.config``, if present."""
    member = names.get("metadata/model_settings.config")
    if member is None:
        return []
    root = SafeET.fromstring(zf.read(member))
    plates = []
    for plate in root.iter("plate"):
        meta = {m.get("key"): m.get("value") for m in plate.findall("metadata")}
        try:
            index = int(meta.get("plater_id") or len(plates) + 1)
        except ValueError:
            index = len(plates) + 1
        thumb = meta.get("thumbnail_file")
        if thumb not in zf.NameToInfo:
            thumb = thumbnails.get(index)
        plates.append(
            Plate(
                index=index,
                name=meta.get("plater_name") or None,
                thumbnail=thumb,
                objects=len(plate.findall("model_instance")),
            )
        )
    return sorted(plates, key=lambda p: p.index)
