import json
import shutil
import stat
import zipfile
from pathlib import Path
from typing import Any

import defusedxml.ElementTree as SafeET
import pytest

from headlessslicer.ingest import (
    ExtractTooLargeError,
    IncomingFile,
    IngestLimits,
    UnsafeArchiveError,
    create_job,
    ingest,
)
from headlessslicer.threemf import (
    Bed,
    ObjectTooLargeError,
    PlateNotFoundError,
    ThreeMfError,
    extract_thumbnails,
    inspect_3mf,
    prepare_3mf,
)
from headlessslicer.threemf.prepare import SKELETON_KEYS

FIX = Path(__file__).parent / "fixtures" / "threemf"
BED250 = Bed.from_printable_area(["0x0", "250x0", "250x250", "0x250"])


def members(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def rewrite(src: Path, dst: Path, **changes: bytes | None) -> Path:
    """Copy ``src`` replacing/adding members (None removes); keys use ``__`` for ``/``."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        names = {k.replace("__", "/"): v for k, v in changes.items()}
        for n in zin.namelist():
            if n in names:
                if names[n] is not None:
                    zout.writestr(n, names[n])  # type: ignore[arg-type]
            else:
                zout.writestr(n, zin.read(n))
        for n, v in names.items():
            if n not in zin.namelist() and v is not None:
                zout.writestr(n, v)
    return dst


# ---- detection and plate list ---------------------------------------------------------


def test_project_detection_by_application(tmp_path: Path) -> None:
    assert inspect_3mf(FIX / "bambu_multiplate.3mf").is_project
    info = inspect_3mf(FIX / "orca_multiplate.3mf")
    assert info.is_project and info.application.startswith("OrcaSlicer-")  # type: ignore[union-attr]
    # project_settings present but another Application: Orca arranges it itself
    model = members(FIX / "orca_multiplate.3mf")["3D/3dmodel.model"]
    other = rewrite(
        FIX / "orca_multiplate.3mf",
        tmp_path / "other.3mf",
        **{"3D__3dmodel.model": model.replace(b"OrcaSlicer-", b"SomethingElse-")},
    )
    assert not inspect_3mf(other).is_project


def test_plate_list(tmp_path: Path) -> None:
    info = inspect_3mf(FIX / "bambu_multiplate.3mf", BED250)
    assert [p.index for p in info.plates] == [1, 2, 3]
    p1, p2, p3 = info.plates
    assert p1.name == "Cubes" and p1.object_count == 2 and p2.name == "Cylinder"
    assert p1.thumbnail == "Metadata/plate_1.png" and p3.object_count == 1
    assert p1.settings.get("print_sequence") == "by object"
    assert not p1.multi_filament and p1.filaments == [1]
    small = p3.objects[0]
    assert small.bbox is not None and small.bbox[0] == pytest.approx(35, abs=0.01)
    assert small.height == pytest.approx(10)
    assert any(o.overrides.get("wall_loops") == "5" for o in p1.objects)
    assert info.source_bed == (256, 256)
    assert all(p.fit and p.fit.status == "fits" for p in info.plates)

    thumbs = extract_thumbnails(FIX / "bambu_multiplate.3mf", tmp_path / "t")
    assert set(thumbs) == {1, 2, 3}
    assert thumbs[1].read_bytes().startswith(b"\x89PNG")


def test_plain_3mf_has_one_plate(tmp_path: Path) -> None:
    src = FIX / "orca_multiplate.3mf"
    plain = rewrite(
        src, tmp_path / "plain.3mf", Metadata__model_settings_config=None
    )  # no model_settings.config
    with zipfile.ZipFile(plain) as zf:
        assert "Metadata/model_settings.config" in zf.namelist()  # key used "_" not "/"
    plain = rewrite(src, tmp_path / "plain2.3mf", **{"Metadata__model_settings.config": None})
    info = inspect_3mf(plain)
    assert [p.index for p in info.plates] == [1, 2]  # from the thumbnails
    assert info.plates[0].object_count == 3 and info.plates[0].thumbnail == "Metadata/plate_1.png"


# ---- preparation -----------------------------------------------------------------------


def test_prepare_replaces_settings_with_skeleton(tmp_path: Path) -> None:
    src = FIX / "bambu_multiplate.3mf"
    out = tmp_path / "job" / "prepared.3mf"
    result = prepare_3mf(src, out, plate=2, bed=BED250)
    assert result.is_project and result.plate == 2 and not result.arrange
    assert result.slicer_args == ["--allow-newer-file", "--slice", "2"]
    assert result.fit and result.fit.status == "fits" and not result.flattened_multicolour
    assert result.warnings == []
    before, after = members(src), members(out)
    settings = json.loads(after["Metadata/project_settings.config"])
    assert set(settings) <= set(SKELETON_KEYS)
    for leaked in ("wall_generator", "seam_gap", "fuzzy_skin", "layer_height", "curr_bed_type"):
        assert leaked not in settings
    assert "printable_area" in settings
    # layout, object settings, plate names and thumbnails are untouched
    assert "Metadata/plate_1.png" in after
    assert before["3D/3dmodel.model"] == after["3D/3dmodel.model"]
    info = inspect_3mf(out, BED250)
    assert [p.name for p in info.plates] == ["Cubes", "Cylinder", "Small"]
    assert any(o.overrides.get("wall_loops") == "5" for o in info.plates[0].objects)
    assert info.plates[0].settings["print_sequence"] == "by object"
    assert not (tmp_path / "job" / "prepared.3mf.tmp").exists()


def test_prepare_drops_stale_results(tmp_path: Path) -> None:
    src = rewrite(
        FIX / "bambu_multiplate.3mf",
        tmp_path / "stale.3mf",
        **{
            "Metadata__plate_1.gcode": b"G1",
            "Metadata__plate_1.gcode.md5": b"x",
            "Metadata__plate_1.json": b"{}",
            "Metadata__filament_sequence.json": b"{}",
            "Metadata__process_settings_1.config": b"{}",
        },
    )
    after = members(prepare_3mf(src, tmp_path / "o.3mf").path)
    assert not [n for n in after if n.endswith((".gcode", ".md5", ".json")) or "_settings_" in n]


def test_strip_object_settings(tmp_path: Path) -> None:
    out = tmp_path / "o.3mf"
    prepare_3mf(FIX / "bambu_multiplate.3mf", out, strip_object_settings=True)
    info = inspect_3mf(out)
    assert not any(o.overrides for o in info.plates[0].objects)
    assert "print_sequence" not in info.plates[0].settings


def test_plain_3mf_is_copied_unchanged(tmp_path: Path) -> None:
    model = members(FIX / "orca_multiplate.3mf")["3D/3dmodel.model"]
    other = rewrite(
        FIX / "orca_multiplate.3mf",
        tmp_path / "other.3mf",
        **{"3D__3dmodel.model": model.replace(b"OrcaSlicer-", b"SomethingElse-")},
    )
    result = prepare_3mf(other, tmp_path / "o.3mf", plate=2)
    assert not result.is_project and result.plate is None
    assert result.slicer_args == ["--allow-newer-file"]
    assert (tmp_path / "o.3mf").read_bytes() == other.read_bytes()


def test_unknown_plate(tmp_path: Path) -> None:
    with pytest.raises(PlateNotFoundError):
        prepare_3mf(FIX / "bambu_multiplate.3mf", tmp_path / "o.3mf", plate=9)


# ---- multi-colour --------------------------------------------------------------------


def test_multicolour_is_flattened_with_warning(tmp_path: Path) -> None:
    src = FIX / "bambu_multicolour.3mf"
    before = inspect_3mf(src)
    assert before.plates[0].multi_filament and before.plates[0].filaments == [1, 2]
    assert any(o.painted for o in before.plates[0].objects)
    raw = members(src)
    assert b"paint_color" in b"".join(v for n, v in raw.items() if n.endswith(".model"))

    # add colour/tool/pause entries so the custom G-code handling is covered too
    gcode = (
        b'<?xml version="1.0"?><custom_gcodes_per_layer><plate><plate_info id="1"/>'
        b'<layer top_z="2" type="0" extruder="2" color="#FF0000" extra="" gcode="M600"/>'
        b'<layer top_z="3" type="2" extruder="2" color="#00FF00" extra="" gcode="T2"/>'
        b'<layer top_z="4" type="1" extruder="1" color="" extra="" gcode="M601"/>'
        b"</plate></custom_gcodes_per_layer>"
    )
    src2 = rewrite(src, tmp_path / "mc.3mf", **{"Metadata__custom_gcode_per_layer.xml": gcode})
    result = prepare_3mf(src2, tmp_path / "o.3mf", plate=1, bed=BED250)
    assert result.flattened_multicolour
    assert any("single filament" in w for w in result.warnings)

    after = members(result.path)
    assert all(b"paint_color" not in v for n, v in after.items() if n.endswith(".model"))
    after_info = inspect_3mf(result.path)
    assert after_info.plates[0].filaments == [1] and not after_info.plates[0].multi_filament
    ms = SafeET.fromstring(after["Metadata/model_settings.config"])
    assert {m.get("value") for m in ms.iter("metadata") if m.get("key") == "extruder"} == {"1"}
    layers = SafeET.fromstring(after["Metadata/custom_gcode_per_layer.xml"]).findall(".//layer")
    assert [layer.get("type") for layer in layers] == ["1"]  # only the pause remains
    settings = json.loads(after["Metadata/project_settings.config"])
    assert len(settings["filament_settings_id"]) == 1


def test_single_colour_has_no_warning(tmp_path: Path) -> None:
    result = prepare_3mf(FIX / "orca_multiplate.3mf", tmp_path / "o.3mf", plate=1, bed=BED250)
    assert result.warnings == [] and not result.flattened_multicolour


# ---- fit check -------------------------------------------------------------------------


def test_layout_too_wide_recommends_arrange(tmp_path: Path) -> None:
    src = FIX / "bambu_wide_layout.3mf"
    out = tmp_path / "o.3mf"
    result = prepare_3mf(src, out, bed=BED250)
    assert result.fit and result.fit.status == "does_not_fit"
    assert result.fit.recommendation == "arrange" and result.fit.layout_size[0] == 254
    assert not result.arrange and "--arrange" not in result.slicer_args
    assert result.warnings and "does not fit" in result.warnings[0]

    retry = prepare_3mf(src, out, bed=BED250, arrange=True)
    assert retry.arrange and retry.slicer_args[-2:] == ["--arrange", "1"]
    assert "re-arranged" in retry.warnings[0]
    # the same file fits its own 256 bed
    ok = prepare_3mf(src, out, bed=Bed.from_printable_area(["0x0", "256x0", "256x256", "0x256"]))
    assert ok.fit and ok.fit.status == "fits"


def test_fit_follows_orca_bed_shift(tmp_path: Path) -> None:
    # saved for a smaller bed: offsets from the bed centre are kept, always fits a larger bed
    assert inspect_3mf(FIX / "orca_small_bed.3mf", BED250).plates[0].fit.status == "fits"  # type: ignore[union-attr]
    # larger Bambu bed with exclude area: centred on ours
    assert inspect_3mf(FIX / "bambu_multiplate.3mf", BED250).plates[0].fit.status == "fits"  # type: ignore[union-attr]
    small = Bed.from_printable_area(["0x0", "100x0", "100x100", "0x100"])
    fit = inspect_3mf(FIX / "orca_multiplate.3mf", small).plates[0].fit
    assert fit and fit.status == "does_not_fit"  # 120 mm layout on a 100 mm bed


def test_object_larger_than_bed_is_an_error(tmp_path: Path) -> None:
    tiny = Bed.from_printable_area(["0x0", "12x0", "12x12", "0x12"])
    info = inspect_3mf(FIX / "bambu_multiplate.3mf", tiny)
    fit = info.plates[0].fit
    assert fit and fit.status == "object_too_large" and fit.too_large
    with pytest.raises(ObjectTooLargeError):
        prepare_3mf(FIX / "bambu_multiplate.3mf", tmp_path / "o.3mf", plate=1, bed=tiny)


def test_bed_from_printable_area_validates() -> None:
    with pytest.raises(ValueError):
        Bed.from_printable_area(["nope"])
    with pytest.raises(ValueError):
        Bed.from_printable_area(["0x0", "0x0"])


# ---- hostile input -------------------------------------------------------------------------


def zipped(path: Path, entries: dict[str, bytes], symlink: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for n, v in entries.items():
            zf.writestr(n, v)
        if symlink:
            zi = zipfile.ZipInfo(symlink)
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, "/etc/passwd")
    return path


def base_entries() -> dict[str, bytes]:
    return dict(members(FIX / "orca_multiplate.3mf"))


def test_zip_slip_and_absolute_names(tmp_path: Path) -> None:
    for evil in ("../evil.txt", "/abs.txt", "a/../../evil.txt"):
        src = zipped(tmp_path / "s.3mf", {**base_entries(), evil: b"x"})
        with pytest.raises(UnsafeArchiveError):
            prepare_3mf(src, tmp_path / "o.3mf")
        with pytest.raises(UnsafeArchiveError):
            inspect_3mf(src)
    assert not (tmp_path.parent / "evil.txt").exists()


def test_symlink_and_duplicate_entries(tmp_path: Path) -> None:
    src = zipped(tmp_path / "l.3mf", base_entries(), symlink="Metadata/link")
    with pytest.raises(UnsafeArchiveError):
        inspect_3mf(src)
    dup = tmp_path / "d.3mf"
    with zipfile.ZipFile(dup, "w") as zf:
        for n, v in base_entries().items():
            zf.writestr(n, v)
        with pytest.warns(UserWarning):
            zf.writestr("Metadata/project_settings.config", b"{}")
    with pytest.raises(UnsafeArchiveError):
        inspect_3mf(dup)


def test_external_entities_are_refused(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET")
    xxe = (
        f'<?xml version="1.0"?><!DOCTYPE c [<!ENTITY x SYSTEM "file://{secret}">]>'
        f'<config><plate><metadata key="plater_name" value="&x;"/></plate></config>'
    ).encode()
    src = rewrite(
        FIX / "orca_multiplate.3mf", tmp_path / "x.3mf", **{"Metadata__model_settings.config": xxe}
    )
    with pytest.raises(ThreeMfError):
        inspect_3mf(src)
    with pytest.raises(ThreeMfError):
        prepare_3mf(src, tmp_path / "o.3mf")
    assert not (tmp_path / "o.3mf").exists()


def test_entity_expansion_bomb(tmp_path: Path) -> None:
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
        b"<model>&b;</model>"
    )
    src = rewrite(FIX / "orca_multiplate.3mf", tmp_path / "b.3mf", **{"3D__3dmodel.model": bomb})
    with pytest.raises(ThreeMfError):
        inspect_3mf(src)


def test_size_caps(tmp_path: Path) -> None:
    big = rewrite(
        FIX / "orca_multiplate.3mf",
        tmp_path / "big.3mf",
        **{"Metadata__plate_9.png": b"\x89PNG\r\n\x1a\n" + bytes(2 * 1024 * 1024)},
    )
    with pytest.raises(ExtractTooLargeError):
        inspect_3mf(big, limits=IngestLimits(max_extract_bytes=1024 * 1024))
    # high-ratio entry (zip bomb)
    bomb = tmp_path / "bomb.3mf"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, v in base_entries().items():
            zf.writestr(n, v)
        zf.writestr("Metadata/pad.bin", bytes(50 * 1024 * 1024))
    with pytest.raises(Exception, match="compresses|extracts"):
        prepare_3mf(bomb, tmp_path / "o.3mf")


def test_corrupt_inputs(tmp_path: Path) -> None:
    junk = tmp_path / "junk.3mf"
    junk.write_bytes(b"not a zip")
    with pytest.raises(ThreeMfError):
        inspect_3mf(junk)
    with pytest.raises(ThreeMfError):  # no model
        inspect_3mf(zipped(tmp_path / "e.3mf", {"readme.txt": b"x"}))
    bad_settings = rewrite(
        FIX / "orca_multiplate.3mf",
        tmp_path / "bs.3mf",
        **{"Metadata__project_settings.config": b"{not json"},
    )
    with pytest.raises(ThreeMfError):
        prepare_3mf(bad_settings, tmp_path / "o.3mf")


def test_non_png_thumbnail_is_skipped(tmp_path: Path) -> None:
    src = rewrite(
        FIX / "orca_multiplate.3mf", tmp_path / "t.3mf", **{"Metadata__plate_1.png": b"<html>"}
    )
    assert 1 not in extract_thumbnails(src, tmp_path / "out")


# ---- integration with ingest ----------------------------------------------------------------


def test_prepare_an_ingested_project(tmp_path: Path) -> None:
    job = create_job(tmp_path)
    with (FIX / "bambu_multiplate.3mf").open("rb") as f:
        result = ingest(job, [IncomingFile("plates.3mf", f)])
    model = result.files[0]
    assert model.three_mf and model.three_mf.is_project and len(model.three_mf.plates) == 3
    source = job.source_dir / model.path
    prepared = prepare_3mf(source, job.dir / "prepared.3mf", plate=model.three_mf.plates[1].index)
    assert prepared.path.is_file() and prepared.plate == 2
    shutil.rmtree(job.dir)


def _unused(_: Any) -> None: ...
