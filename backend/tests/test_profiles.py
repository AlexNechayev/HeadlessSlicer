"""Profile bundle import: resolve, validate, diff, activate, zip safety.

Fixtures are vendor-only (copied from the HS-03 spike): Orca's shipped profiles are the
``Voron`` and ``OrcaFilamentLibrary`` vendors; ``Custom`` plays the printer vendor that
is not in any Orca release and must be uploaded.
"""

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from headlessslicer.config import Settings
from headlessslicer.main import create_app
from headlessslicer.profiles.errors import UnsafeArchiveError
from headlessslicer.profiles.safezip import ZipLimits, extract_json, read_members
from headlessslicer.profiles.store import ProfileSet

pytestmark = pytest.mark.anyio

FIXTURES = Path(__file__).parent / "fixtures" / "orca"
MACHINE = {
    "name": "My Klipper (tuned)",
    "from": "User",
    "inherits": "MyKlipper 0.4 nozzle",
    "printer_settings_id": "My Klipper (tuned)",
    "printer_model": "Generic Klipper Printer",
    "gcode_flavor": "klipper",
    "nozzle_diameter": ["0.4"],
    "thumbnails": "48x48/PNG",
}
PROCESS = {
    "name": "My Std",
    "from": "User",
    "inherits": "0.20mm Standard @MyKlipper",
    "print_settings_id": "My Std",
    "wall_loops": "4",
}
FILAMENT = {
    "name": "My PLA",
    "from": "User",
    "inherits": "Generic PLA @System",
    "filament_settings_id": ["My PLA"],
    "nozzle_temperature": ["215"],
}


def make_bundle(
    machine: dict[str, Any] | None = MACHINE,
    process: dict[str, Any] = PROCESS,
    filament: dict[str, Any] = FILAMENT,
    extra: dict[str, bytes] | None = None,
) -> bytes:
    buf = io.BytesIO()
    structure = {"bundle_type": "printer config bundle"}
    with zipfile.ZipFile(buf, "w") as z:
        if machine is not None:
            z.writestr("printer/m.json", json.dumps(machine))
            structure["printer_config"] = ["printer/m.json"]  # type: ignore[assignment]
        z.writestr("process/p.json", json.dumps(process))
        z.writestr("filament/f.json", json.dumps(filament))
        for name, data in (extra or {}).items():
            z.writestr(name, data)
        z.writestr("bundle_structure.json", json.dumps(structure))
    return buf.getvalue()


def vendor_zip(prefix: str = "system/") -> bytes:
    buf = io.BytesIO()
    root = FIXTURES / "vendor"
    with zipfile.ZipFile(buf, "w") as z:
        for f in root.rglob("*.json"):
            z.write(f, prefix + f.relative_to(root).as_posix())
    return buf.getvalue()


@pytest.fixture
def settings(data_dir: Path) -> Settings:
    return Settings(data_dir=data_dir, orca_resources_dir=FIXTURES / "resources")


async def do_import(client: AsyncClient, bundle: bytes, vendor: bytes | None = None):
    files: dict[str, Any] = {"bundle": ("b.orca_printer", bundle)}
    if vendor is not None:
        files["vendor"] = ("vendor.zip", vendor)
    return await client.post("/api/profiles/import", files=files)


# ------------------------------------------------------------------ resolve
async def test_import_resolves_against_uploaded_vendor(client: AsyncClient, data_dir: Path):
    r = await do_import(client, make_bundle(), vendor_zip())
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["printer"]["name"] == "My Klipper (tuned)"
    assert body["printer"]["system_name"] == "MyKlipper 0.4 nozzle"
    assert body["printer"]["vendor"] == "Custom"
    assert [p["name"] for p in body["processes"]] == ["My Std"]
    assert [f["name"] for f in body["filaments"]] == ["My PLA"]
    assert {(a["type"], a["name"]) for a in body["diff"]["added"]} == {
        ("machine", "My Klipper (tuned)"),
        ("process", "My Std"),
        ("filament", "My PLA"),
    }
    assert body["warnings"] == []
    # nothing is active, and raw uploads are kept
    assert (await client.get("/api/profiles")).json()["set_id"] is None
    staged = data_dir / "profiles" / ".staging" / body["id"]
    assert (staged / "raw" / "bundle.orca_printer").is_file()
    assert (staged / "raw" / "vendor.zip").is_file()


