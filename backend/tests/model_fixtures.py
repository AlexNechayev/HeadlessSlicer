"""Builders for tiny model files used by the ingest tests (no third-party files)."""

import io
import struct
import zipfile

TRIANGLE = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))


def binary_stl(triangles: int = 2, header: bytes = b"binary stl") -> bytes:
    body = b"".join(
        struct.pack("<12fH", 0, 0, 1, *(c for v in TRIANGLE for c in v), 0)
        for _ in range(triangles)
    )
    return header.ljust(80, b"\0") + struct.pack("<I", triangles) + body


def ascii_stl(triangles: int = 3) -> bytes:
    facet = (
        "  facet normal 0 0 1\n    outer loop\n"
        + "".join(f"      vertex {x} {y} {z}\n" for x, y, z in TRIANGLE)
        + "    endloop\n  endfacet\n"
    )
    return f"solid test\n{facet * triangles}endsolid test\n".encode()


def obj(faces: int = 1) -> bytes:
    return b"# cube\nv 0 0 0\nv 1 0 0\nv 0 1 0\n" + b"f 1 2 3\n" * faces


def zip_bytes(entries: dict[str, bytes], *, compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


RELS = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    b'<Relationship Target="/3D/3dmodel.model" Id="rel0" '
    b'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
    b"</Relationships>"
)


def model_xml(objects: int = 1, items: int | None = None, application: str = "") -> bytes:
    items = objects if items is None else items
    mesh = (
        "<mesh><vertices>"
        '<vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/>'
        '</vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh>'
    )
    meta = f'<metadata name="Application">{application}</metadata>' if application else ""
    objs = "".join(f'<object id="{i + 1}" type="model">{mesh}</object>' for i in range(objects))
    build = "".join(f'<item objectid="{i % max(objects, 1) + 1}"/>' for i in range(items))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<model unit="millimeter" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        f"{meta}<resources>{objs}</resources><build>{build}</build></model>"
    ).encode()


def minimal_3mf(objects: int = 1) -> bytes:
    return zip_bytes({"_rels/.rels": RELS, "3D/3dmodel.model": model_xml(objects)})


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


def bambu_project_3mf() -> bytes:
    """Bambu/Orca-like project: 3 objects on 2 plates with thumbnails."""
    plate = (
        '<plate><metadata key="plater_id" value="{i}"/>'
        '<metadata key="plater_name" value="{name}"/>'
        '<metadata key="thumbnail_file" value="Metadata/plate_{i}.png"/>{inst}</plate>'
    )
    inst = '<model_instance><metadata key="object_id" value="1"/></model_instance>'
    settings = (
        '<?xml version="1.0" encoding="UTF-8"?><config>'
        + plate.format(i=1, name="Base", inst=inst * 2)
        + plate.format(i=2, name="", inst=inst)
        + "</config>"
    ).encode()
    return zip_bytes(
        {
            "_rels/.rels": RELS,
            "3D/3dmodel.model": model_xml(3, application="BambuStudio-02.00.00.00"),
            "Metadata/model_settings.config": settings,
            "Metadata/project_settings.config": b'{"printer_model": "X1"}',
            "Metadata/plate_1.png": PNG,
            "Metadata/plate_1_small.png": PNG,
            "Metadata/plate_2.png": PNG,
        }
    )
