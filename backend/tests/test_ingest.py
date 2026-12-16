import io
import json
import zipfile
from pathlib import Path

import pytest

from headlessslicer.config import Settings
from headlessslicer.ingest import (
    CompressionRatioError,
    ExtractTooLargeError,
    FileTooLargeError,
    IncomingFile,
    IngestError,
    IngestLimits,
    Job,
    LimitExceededError,
    TooManyFilesError,
    UnsafeArchiveError,
    UnsupportedUploadError,
    check_upload_name,
    create_job,
    delete_job,
    get_job,
    ingest,
    load_result,
)
from model_fixtures import (
    PNG,
    RELS,
    ascii_stl,
    bambu_project_3mf,
    binary_stl,
    minimal_3mf,
    model_xml,
    obj,
    zip_bytes,
)


@pytest.fixture
def job(tmp_path: Path) -> Job:
    return create_job(tmp_path / "data")


def run(job: Job, files: dict[str, bytes], limits: IngestLimits | None = None):
    return ingest(job, [IncomingFile(n, io.BytesIO(d)) for n, d in files.items()], limits)


def by_name(result):
    return {f.name: f for f in result.files}


# --- jobs ------------------------------------------------------------------------------


def test_create_and_get_job(tmp_path: Path) -> None:
    job = create_job(tmp_path)

    assert job.dir == tmp_path / "jobs" / job.id
    assert job.source_dir.is_dir()
    assert get_job(tmp_path, job.id) == job
    delete_job(job)
    with pytest.raises(FileNotFoundError):
        get_job(tmp_path, job.id)


@pytest.mark.parametrize("bad", ["../etc", "abc", "", "0" * 31 + "/"])
def test_get_job_rejects_malformed_ids(tmp_path: Path, bad: str) -> None:
    with pytest.raises(ValueError):
        get_job(tmp_path, bad)


def test_limits_from_settings(tmp_path: Path) -> None:
    s = Settings(data_dir=tmp_path, max_upload_mb=5, max_extract_mb=7, max_files_per_job=9)

    limits = IngestLimits.from_settings(s)

    assert (limits.max_upload_bytes, limits.max_extract_bytes, limits.max_files) == (
        5 * 1024 * 1024,
        7 * 1024 * 1024,
        9,
    )


# --- detection and metadata ------------------------------------------------------------


def test_plain_models(job: Job) -> None:
    result = run(
        job,
        {
            "bin.stl": binary_stl(4),
            "solid-header.stl": binary_stl(2, header=b"solid exported by CAD"),
            "ascii.stl": ascii_stl(3),
            "part.obj": obj(2),
            "plain.3mf": minimal_3mf(2),
        },
    )
    files = by_name(result)

    assert all(f.supported for f in result.files)
    assert files["bin.stl"].type == "stl"
    assert files["bin.stl"].stl.model_dump() == {"format": "binary", "triangles": 4}
    assert files["solid-header.stl"].stl.format == "binary"
    assert files["ascii.stl"].stl.model_dump() == {"format": "ascii", "triangles": 3}
    assert files["part.obj"].obj.model_dump() == {"vertices": 3, "faces": 2}
    three = files["plain.3mf"].three_mf
    assert (three.objects, three.instances, three.is_project) == (2, 2, False)
    assert [(p.index, p.thumbnail) for p in three.plates] == [(1, None)]
    for f in result.files:
        assert (job.source_dir / f.path).is_file()
        assert f.size == (job.source_dir / f.path).stat().st_size
        assert f.archive is None


def test_bambu_project_3mf(job: Job) -> None:
    f = run(job, {"project.3mf": bambu_project_3mf()}).files[0]

    assert f.supported and f.type == "3mf"
    info = f.three_mf
    assert info.is_project
    assert info.application == "BambuStudio-02.00.00.00"
    assert (info.objects, info.instances) == (3, 3)
    assert [p.model_dump() for p in info.plates] == [
        {"index": 1, "name": "Base", "thumbnail": "Metadata/plate_1.png", "objects": 2},
        {"index": 2, "name": None, "thumbnail": "Metadata/plate_2.png", "objects": 1},
    ]


def test_3mf_plates_from_thumbnails_without_model_settings(job: Job) -> None:
    data = zip_bytes(
        {
            "3D/3dmodel.model": model_xml(1),
            "Metadata/plate_1.png": PNG,
            "Metadata/plate_3.png": PNG,
        }
    )

    plates = run(job, {"x.3mf": data}).files[0].three_mf.plates

    assert [(p.index, p.thumbnail) for p in plates] == [
        (1, "Metadata/plate_1.png"),
        (3, "Metadata/plate_3.png"),
    ]


def test_detects_by_content_not_extension(job: Job) -> None:
    files = by_name(run(job, {"model.zip": minimal_3mf(), "noext": binary_stl(1)}))

    assert files["model.zip"].type == "3mf" and files["model.zip"].supported
    assert files["noext"].type == "stl" and files["noext"].supported


