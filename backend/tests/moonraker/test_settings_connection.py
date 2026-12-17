import asyncio
from pathlib import Path

import pytest
from fake_moonraker import FakeMoonraker
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from headlessslicer.config import Settings
from headlessslicer.db import Database
from headlessslicer.main import create_app
from headlessslicer.settings_store import SettingsStore

pytestmark = pytest.mark.anyio

URL = "/api/settings/connection"


async def test_store_roundtrip(tmp_path: Path) -> None:
    db = Database(tmp_path / "a.db")
    await db.connect()
    store = SettingsStore(db)
    assert await store.get("k", "d") == "d"
    await store.set("k", {"a": 1})
    await store.set("k", "v2")
    assert await store.get("k") == "v2"
    assert await store.get_many(["k", "zz"]) == {"k": "v2"}
    await store.delete("k")
    assert await store.get("k") is None
    await db.close()


async def test_get_defaults_to_env(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            data_dir=tmp_path,
            moonraker_url="http://env.lan:7125",  # type: ignore[arg-type]
            moonraker_api_key="envkey",  # type: ignore[arg-type]
        )
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as ac,
    ):
        body = (await ac.get(URL)).json()
    assert body == {
        "moonraker_url": "http://env.lan:7125",
        "has_api_key": True,
        "mainsail_url": None,
    }


async def test_empty_by_default(client: AsyncClient) -> None:
    r = await client.get(URL)
    assert r.json() == {"moonraker_url": None, "has_api_key": False, "mainsail_url": None}


@pytest.mark.parametrize("bad", ["", "printer.lan", "ftp://x", "http://", "http://h:99999"])
async def test_put_rejects_bad_urls(client: AsyncClient, bad: str) -> None:
    assert (await client.put(URL, json={"moonraker_url": bad})).status_code == 422
    r = await client.put(URL, json={"moonraker_url": "http://h", "mainsail_url": bad or "x"})
    assert r.status_code == 422


async def test_put_saves_and_never_leaks_key(
    client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    r = await client.put(
        URL,
        json={
            "moonraker_url": " http://printer.lan:7125/ ",
            "api_key": "s3cret-key",
            "mainsail_url": "http://printer.lan/",
        },
    )
    assert r.status_code == 200
    expected = {
        "moonraker_url": "http://printer.lan:7125",
        "has_api_key": True,
        "mainsail_url": "http://printer.lan",
    }
    assert r.json() == expected
    got = await client.get(URL)
    assert got.json() == expected
    assert "s3cret-key" not in r.text + got.text + caplog.text

    # Omitted key is kept; empty string removes it; mainsail null clears.
    r = await client.put(URL, json={"moonraker_url": "http://printer.lan:7125"})
    assert r.json()["has_api_key"] is True
    assert r.json()["mainsail_url"] is None
    r = await client.put(URL, json={"moonraker_url": "http://printer.lan:7125", "api_key": ""})
    assert r.json()["has_api_key"] is False


async def test_stored_overrides_env(tmp_path: Path, fake: FakeMoonraker) -> None:
    env = Settings(data_dir=tmp_path, moonraker_url="http://env.invalid:7125")  # type: ignore[arg-type]
    app = create_app(env)
    async with app.router.lifespan_context(app):
        await app.state.settings_store.set("moonraker.url", fake.url)
    app = create_app(env)
    async with app.router.lifespan_context(app):
        await wait_connected(app)
        assert app.state.printer_connection.ws.connected  # env URL is unreachable


async def test_test_endpoint_ok(client: AsyncClient, fake: FakeMoonraker) -> None:
    r = await client.post(f"{URL}/test", json={"moonraker_url": fake.url})
    body = r.json()
    assert body["ok"] is True
    assert body["klippy_state"] == "ready"
    assert body["error"] is None


async def test_test_endpoint_uses_saved_values_and_key(
    client: AsyncClient, fake_with_key: FakeMoonraker
) -> None:
    bad = (await client.post(f"{URL}/test", json={"moonraker_url": fake_with_key.url})).json()
    assert bad["ok"] is False
    assert "API key" in bad["error"]
    ok = await client.post(
        f"{URL}/test", json={"moonraker_url": fake_with_key.url, "api_key": "test-key"}
    )
    assert ok.json()["ok"] is True
    # Nothing was saved by testing.
    assert (await client.get(URL)).json()["moonraker_url"] is None


async def test_test_endpoint_errors(client: AsyncClient) -> None:
    none = (await client.post(f"{URL}/test", json={})).json()
    assert none == {
        "ok": False,
        "klippy_state": None,
        "moonraker_version": None,
        "error": "Enter the Moonraker URL first.",
    }
    dead = (await client.post(f"{URL}/test", json={"moonraker_url": "http://127.0.0.1:9"})).json()
    assert dead["ok"] is False
    assert "Could not reach" in dead["error"]


async def wait_connected(app: FastAPI) -> None:
    for _ in range(250):
        ws = app.state.printer_connection.ws
        if ws is not None and ws.connected:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("never connected")


async def test_save_reconnects_live_status(
    app: FastAPI, client: AsyncClient, fake: FakeMoonraker
) -> None:
    conn = app.state.printer_connection
    assert conn.ws is None
    assert (await client.get("/api/printer")).json()["message"] == "Moonraker not configured"

    async with app.state.event_bus.subscribe() as sub:
        assert (await client.put(URL, json={"moonraker_url": fake.url})).status_code == 200
        first, first_tracker = conn.ws, conn.tracker
        assert first is not None
        # The save publishes a fresh snapshot for open clients.
        event = await asyncio.wait_for(anext(aiter(sub)), 2)
        assert event.type == "printer.status"
    await wait_connected(app)
    assert (await client.get("/api/printer")).json()["connected"] is True

    # Saving again swaps in a new socket and tracker and closes the old one.
    await client.put(URL, json={"moonraker_url": fake.url})
    assert conn.ws is not first
    assert conn.tracker is not first_tracker
    assert not first.connected
    await wait_connected(app)
