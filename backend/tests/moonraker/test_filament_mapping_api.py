from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fake_moonraker import FakeMoonraker
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from headlessslicer.config import Settings
from headlessslicer.main import create_app
from headlessslicer.moonraker import MoonrakerClient, SpoolmanSpool
from headlessslicer.profiles import ProfileService
from headlessslicer.profiles.models import ActiveProfiles, PresetSummary

pytestmark = pytest.mark.anyio


def spool(sid: int, fid: int, vendor: str, name: str, material: str) -> dict[str, Any]:
    return {
        "id": sid,
        "remaining_weight": 500,
        "filament": {
            "id": fid,
            "name": name,
            "material": material,
            "color_hex": "FF0000",
            "vendor": {"id": 1, "name": vendor},
        },
    }


SPOOLS = [
    spool(1, 10, "Prusament", "Galaxy Black", "PLA"),
    spool(2, 10, "Prusament", "Galaxy Black", "PLA"),
    spool(3, 11, "Acme", "Orange", "PETG"),
]


def proxy(response: Any) -> tuple[int, Any]:
    return 200, {"result": {"response": response, "error": None}}


def set_presets(monkeypatch: pytest.MonkeyPatch, names: list[str]) -> None:
    async def active(self: ProfileService) -> ActiveProfiles:
        return ActiveProfiles(
            set_id="s" if names else None,
            activated_at=None,
            printer=None,
            processes=[],
            filaments=[PresetSummary(name=n, system_name="") for n in names],
        )

    monkeypatch.setattr(ProfileService, "active", active)


@pytest.fixture
async def client(
    fake: FakeMoonraker, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    set_presets(monkeypatch, ["Generic PLA", "Prusament PLA", "Generic PETG"])

    async def get_spool(self: MoonrakerClient, spool_id: int) -> SpoolmanSpool:
        return SpoolmanSpool.model_validate(SPOOLS[0])

    monkeypatch.setattr(MoonrakerClient, "get_spool", get_spool)
    fake.responses[("GET", "/server/spoolman/spool_id")] = (200, {"result": {"spool_id": 1}})
    fake.responses[("POST", "/server/spoolman/proxy")] = proxy(SPOOLS)
    app: FastAPI = create_app(
        Settings(data_dir=tmp_path / "data", moonraker_url=fake.url)  # type: ignore[arg-type]
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as ac,
    ):
        ac.app = app  # type: ignore[attr-defined]
        yield ac


async def test_overview_dedupes_and_suggests(client: AsyncClient) -> None:
    body = (await client.get("/api/filament-mapping")).json()
    assert body["has_profiles"] and body["mappings"] == []
    assert body["presets"] == ["Generic PLA", "Prusament PLA", "Generic PETG"]
    by_key = {f["key"]: f for f in body["filaments"]}
    assert set(by_key) == {"spoolman:10", "spoolman:11"}
    assert by_key["spoolman:10"]["spool_count"] == 2
    assert by_key["spoolman:10"]["mapping"] is None
    assert by_key["spoolman:10"]["suggestions"][0]["preset"] == "Prusament PLA"
    assert by_key["spoolman:11"]["suggestions"][0]["preset"] == "Generic PETG"


async def test_put_and_clear(client: AsyncClient) -> None:
    r = await client.put(
        "/api/filament-mapping", json={"key": "spoolman:10", "preset": "Generic PLA"}
    )
    assert r.status_code == 200
    assert r.json()["mapping"] == {"key": "spoolman:10", "preset": "Generic PLA", "stale": False}
    body = (await client.get("/api/filament-mapping")).json()
    entry = next(f for f in body["filaments"] if f["key"] == "spoolman:10")
    assert entry["mapping"]["preset"] == "Generic PLA" and entry["suggestions"] == []
    assert body["mappings"] == [{"key": "spoolman:10", "preset": "Generic PLA", "stale": False}]

    r = await client.put("/api/filament-mapping", json={"key": "spoolman:10", "preset": None})
    assert r.status_code == 200 and r.json()["mapping"] is None
    assert (await client.get("/api/filament-mapping")).json()["mappings"] == []


async def test_put_replaces_existing(client: AsyncClient) -> None:
    for preset in ("Generic PLA", "Prusament PLA"):
        await client.put("/api/filament-mapping", json={"key": "spoolman:10", "preset": preset})
    mappings = (await client.get("/api/filament-mapping")).json()["mappings"]
    assert [m["preset"] for m in mappings] == ["Prusament PLA"]


async def test_put_rejects_unknown_preset(client: AsyncClient) -> None:
    r = await client.put("/api/filament-mapping", json={"key": "spoolman:10", "preset": "Nope"})
    assert r.status_code == 422 and r.json()["code"] == "unknown_preset"
    r = await client.put("/api/filament-mapping", json={"key": "", "preset": None})
    assert r.status_code == 422


async def test_active_mapped_unmapped_and_stale(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = (await client.get("/api/filament-mapping/active")).json()
    assert body["mapped"] is False and body["stale"] is False and body["preset"] is None
    assert body["spool_id"] == 1 and body["filament_key"] == "spoolman:10"
    assert body["suggestions"][0]["preset"] == "Prusament PLA"

    await client.put("/api/filament-mapping", json={"key": "spoolman:10", "preset": "Generic PLA"})
    body = (await client.get("/api/filament-mapping/active")).json()
    assert body["mapped"] is True and body["preset"] == "Generic PLA" and body["suggestions"] == []

    set_presets(monkeypatch, ["Prusament PLA"])
    body = (await client.get("/api/filament-mapping/active")).json()
    assert body["mapped"] is False and body["stale"] is True and body["preset"] is None
    assert body["stale_preset"] == "Generic PLA"
    assert body["suggestions"][0]["preset"] == "Prusament PLA"
    overview = (await client.get("/api/filament-mapping")).json()
    assert overview["mappings"][0]["stale"] is True
    entry = next(f for f in overview["filaments"] if f["key"] == "spoolman:10")
    assert entry["mapping"]["stale"] is True and entry["suggestions"]


async def test_no_profiles(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    set_presets(monkeypatch, [])
    body = (await client.get("/api/filament-mapping")).json()
    assert body["has_profiles"] is False and body["presets"] == []
    assert all(f["suggestions"] == [] for f in body["filaments"])
    assert (await client.get("/api/filament-mapping/active")).json()["has_profiles"] is False
    r = await client.put("/api/filament-mapping", json={"key": "spoolman:10", "preset": "X"})
    assert r.status_code == 409 and r.json()["code"] == "no_profiles"


async def test_no_active_spool(client: AsyncClient, fake: FakeMoonraker) -> None:
    fake.responses[("GET", "/server/spoolman/spool_id")] = (200, {"result": {"spool_id": None}})
    body = (await client.get("/api/filament-mapping/active")).json()
    assert body["reachable"] and body["spool_id"] is None and body["mapped"] is False


async def test_not_configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_presets(monkeypatch, ["Generic PLA"])
    app = create_app(Settings(data_dir=tmp_path / "data", moonraker_url=None))  # type: ignore[arg-type]
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as ac,
    ):
        body = (await ac.get("/api/filament-mapping")).json()
        active = (await ac.get("/api/filament-mapping/active")).json()
    assert body["configured"] is False and body["filaments"] == [] and body["has_profiles"]
    assert active["configured"] is False and active["mapped"] is False


async def test_migration_creates_table(client: AsyncClient) -> None:
    db = client.app.state.db  # type: ignore[attr-defined]
    async with db.conn.execute("SELECT COUNT(*) FROM filament_mapping") as cur:
        assert (await cur.fetchone())[0] == 0