@pytest.mark.parametrize(
    ("name", "data", "type_", "code"),
    [
        ("part.step", b"ISO-10303-21;", "step", "unsupported_type"),
        ("part.stp", b"ISO-10303-21;", "step", "unsupported_type"),
        ("part.f3d", b"\0\1", "f3d", "unsupported_type"),
        ("part.scad", b"cube(10);", "scad", "unsupported_type"),
        ("readme.pdf", b"%PDF-1.7\n", "pdf", "not_a_model"),
        ("photo.png", PNG, "image", "not_a_model"),
        ("notes.txt", b"hello", "other", "not_a_model"),
        ("renamed.stl", PNG, "image", "not_a_model"),
        ("broken.stl", b"garbage that is not an stl", "stl", "corrupt"),
        ("truncated.stl", binary_stl(3)[:-10], "stl", "corrupt"),
        ("cut.stl", ascii_stl(2)[:-20], "stl", "corrupt"),
        ("empty.stl", b"", "stl", "corrupt"),
        ("none.stl", binary_stl(0), "stl", "empty_model"),
        ("bad.obj", b"\0\1\2binary", "obj", "corrupt"),
        ("points.obj", b"v 0 0 0\nv 1 0 0\nv 0 1 0\n", "obj", "empty_model"),
        ("bad.3mf", b"PK\x03\x04not really a zip", "3mf", "corrupt"),
        ("nomodel.3mf", zip_bytes({"readme.txt": b"hi"}), "3mf", "empty_model"),
        ("nobuild.3mf", zip_bytes({"_rels/.rels": RELS, "3D/3dmodel.model": model_xml(1, 0)}),
         "3mf", "empty_model"),
        ("badxml.3mf", zip_bytes({"3D/3dmodel.model": b"<model><oops"}), "3mf", "corrupt"),
        ("bomb.3mf", zip_bytes({"3D/3dmodel.model": b'<!DOCTYPE x [<!ENTITY a "aaaa">]>'
                                b"<model>&a;</model>"}), "3mf", "corrupt"),
        ("bad.zip", b"PK\x03\x04junk", "zip", "corrupt"),
    ],
)  # fmt: skip
def test_unsupported_files_are_listed_with_reason(
    job: Job, name: str, data: bytes, type_: str, code: str
) -> None:
    f = run(job, {name: data}).files[0]

    assert (f.type, f.supported, f.reason_code) == (type_, False, code)
    assert f.reason


# --- archives --------------------------------------------------------------------------


def test_zip_with_nested_folders_and_junk(job: Job) -> None:
    data = zip_bytes(
        {
            "Benchy/": b"",
            "Benchy/files/hull.stl": binary_stl(5),
            "Benchy/files/deep/flag.obj": obj(),
            "Benchy/files/plate.3mf": minimal_3mf(),
            "Benchy/images/photo.jpg": b"\xff\xd8\xff\xe0",
            "Benchy/LICENSE.txt": b"CC-BY",
            "Benchy/parts.zip": zip_bytes({"a.stl": binary_stl(1)}),
            "Benchy/model.step": b"ISO-10303-21;",
            "__MACOSX/Benchy/._hull.stl": b"\0",
            "Benchy/.DS_Store": b"\0",
            "Benchy/.hidden/x.stl": binary_stl(1),
        }
    )

    result = run(job, {"benchy.zip": data, "extra.stl": ascii_stl()})
    files = by_name(result)

    assert sorted(f.name for f in result.supported) == [
        "Benchy/files/deep/flag.obj",
        "Benchy/files/hull.stl",
        "Benchy/files/plate.3mf",
        "extra.stl",
    ]
    hull = files["Benchy/files/hull.stl"]
    assert hull.archive == "benchy.zip"
    assert hull.path == "benchy/Benchy/files/hull.stl"
    assert hull.stl.triangles == 5
    assert files["Benchy/parts.zip"].reason_code == "nested_archive"
    assert files["Benchy/model.step"].reason_code == "unsupported_type"
    assert files["Benchy/images/photo.jpg"].reason_code == "not_a_model"
    assert sorted(result.ignored) == [
        "benchy.zip/Benchy/.DS_Store",
        "benchy.zip/Benchy/.hidden/x.stl",
        "benchy.zip/__MACOSX/Benchy/._hull.stl",
    ]
    # the archive itself is not kept; nested archive not extracted
    assert not (job.source_dir / "benchy.zip").exists()
    assert not (job.source_dir / "benchy/Benchy/parts").exists()
    assert not (job.dir / "incoming").exists()
    assert len({f.id for f in result.files}) == len(result.files)


def test_result_is_saved_and_ids_are_stable(job: Job) -> None:
    result = run(job, {"a.stl": binary_stl(), "a (copy).zip": zip_bytes({"a.stl": obj()})})

    assert load_result(job) == result
    assert json.loads((job.dir / "ingest.json").read_text())["job_id"] == job.id


def test_duplicate_upload_names_get_suffix(job: Job) -> None:
    result = run(job, {"a.stl": binary_stl()}, None)
    more = ingest(job, [IncomingFile("a.stl", io.BytesIO(binary_stl()))])

    assert result.files[0].path == "a.stl"
    assert more.files[0].path == "a (2).stl"
    assert more.files[0].id != result.files[0].id