async def test_flattened_files_are_self_contained(client: AsyncClient, data_dir: Path):
    body = (await do_import(client, make_bundle(), vendor_zip())).json()
    await client.post(f"/api/profiles/import/{body['id']}/activate")
    s = ProfileSet.load(data_dir / "profiles" / body["id"])
    process = s.flat("process", "My Std")
    assert process["inherits"] == "0.20mm Standard @MyKlipper"  # a label: nearest system ancestor
    assert process["wall_loops"] == "4"  # own key
    assert process["layer_height"] == "0.2"  # from the vendor parent
    assert process["compatible_printers"] == ["MyKlipper 0.4 nozzle"]
    filament = s.flat("filament", "My PLA")
    assert filament["nozzle_temperature"] == ["215"]
    assert filament["filament_type"] == ["PLA"]  # from the library chain
    assert filament["compatible_printers"] == ["MyKlipper 0.4 nozzle"]
    assert s.flat("machine")["gcode_flavor"] == "klipper"
    for t, n in (("machine", None), ("process", "My Std"), ("filament", "My PLA")):
        assert s.preset_path(t, n).is_file()  # type: ignore[arg-type]


async def test_missing_vendor_is_a_clear_error(client: AsyncClient, data_dir: Path):
    r = await do_import(client, make_bundle())
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "unresolved_inheritance"
    assert "MyKlipper 0.4 nozzle" in body["message"] and "vendor" in body["message"]
    assert body["details"][0]["name"] == "My Klipper (tuned)"
    assert not list((data_dir / "profiles" / ".staging").iterdir())  # nothing left staged


# --------------------------------------------------------------- validation
async def test_bundle_must_have_one_printer(client: AsyncClient):
    r = await do_import(client, make_bundle(machine=None), vendor_zip())
    assert r.status_code == 422 and r.json()["code"] == "invalid_bundle"
    two = make_bundle(extra={"printer/second.json": json.dumps({**MACHINE, "name": "B"}).encode()})
    r = await do_import(client, two, vendor_zip())
    assert r.status_code == 422 and "2 printer presets" in r.json()["message"]


async def test_not_a_zip_and_bad_json(client: AsyncClient):
    r = await do_import(client, b"hello")
    assert r.status_code == 422 and r.json()["code"] == "invalid_bundle"
    r = await do_import(client, make_bundle(extra={"process/bad.json": b"{"}), vendor_zip())
    assert r.status_code == 422 and "not valid JSON" in r.json()["message"]


async def test_thumbnails_off_warns(client: AsyncClient):
    r = await do_import(client, make_bundle({**MACHINE, "thumbnails": ""}), vendor_zip())
    assert r.status_code == 201
    assert any("thumbnails" in w for w in r.json()["warnings"])


async def test_bad_vendor_zip(client: AsyncClient):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("readme.json", "{}")
    r = await do_import(client, make_bundle(), buf.getvalue())
    assert r.status_code == 422 and r.json()["code"] == "invalid_vendor"


@pytest.mark.parametrize("prefix", ["", "system/", "Custom/system/"])
async def test_vendor_zip_layouts(client: AsyncClient, prefix: str):
    r = await do_import(client, make_bundle(), vendor_zip(prefix))
    assert r.status_code == 201, r.text


