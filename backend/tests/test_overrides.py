import itertools
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from headlessslicer.overrides import (
    DEFAULT_BED_TYPE,
    JobOverrides,
    build_process_json,
    write_derived_process,
)

VENDOR = Path(__file__).parent / "fixtures/orca/vendor/Custom/process/fdm_process_common.json"


@pytest.fixture
def base() -> dict:
    return json.loads(VENDOR.read_text("utf-8"))


@pytest.mark.parametrize(
    ("supports", "brim", "infill"),
    list(itertools.product(["off", "normal", "tree"], ["off", "auto", "outer"], [0, 15, 100])),
)
def test_combinations(base, supports, brim, infill):
    out = build_process_json(base, JobOverrides(supports=supports, brim=brim, infill=infill))
    assert out["enable_support"] == ("0" if supports == "off" else "1")
    if supports != "off":
        assert out["support_type"] == f"{supports}(auto)"
    assert out["brim_type"] == {"off": "no_brim", "auto": "auto_brim", "outer": "outer_only"}[brim]
    assert out["sparse_infill_density"] == f"{infill}%"
    assert out["curr_bed_type"] == DEFAULT_BED_TYPE


def test_formats_match_real_profile(base):
    out = build_process_json(base, JobOverrides(supports="normal", infill=15))
    assert out["support_type"] == base["support_type"]
    assert out["sparse_infill_density"] == base["sparse_infill_density"]
    assert isinstance(base["enable_support"], str) and isinstance(out["enable_support"], str)


def test_base_unchanged_and_keys_kept(base):
    before = json.dumps(base, sort_keys=True)
    out = build_process_json(base, JobOverrides(supports="tree", brim="outer", infill=40))
    assert json.dumps(base, sort_keys=True) == before
    assert out["compatible_printers"] == base["compatible_printers"]
    assert set(base) <= set(out)
    assert out is not base


def test_no_overrides_only_sets_bed_type(base):
    out = build_process_json(base, None, "Smooth PEI Plate")
    assert out == {**base, "curr_bed_type": "Smooth PEI Plate"}


def test_bed_type_precedence(base):
    assert (
        build_process_json(base, JobOverrides(bed_type="Cool Plate"), "X")["curr_bed_type"]
        == "Cool Plate"
    )
    assert build_process_json(base, JobOverrides(), "X")["curr_bed_type"] == "X"
    assert build_process_json(base, None)["curr_bed_type"] == DEFAULT_BED_TYPE


@pytest.mark.parametrize(
    "bad",
    [
        {"supports": "on"},
        {"brim": "inner"},
        {"infill": -1},
        {"infill": 101},
        {"infill": 1.5},
        {"bed_type": ""},
        {"nope": 1},
    ],
)
def test_invalid_rejected(bad):
    with pytest.raises(ValidationError):
        JobOverrides(**bad)


def test_write_derived(tmp_path, base):
    src = tmp_path / "base.json"
    src.write_text(json.dumps(base))
    raw = src.read_bytes()
    out = write_derived_process(tmp_path / "job", src, JobOverrides(infill=40), "Cool Plate")
    assert out.parent == tmp_path / "job"
    data = json.loads(out.read_text())
    assert data["sparse_infill_density"] == "40%" and data["curr_bed_type"] == "Cool Plate"
    assert src.read_bytes() == raw
