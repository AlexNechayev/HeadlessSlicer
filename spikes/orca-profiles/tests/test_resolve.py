"""Tests for resolve.py, using only vendor profiles bundled with Orca 2.4.2 (tests/fixtures)
plus synthetic user presets and synthetic vendors written to tmp_path.

    uv run --with pytest pytest spikes/orca-profiles/tests -q
"""
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))

import resolve
from resolve import ProfileLibrary, ResolveError, build_trio, diff_presets, flatten

PROFILES = HERE / "fixtures" / "profiles"
IMAGE = "headlessslicer/orca-cli-spike:2.4.2"


def raw(vendor, ptype, name):
    lib = ProfileLibrary()
    lib.add_system_dir(PROFILES)
    return lib.vendors[vendor][ptype][name].data


@pytest.fixture
def lib():
    lib = ProfileLibrary()
    lib.add_system_dir(PROFILES)
    return lib


def write(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def user_machine(**extra):
    return {"name": "My Klipper (tuned)", "from": "User", "inherits": "MyKlipper 0.4 nozzle",
            "printer_settings_id": "My Klipper (tuned)", "version": "2.4.0.0", **extra}


# ------------------------------------------------------------------ system chains
def test_system_machine_chain_and_child_wins(lib):
    r = lib.resolve("machine", "MyKlipper 0.4 nozzle")
    assert [p.name for p in r.chain] == ["MyKlipper 0.4 nozzle", "fdm_klipper_common", "fdm_machine_common"]
    leaf = raw("Custom", "machine", "MyKlipper 0.4 nozzle")
    for k, v in leaf.items():
        if k not in resolve.TREE_KEYS:
            assert r.config[k] == v
    # a key only the root sets survives
    root = raw("Custom", "machine", "fdm_machine_common")
    only_root = [k for k in root if k not in leaf and k not in resolve.TREE_KEYS
                 and k not in raw("Custom", "machine", "fdm_klipper_common")]
    assert only_root and all(r.config[k] == root[k] for k in only_root)
    assert r.provenance["printer_model"] == "MyKlipper 0.4 nozzle"


def test_templates_are_vendor_scoped(lib):
    # fdm_machine_common / fdm_klipper_common exist in both Custom and Voron
    assert "fdm_klipper_common" in lib.vendors["Custom"]["machine"]
    assert "fdm_klipper_common" in lib.vendors["Voron"]["machine"]
    r = lib.resolve("machine", "Voron 2.4 350 0.4 nozzle")
    assert [p.vendor for p in r.chain] == ["Voron", "Voron", "Voron"]


def test_filament_parent_in_orca_filament_library(lib):
    r = lib.resolve("filament", "Generic PLA @System")
    assert [p.name for p in r.chain] == ["Generic PLA @System", "fdm_filament_pla", "fdm_filament_common"]
    assert r.system_name == "Generic PLA @System"


def test_first_profiles_dir_wins(tmp_path):
    shutil.copytree(PROFILES / "Custom", tmp_path / "Custom")
    shutil.copy(PROFILES / "Custom.json", tmp_path / "Custom.json")
    p = tmp_path / "Custom" / "machine" / "MyKlipper 0.4 nozzle.json"
    data = json.loads(p.read_text())
    data["printer_notes"] = "from the desktop's system cache"
    p.write_text(json.dumps(data))
    lib = ProfileLibrary()
    lib.add_system_dir(tmp_path)  # like <data_dir>/system
    lib.add_system_dir(PROFILES)  # like resources/profiles
    assert lib.resolve("machine", "MyKlipper 0.4 nozzle").config["printer_notes"] == "from the desktop's system cache"
    assert "Voron" in lib.vendors  # vendors only in the second dir are still loaded


# ------------------------------------------------------------------ user presets
def test_user_machine_on_system_preset(lib):
    lib.add_user_preset(user_machine(nozzle_diameter=["0.4"], machine_start_gcode="PRINT_START"), "t")
    r = lib.resolve("machine", "My Klipper (tuned)")
    flat = flatten(r)
    assert flat["from"] == "User"
    assert flat["inherits"] == "MyKlipper 0.4 nozzle"  # label = system ancestor
    assert flat["machine_start_gcode"] == "PRINT_START"
    assert flat["printer_settings_id"] == "My Klipper (tuned)"
    assert flat["printable_area"] == raw("Custom", "machine", "MyKlipper 0.4 nozzle")["printable_area"]
    for k in ("instantiation", "setting_id", "base_id", "include", "renamed_from"):
        assert k not in flat


def test_lists_are_replaced_whole(lib):
    lib.add_user_preset(user_machine(printable_area=["0x0", "100x0", "100x100", "0x100"],
                                     retraction_length=["nil"]), "t")
    flat = flatten(lib.resolve("machine", "My Klipper (tuned)"))
    assert flat["printable_area"] == ["0x0", "100x0", "100x100", "0x100"]
    assert flat["retraction_length"] == ["nil"]  # a literal, not "inherit this element"


def test_user_process_inherits_user_process(lib):
    lib.add_user_preset({"name": "My Std", "from": "User", "inherits": "0.20mm Standard @MyKlipper",
                         "print_settings_id": "My Std", "wall_loops": "3"}, "a")
    lib.add_user_preset({"name": "My Std fast", "from": "User", "inherits": "My Std",
                         "print_settings_id": "My Std fast", "sparse_infill_density": "10%"}, "b")
    r = lib.resolve("process", "My Std fast")
    assert [p.name for p in r.chain][:3] == ["My Std fast", "My Std", "0.20mm Standard @MyKlipper"]
    flat = flatten(r)
    assert flat["wall_loops"] == "3" and flat["sparse_infill_density"] == "10%"
    assert flat["inherits"] == "0.20mm Standard @MyKlipper"
    assert flat["print_settings_id"] == "My Std fast"


def test_trio_sets_compatible_printers_for_user_machine(lib):
    lib.add_user_preset(user_machine(), "m")
    lib.add_user_preset({"name": "My Std", "from": "User", "inherits": "0.20mm Standard @MyKlipper",
                         "print_settings_id": "My Std", "compatible_printers": []}, "p")
    trio = build_trio(lib, "My Klipper (tuned)", "My Std", ["Generic PLA @System"])
    assert trio["process"]["compatible_printers"] == ["MyKlipper 0.4 nozzle"]
    assert trio["report"]["machine_system_name"] == "MyKlipper 0.4 nozzle"
    assert trio["filaments"][0]["from"] == "system"
    assert "inherits" not in trio["filaments"][0]


def test_trio_system_machine_with_other_vendor_process(lib):
    # Desktop users do this ("0.20mm Standard @Voron" on a MyKlipper); the CLI only
    # checks the explicit list, so it must name the machine.
    trio = build_trio(lib, "MyKlipper 0.4 nozzle", "0.20mm Standard @Voron", ["Generic PETG @System"])
    assert trio["process"]["compatible_printers"] == ["MyKlipper 0.4 nozzle"]
    assert any("did not list" in w for w in trio["report"]["warnings"])


def test_type_detected_from_settings_id(lib):
    p = lib.add_user_preset({"name": "X", "from": "User", "inherits": "Generic PLA @System",
                             "filament_settings_id": ["X"]}, "f")
    assert p.type == "filament"
    with pytest.raises(ResolveError):
        lib.add_user_preset({"name": "Y"}, "?")


def test_generic_fallback_to_system_library(lib):
    lib.add_user_preset({"name": "PLA from a Bambu project", "from": "User",
                         "inherits": "Generic PLA @BBL X1C", "filament_settings_id": ["x"]}, "f")
    r = lib.resolve("filament", "PLA from a Bambu project")
    assert r.chain[1].name == "Generic PLA @System"
    assert any("falls back" in w for w in lib.warnings)


def test_user_preset_cannot_inherit_a_template(lib):
    lib.add_user_preset({"name": "Bad", "from": "User", "inherits": "fdm_process_common",
                         "print_settings_id": "Bad"}, "p")
    with pytest.raises(ResolveError, match="non-visible template"):
        lib.resolve("process", "Bad")


def test_missing_vendor_is_reported(lib):
    lib.add_user_preset({"name": "Mine", "from": "User", "inherits": "SomeVendor X1 (0.4 nozzle)",
                         "printer_settings_id": "Mine"}, "m")
    with pytest.raises(ResolveError, match="vendor that defines it may be missing"):
        lib.resolve("machine", "Mine")


def test_cycle_detected(lib):
    lib.add_user_preset({"name": "A", "inherits": "B", "print_settings_id": "A"}, "a")
    lib.add_user_preset({"name": "B", "inherits": "A", "print_settings_id": "B"}, "b")
    with pytest.raises(ResolveError, match="cycle"):
        lib.resolve("process", "A")


def test_user_dir_layout(lib, tmp_path):
    write(tmp_path / "user" / "machine" / "m.json", user_machine())
    (tmp_path / "user" / "machine" / "m.info").write_text("sync_info = create\n")
    write(tmp_path / "user" / "process" / "p.json",
          {"name": "P", "from": "User", "inherits": "0.20mm Standard @MyKlipper"})
    added = lib.add_user_path(tmp_path / "user")
    assert {(p.type, p.name) for p in added} == {("machine", "My Klipper (tuned)"), ("process", "P")}


# ------------------------------------------------------------------ vendor features
def synthetic_vendor(root: Path) -> None:
    write(root / "Acme.json", {
        "name": "Acme", "version": "01.00.00.00",
        "process_list": [
            {"name": "fdm_process_common", "sub_path": "process/common.json"},
            {"name": "acme_fast_bits", "sub_path": "process/fast_bits.json"},
            {"name": "0.20mm Acme", "sub_path": "process/020.json"},
        ],
        "machine_list": [], "filament_list": [],
    })
    write(root / "Acme" / "process" / "common.json",
          {"type": "process", "name": "fdm_process_common", "instantiation": "false",
           "wall_loops": "2", "layer_height": "0.2", "outer_wall_speed": "100"})
    write(root / "Acme" / "process" / "fast_bits.json",
          {"type": "process", "name": "acme_fast_bits", "instantiation": "false",
           "outer_wall_speed": "300", "inner_wall_speed": "400"})
    write(root / "Acme" / "process" / "020.json",
          {"type": "process", "name": "0.20mm Acme", "instantiation": "true",
           "inherits": "fdm_process_common", "include": ["acme_fast_bits"],
           "renamed_from": "0.20mm Acme Old", "inner_wall_speed": "350"})


def test_include_layers_between_parent_and_own_keys(tmp_path):
    synthetic_vendor(tmp_path)
    lib = ProfileLibrary()
    lib.add_system_dir(tmp_path)
    r = lib.resolve("process", "0.20mm Acme")
    assert r.config["wall_loops"] == "2"           # parent
    assert r.config["outer_wall_speed"] == "300"   # include beats parent
    assert r.config["inner_wall_speed"] == "350"   # own key beats include
    assert r.provenance["outer_wall_speed"] == "acme_fast_bits (include)"


def test_renamed_from(tmp_path):
    synthetic_vendor(tmp_path)
    lib = ProfileLibrary()
    lib.add_system_dir(tmp_path)
    lib.add_user_preset({"name": "Old user", "from": "User", "inherits": "0.20mm Acme Old",
                         "print_settings_id": "Old user"}, "u")
    assert lib.resolve("process", "Old user").chain[1].name == "0.20mm Acme"


# ------------------------------------------------------------------ bundles
def make_printer_bundle(lib, path: Path) -> Path:
    """An .orca_printer as Orca 2.4.2 writes it: the printer fully flattened (Preset::save
    with no parent) minus print host keys, process/filament files copied as saved (diffs)."""
    lib.add_user_preset(user_machine(), "m")
    full_machine = lib.resolve("machine", "My Klipper (tuned)").config
    full_machine.update({"inherits": "MyKlipper 0.4 nozzle", "from": "User"})
    lib.user["machine"].clear()
    structure = {"version": "", "bundle_id": "offline_My Klipper (tuned)_1765800000000",
                 "bundle_type": "printer config bundle", "printer_preset_name": "My Klipper (tuned)",
                 "printer_config": ["printer/My Klipper (tuned).json"],
                 "filament_config": ["filament/My PLA.json"],
                 "process_config": ["process/My Std.json"]}
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("printer/My Klipper (tuned).json", json.dumps(full_machine))
        z.writestr("filament/My PLA.json", json.dumps(
            {"name": "My PLA", "from": "User", "inherits": "Generic PLA @System",
             "filament_settings_id": ["My PLA"], "nozzle_temperature": ["215"], "version": "2.4.0.0"}))
        z.writestr("process/My Std.json", json.dumps(
            {"name": "My Std", "from": "User", "inherits": "0.20mm Standard @MyKlipper",
             "print_settings_id": "My Std", "wall_loops": "4", "version": "2.4.0.0"}))
        z.writestr("bundle_structure.json", json.dumps(structure))
    return path


def test_orca_printer_bundle(lib, tmp_path):
    bundle = make_printer_bundle(lib, tmp_path / "My Klipper (tuned).orca_printer")
    added = lib.add_user_path(bundle)
    assert sorted((p.type, p.name) for p in added) == [
        ("filament", "My PLA"), ("machine", "My Klipper (tuned)"), ("process", "My Std")]
    assert lib.bundles[0]["structure"]["bundle_type"] == "printer config bundle"
    trio = build_trio(lib, "My Klipper (tuned)", "My Std", ["My PLA"])
    assert trio["process"]["wall_loops"] == "4"
    assert trio["filaments"][0]["nozzle_temperature"] == ["215"]
    assert trio["filaments"][0]["inherits"] == "Generic PLA @System"
    assert trio["process"]["compatible_printers"] == ["MyKlipper 0.4 nozzle"]


def test_cli_writes_trio(tmp_path):
    out = tmp_path / "out"
    user = write(tmp_path / "u" / "machine" / "m.json", user_machine())
    rc = resolve.main(["--profiles", str(PROFILES), "--user", str(user.parent.parent),
                       "--machine", "My Klipper (tuned)", "--process", "0.20mm Standard @MyKlipper",
                       "--filament", "Generic PLA @System", "--out", str(out)])
    assert rc == 0
    assert {p.name for p in out.iterdir()} == {"machine.json", "process.json", "filament_1.json", "report.json"}


def test_diff_presets():
    old = {("process", "A"): {"wall_loops": "2", "x": "1"}, ("process", "Gone"): {}}
    new = {("process", "A"): {"wall_loops": "3", "x": "1"}, ("filament", "New"): {}}
    d = diff_presets(old, new)
    assert d["added"] == [("filament", "New")]
    assert d["removed"] == [("process", "Gone")]
    assert d["changed"] == {("process", "A"): {"wall_loops": {"old": "2", "new": "3"}}}


# ------------------------------------------------------------------ real CLI (optional)
def docker_image_present() -> bool:
    if not shutil.which("docker"):
        return False
    return subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, check=False).returncode == 0