# ----------------------------------------------------------- diff + activate
async def test_activate_then_diff_against_active(client: AsyncClient, data_dir: Path):
    first = (await do_import(client, make_bundle(), vendor_zip())).json()
    r = await client.post(f"/api/profiles/import/{first['id']}/activate")
    assert r.status_code == 200
    active = r.json()
    assert active["set_id"] == first["id"]
    assert active["printer"]["name"] == "My Klipper (tuned)"
    assert [p["name"] for p in active["processes"]] == ["My Std"]
    assert (await client.get("/api/profiles")).json() == active
    assert (await client.get(f"/api/profiles/import/{first['id']}")).status_code == 404

    new_process = {**PROCESS, "wall_loops": "3", "name": "My Std"}
    new_filament = {**FILAMENT, "name": "My PETG", "filament_settings_id": ["My PETG"]}
    bundle = make_bundle(process=new_process, filament=new_filament)
    second = (await do_import(client, bundle, vendor_zip())).json()
    assert second["active_set_id"] == first["id"]
    diff = second["diff"]
    assert diff["added"] == [{"type": "filament", "name": "My PETG"}]
    assert diff["removed"] == [{"type": "filament", "name": "My PLA"}]
    assert [c["name"] for c in diff["changed"]] == ["My Std"]
    (change,) = diff["changed"][0]["keys"]
    assert change == {
        "key": "wall_loops",
        "old": "4",
        "new": "3",
        "old_set_by": "My Std",
        "new_set_by": "My Std",
    }
    # still the old set until activated
    assert (await client.get("/api/profiles")).json()["set_id"] == first["id"]
    assert (await client.post(f"/api/profiles/import/{second['id']}/activate")).status_code == 200
    now = (await client.get("/api/profiles")).json()
    assert now["set_id"] == second["id"] and [f["name"] for f in now["filaments"]] == ["My PETG"]
    # the previous set stays on disk, and activating again is idempotent
    assert (data_dir / "profiles" / first["id"] / "manifest.json").is_file()
    assert (await client.post(f"/api/profiles/import/{second['id']}/activate")).status_code == 200


async def test_activate_unknown_import(client: AsyncClient):
    for bad in ("0" * 32, "../etc", "nope"):
        r = await client.post(f"/api/profiles/import/{bad}/activate")
        assert r.status_code == 404, bad


async def test_list_before_any_import(client: AsyncClient):
    r = await client.get("/api/profiles")
    assert r.json() == {
        "set_id": None,
        "activated_at": None,
        "printer": None,
        "processes": [],
        "filaments": [],
    }


async def test_upload_size_cap(data_dir: Path):
    app = create_app(Settings(data_dir=data_dir, max_upload_mb=1, orca_resources_dir=None))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c,
    ):
        r = await do_import(c, b"x" * (1024 * 1024 + 1))
        assert r.status_code == 413 and r.json()["code"] == "limit_exceeded"


# --------------------------------------------------------------- zip safety
def zip_with(path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return path


LIMITS = ZipLimits(max_bytes=1024, max_files=10)


@pytest.mark.parametrize("name", ["../evil.json", "a/../../evil.json", "/abs.json", "C:/x.json"])
def test_zip_slip_rejected(tmp_path: Path, name: str):
    z = zip_with(tmp_path / "z.zip", {name: b"{}"})
    with pytest.raises(UnsafeArchiveError):
        extract_json(z, tmp_path / "out", LIMITS)
    with pytest.raises(UnsafeArchiveError):
        read_members(z, LIMITS)
    assert not (tmp_path / "evil.json").exists()


def test_symlink_rejected(tmp_path: Path):
    p = tmp_path / "z.zip"
    with zipfile.ZipFile(p, "w") as z:
        info = zipfile.ZipInfo("link.json")
        info.external_attr = 0o120777 << 16
        z.writestr(info, "/etc/passwd")
    with pytest.raises(UnsafeArchiveError):
        read_members(p, LIMITS)


def test_size_and_count_caps(tmp_path: Path):
    from headlessslicer.profiles.errors import LimitExceededError

    big = zip_with(tmp_path / "big.zip", {"a.json": b" " * 2000})
    with pytest.raises(LimitExceededError):
        extract_json(big, tmp_path / "o1", LIMITS)
    many = zip_with(tmp_path / "many.zip", {f"{i}.json": b"{}" for i in range(11)})
    with pytest.raises(LimitExceededError):
        read_members(many, LIMITS)


async def test_zip_slip_via_api(client: AsyncClient, data_dir: Path):
    r = await do_import(client, make_bundle(), zip_with_bytes({"../../evil.json": b"{}"}))
    assert r.status_code == 400 and r.json()["code"] == "unsafe_archive"
    assert not (data_dir / "evil.json").exists()


def zip_with_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()
