from pathlib import Path
from typing import Any

import pytest
from fake_moonraker import FakeMoonraker
from httpx import ASGITransport, AsyncClient

from headlessslicer.config import Settings
from headlessslicer.main import create_app

pytestmark = pytest.mark.anyio

SPOOL = {
    "id": 3,
    "remaining_weight": 640.5,
    "filament": {
        "id": 1,
        "name": "Galaxy Black",
        "material": "PLA",
        "color_hex": "1A1A1A",
        "weight": 1000,
        "diameter": 1.75,
        "density": 1.24,
        "vendor": {"id": 2, "name": "Prusament"},
    },
}


def proxy(response: Any) -> tuple[int, Any]:
    return 200, {"result": {"response": response, "error": None}}


async def get(app: Any, path: str) -> tuple[int, dict[str, Any]]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as ac:
        r = await ac.get(path)
        return r.status_code, r.json()


def make_app(tmp_path: Path, url: str | None) -> Any:
    return create_app(Settings(data_dir=tmp_path / "data", moonraker_url=url))  # type: ignore[arg-type]


async def test_active_spool(fake: FakeMoonraker, tmp_path: Path) -> None:
    fake.responses[("GET", "/server/spoolman/spool_id")] = (200, {"result": {"spool_id": 3}})
    fake.responses[("POST", "/server/spoolman/proxy")] = proxy(SPOOL)
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        status, body = await get(app, "/api/spool/active")
    assert status == 200
    assert body["configured"] and body["reachable"]
    assert body["spool"] == {
        "id": 3,
        "filament_id": 1,
        "filament_name": "Galaxy Black",
        "vendor": "Prusament",
        "material": "PLA",
        "color_hex": "1A1A1A",
        "remaining_weight": 640.5,
        "initial_weight": 1000,
        "diameter": 1.75,
        "density": 1.24,
    }


async def test_no_active_spool(fake: FakeMoonraker, tmp_path: Path) -> None:
    fake.responses[("GET", "/server/spoolman/spool_id")] = (200, {"result": {"spool_id": None}})
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        status, body = await get(app, "/api/spool/active")
    assert status == 200
    assert body["configured"] and body["reachable"] and body["spool"] is None


async def test_spoolman_missing(fake: FakeMoonraker, tmp_path: Path) -> None:
    app = make_app(tmp_path, fake.url)  # fake has no spoolman routes: 404
    async with app.router.lifespan_context(app):
        status, body = await get(app, "/api/spool/active")
    assert status == 200
    assert body["configured"] is True
    assert body["reachable"] is False
    assert body["spool"] is None
    assert body["error"]


async def test_moonraker_down(tmp_path: Path) -> None:
    app = make_app(tmp_path, "http://127.0.0.1:1")
    async with app.router.lifespan_context(app):
        status, body = await get(app, "/api/spool/active")
    assert status == 200
    assert body["configured"] is True
    assert body["reachable"] is False
    assert body["error"]


async def test_not_configured(tmp_path: Path) -> None:
    app = make_app(tmp_path, None)
    async with app.router.lifespan_context(app):
        status, body = await get(app, "/api/spool/active")
        status2, body2 = await get(app, "/api/spool/list")
    assert status == 200
    assert body["configured"] is False and body["reachable"] is False
    assert status2 == 200 and body2["configured"] is False


async def test_cache_and_event(fake: FakeMoonraker, tmp_path: Path) -> None:
    fake.responses[("GET", "/server/spoolman/spool_id")] = (200, {"result": {"spool_id": 3}})
    fake.responses[("POST", "/server/spoolman/proxy")] = proxy(SPOOL)
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        async with app.state.event_bus.subscribe() as sub:
            await get(app, "/api/spool/active")
            await get(app, "/api/spool/active")
            event = await sub.get()
        while event is not None and event.type != "spool.active":
            event = await sub.get()
        assert event is not None
    assert event.type == "spool.active"
    assert event.data["spool"]["id"] == 3
    assert sum(r.path == "/server/spoolman/spool_id" for r in fake.requests) == 1


async def test_list(fake: FakeMoonraker, tmp_path: Path) -> None:
    archived = {**SPOOL, "id": 9, "archived": True}
    fake.responses[("POST", "/server/spoolman/proxy")] = proxy([SPOOL, archived])
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        status, body = await get(app, "/api/spool/list")
    assert status == 200 and body["reachable"]
    assert body["spools"] == [
        {
            "id": 3,
            "filament_id": 1,
            "filament_name": "Galaxy Black",
            "vendor": "Prusament",
            "material": "PLA",
            "color_hex": "1A1A1A",
            "remaining_weight": 640.5,
        }
    ]
