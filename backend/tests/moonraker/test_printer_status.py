import asyncio
import socket
import time
from pathlib import Path
from typing import Any

import pytest
from fake_moonraker import FakeMoonraker
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from headlessslicer.config import Settings
from headlessslicer.main import create_app

pytestmark = pytest.mark.anyio

PRINTING = {
    "print_stats": {
        "state": "printing",
        "filename": "cube.gcode",
        "print_duration": 100.0,
        "info": {"current_layer": 3, "total_layer": 10},
    },
    "display_status": {"progress": 0.25},
    "virtual_sdcard": {"progress": 0.25},
    "heater_bed": {"temperature": 59.5, "target": 60.0, "power": 0.1},
}


def make_settings(tmp_path: Path, url: str | None) -> Settings:
    return Settings(data_dir=tmp_path / "data", moonraker_url=url)  # type: ignore[arg-type]


async def get_printer(app: Any) -> dict[str, Any]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as ac:
        return (await ac.get("/api/printer")).json()


async def wait_state(app: Any, state: str) -> dict[str, Any]:
    for _ in range(250):
        if (body := await get_printer(app))["state"] == state:
            return body
        await asyncio.sleep(0.02)
    raise AssertionError(f"never reached {state}")


async def test_not_configured_is_offline(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path, None))
    async with app.router.lifespan_context(app):
        body = await get_printer(app)
    assert body["state"] == "offline"
    assert body["connected"] is False
    assert body["message"] == "Moonraker not configured"
    assert app.state.printer_connection.ws is None


async def test_snapshot_and_incremental_update(fake: FakeMoonraker, tmp_path: Path) -> None:
    fake.objects.update(PRINTING)
    app = create_app(make_settings(tmp_path, fake.url))
    async with app.router.lifespan_context(app):
        body = await wait_state(app, "printing")
        assert body["connected"] is True
        assert body["file_name"] == "cube.gcode"
        assert body["progress"] == 0.25
        assert body["elapsed_s"] == 100.0
        assert body["eta_s"] == pytest.approx(300.0)
        assert (body["current_layer"], body["total_layer"]) == (3, 10)
        assert body["bed"] == {"actual": 59.5, "target": 60.0}
        assert body["hotend"] == {"actual": 21.0, "target": 0.0}

        async with app.state.event_bus.subscribe() as sub:
            await fake.push_status({"extruder": {"temperature": 200.0, "target": 210.0}})
            event = await asyncio.wait_for(sub.get(), 5)
        assert event is not None and event.type == "printer.status"
        assert event.data["hotend"] == {"actual": 200.0, "target": 210.0}
        assert event.data["state"] == "printing"


async def test_error_state_carries_klipper_message(fake: FakeMoonraker, tmp_path: Path) -> None:
    fake.objects["webhooks"] = {"state": "shutdown", "state_message": "MCU shutdown"}
    app = create_app(make_settings(tmp_path, fake.url))
    async with app.router.lifespan_context(app):
        body = await wait_state(app, "shutdown")
    assert body["message"] == "MCU shutdown"


async def test_offline_then_reconnect_published(fake: FakeMoonraker, tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path, fake.url))
    async with app.router.lifespan_context(app):
        await wait_state(app, "ready_idle")
        async with app.state.event_bus.subscribe() as sub:
            await fake.drop_connections()
            seen = []
            async with asyncio.timeout(10):
                while "ready_idle" not in seen[1:] or "offline" not in seen:
                    event = await sub.get()
                    assert event is not None
                    seen.append(event.data["state"])
        assert seen[0] == "offline"
        assert seen[-1] == "ready_idle"


async def test_unreachable_moonraker_is_offline(tmp_path: Path) -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(make_settings(tmp_path, f"http://127.0.0.1:{port}"))
    async with app.router.lifespan_context(app):
        body = await get_printer(app)
    assert body["state"] == "offline"
    assert body["connected"] is False
    assert body["message"]


async def test_ws_client_gets_snapshot_after_hello(fake: FakeMoonraker, tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path, fake.url))

    def run() -> list[dict[str, Any]]:
        with TestClient(app) as client:
            # The snapshot is whatever the tracker holds at connect time, which is
            # offline/startup until the Moonraker handshake finishes. Wait for the real
            # condition (tracker ready) so the snapshot is deterministic.
            deadline = time.monotonic() + 10
            while client.get("/api/printer").json()["state"] != "ready_idle":
                assert time.monotonic() < deadline, "printer never became ready_idle"
                time.sleep(0.01)
            with client.websocket_connect("/api/ws") as ws:
                return [ws.receive_json(), ws.receive_json()]

    messages = await asyncio.to_thread(run)
    assert messages[0]["type"] == "hello"
    assert messages[1]["type"] == "printer.status"
    assert messages[1]["data"]["state"] == "ready_idle"
    assert messages[1]["data"]["connected"] is True