@pytest.mark.skipif(not docker_image_present(), reason=f"needs the HS-01 image {IMAGE}")
def test_orca_cli_accepts_flattened_user_trio(lib, tmp_path):
    bundle = make_printer_bundle(lib, tmp_path / "b.orca_printer")
    lib.add_user_path(bundle)
    trio = build_trio(lib, "My Klipper (tuned)", "My Std", ["My PLA"])
    prof = tmp_path / "prof"
    prof.mkdir()
    resolve.write_json(prof / "machine.json", trio["machine"])
    resolve.write_json(prof / "process.json", trio["process"])
    resolve.write_json(prof / "filament_1.json", trio["filaments"][0])
    subprocess.run([sys.executable, str(SPIKE.parent / "orca-cli" / "tools" / "make_stl.py"),
                    "cube", str(tmp_path / "cube.stl"), "20"], check=True, capture_output=True)
    out = tmp_path / "slice"
    subprocess.run([str(SPIKE / "slice.sh"), str(prof), str(out), str(tmp_path / "cube.stl")],
                   check=True, capture_output=True)
    gcode = (out / "plate_1.gcode").read_text()
    assert "; printer_settings_id = My Klipper (tuned)" in gcode
    assert "; print_settings_id = My Std" in gcode
    assert "; wall_loops = 4" in gcode
    assert "; nozzle_temperature = 215" in gcode