def test_upload_name_is_reduced_to_basename(job: Job) -> None:
    f = run(job, {"../../etc/evil.stl": binary_stl()}).files[0]

    assert f.name == f.path == "evil.stl"
    assert (job.source_dir / "evil.stl").is_file()


# --- malicious archives and limits -----------------------------------------------------


def raw_zip(*infos: tuple[zipfile.ZipInfo, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for info, data in infos:
            zf.writestr(info, data)
    return buf.getvalue()


@pytest.mark.parametrize("member", ["../evil.stl", "a/../../evil.stl", "/abs/evil.stl",
                                    "C:/evil.stl", "..\\evil.stl"])  # fmt: skip
def test_zip_slip_is_rejected(job: Job, member: str) -> None:
    data = raw_zip((zipfile.ZipInfo(member), binary_stl()))

    with pytest.raises(UnsafeArchiveError):
        run(job, {"evil.zip": data})
    assert not (job.dir.parent / "evil.stl").exists()
    assert not (job.dir / "evil.stl").exists()


def test_symlink_is_rejected(job: Job) -> None:
    link = zipfile.ZipInfo("link.stl")
    link.create_system = 3
    link.external_attr = 0o120777 << 16
    data = raw_zip((link, b"/etc/passwd"), (zipfile.ZipInfo("ok.stl"), binary_stl()))

    with pytest.raises(UnsafeArchiveError, match="symlink"):
        run(job, {"links.zip": data})


def test_duplicate_entries_are_rejected(job: Job) -> None:
    data = raw_zip((zipfile.ZipInfo("a.stl"), binary_stl()), (zipfile.ZipInfo("A.STL"), b"x"))

    with pytest.raises(UnsafeArchiveError, match="duplicate"):
        run(job, {"dup.zip": data})


def test_compression_ratio_bomb(job: Job) -> None:
    data = zip_bytes({"bomb.stl": b"\0" * (4 * 1024 * 1024)})

    with pytest.raises(CompressionRatioError) as exc:
        run(job, {"bomb.zip": data})
    assert exc.value.filename == "bomb.zip"
    assert isinstance(exc.value, LimitExceededError)


def test_compression_ratio_bomb_in_3mf(job: Job) -> None:
    data = zip_bytes({"3D/3dmodel.model": model_xml(1) + b" " * (4 * 1024 * 1024)})

    with pytest.raises(CompressionRatioError):
        run(job, {"bomb.3mf": data})


def test_extracted_size_limit(job: Job) -> None:
    limits = IngestLimits(max_extract_bytes=1000)
    data = zip_bytes({"a.stl": binary_stl(10), "b.stl": binary_stl(10)})  # 2 x 584 bytes

    with pytest.raises(ExtractTooLargeError):
        run(job, {"big.zip": data}, limits)


def test_extracted_size_limit_spans_archives(job: Job) -> None:
    limits = IngestLimits(max_extract_bytes=1000)
    one = zip_bytes({"a.stl": binary_stl(10)})

    with pytest.raises(ExtractTooLargeError):
        run(job, {"one.zip": one, "two.zip": one}, limits)


def test_too_many_files_in_zip(job: Job) -> None:
    data = zip_bytes({f"p{i}.stl": binary_stl(1) for i in range(5)})

    with pytest.raises(TooManyFilesError):
        run(job, {"many.zip": data}, IngestLimits(max_files=4))


def test_too_many_raw_entries_rejected_before_parsing(job: Job) -> None:
    data = zip_bytes({f"__MACOSX/{i}": b"" for i in range(50)})

    with pytest.raises(TooManyFilesError):
        run(job, {"junk.zip": data}, IngestLimits(max_files=4))


def test_too_many_uploads(job: Job) -> None:
    with pytest.raises(TooManyFilesError):
        run(job, {f"{i}.stl": binary_stl() for i in range(3)}, IngestLimits(max_files=2))


def test_oversize_upload(job: Job) -> None:
    with pytest.raises(FileTooLargeError) as exc:
        run(job, {"huge.stl": binary_stl(30)}, IngestLimits(max_upload_bytes=1000))
    assert exc.value.code == "file_too_large"
    assert "huge.stl" in str(exc.value)


# --- upload type check -----------------------------------------------------------------


@pytest.mark.parametrize("name", ["a.stl", "A.STL", "b.3mf", "c.obj", "d.zip", "e.step", "f.f3d"])
def test_check_upload_name_accepts_models(name: str) -> None:
    check_upload_name(name)


@pytest.mark.parametrize("name", ["a.pdf", "b.jpg", "c.txt", "noext", "../x.png"])
def test_check_upload_name_rejects_non_models(name: str) -> None:
    with pytest.raises(UnsupportedUploadError, match="Supported: STL, 3MF, OBJ and ZIP") as exc:
        check_upload_name(name)
    assert isinstance(exc.value, IngestError)
