import asyncio
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fake_moonraker import FakeMoonraker

from headlessslicer.moonraker import (
    Connected,
    Disconnected,
    KlippyStateChanged,
    MoonrakerAPIError,
    MoonrakerEvent,
    MoonrakerTimeoutError,
    MoonrakerUnreachableError,
    MoonrakerWebSocket,
    Notification,
    PrinterState,
    PrinterStateTracker,
    StatusSnapshot,
    StatusUpdate,
)
from headlessslicer.moonraker.websocket import websocket_url

pytestmark = pytest.mark.anyio

OBJECTS = {"print_stats": None, "webhooks": None, "extruder": ["temperature", "target"]}


@asynccontextmanager
async def ws_client(url: str, **kwargs: Any) -> AsyncIterator[MoonrakerWebSocket]:
    kwargs.setdefault("reconnect_initial", 0.05)
    kwargs.setdefault("reconnect_max", 0.2)
    kwargs.setdefault("klippy_poll_interval", 0.05)
    kwargs.setdefault("request_timeout", 2)
    async with MoonrakerWebSocket(url, **kwargs) as client:
        yield client


async def next_event(
    events: Any, kind: type | tuple[type, ...], where: Callable[[Any], bool] = lambda e: True
) -> Any:
    async def find() -> MoonrakerEvent:
        async for event in events:
            if isinstance(event, kind) and where(event):
                return event
        raise AssertionError("stream ended")

    return await asyncio.wait_for(find(), 5)


def test_websocket_url() -> None:
    assert websocket_url("http://p.lan:7125/") == "ws://p.lan:7125/websocket"
    assert websocket_url("https://p.lan") == "wss://p.lan/websocket"


async def test_identify_and_initial_subscribe(fake: FakeMoonraker) -> None:
    async with ws_client(fake.url, objects=OBJECTS) as client, client.events() as events:
        connected = await next_event(events, Connected)
        snapshot = await next_event(events, StatusSnapshot)

    identify = fake.rpc("server.connection.identify")[0]["params"]
    assert identify["client_name"] == "HeadlessSlicer"
    assert identify["type"] == "web"
    assert connected.connection_id == 1
    assert fake.rpc("printer.objects.subscribe")[0]["params"] == {"objects": OBJECTS}
    assert snapshot.status["print_stats"]["state"] == "standby"


async def test_request_response_correlation(fake: FakeMoonraker) -> None:
    async with ws_client(fake.url) as client:
        await client.wait_connected(5)
        # The slow request is answered last; each caller must still get its own result.
        results = await asyncio.gather(
            client.call("test.echo", {"value": "slow", "delay": 0.3}),
            client.call("test.echo", {"value": "medium", "delay": 0.1}),
            client.call("test.echo", {"value": "fast", "delay": 0}),
        )

    assert results == ["slow", "medium", "fast"]
    ids = [call["id"] for call in fake.rpc("test.echo")]
    assert len(set(ids)) == 3


async def test_rpc_errors_are_typed(fake: FakeMoonraker) -> None:
    async with ws_client(fake.url) as client:
        await client.wait_connected(5)
        with pytest.raises(MoonrakerAPIError, match="nope") as excinfo:
            await client.call("test.fail", {"code": 400, "message": "nope"})
        assert excinfo.value.status == 400
        with pytest.raises(MoonrakerTimeoutError):
            await client.call("test.never", timeout=0.1)


async def test_call_when_not_connected_raises() -> None:
    client = MoonrakerWebSocket("http://127.0.0.1:9")
    with pytest.raises(MoonrakerUnreachableError):
        await client.call("server.info")


async def test_subscribe_and_incremental_merge(fake: FakeMoonraker) -> None:
    tracker = PrinterStateTracker()
    async with ws_client(fake.url, objects=OBJECTS) as client:
        client.add_listener(tracker.handle)
        async with client.events() as events:
            await next_event(events, StatusSnapshot)
            assert tracker.state is PrinterState.READY_IDLE

            await fake.push_status(
                {"print_stats": {"state": "printing", "filename": "benchy.gcode"}}
            )
            update = await next_event(events, StatusUpdate)
            await fake.push_status({"extruder": {"temperature": 215.5}})
            await next_event(events, StatusUpdate)

    assert update.status == {"print_stats": {"state": "printing", "filename": "benchy.gcode"}}
    status = tracker.status
    assert status.state is PrinterState.PRINTING
    assert status.print_stats.filename == "benchy.gcode"
    assert status.extruder.temperature == 215.5
    assert status.extruder.target == 0.0  # kept from the snapshot


async def test_resubscribe_replaces_subscription(fake: FakeMoonraker) -> None:
    async with ws_client(fake.url, objects=OBJECTS) as client, client.events() as events:
        await next_event(events, StatusSnapshot)
        snapshot = await client.subscribe({"print_stats": None})

    assert snapshot == {"print_stats": fake.objects["print_stats"]}
    assert fake.rpc("printer.objects.subscribe")[-1]["params"] == {"objects": {"print_stats": None}}


async def test_reconnect_and_resubscribe(fake: FakeMoonraker) -> None:
    tracker = PrinterStateTracker()
    async with ws_client(fake.url, objects=OBJECTS) as client:
        client.add_listener(tracker.handle)
        async with client.events() as events:
            await next_event(events, StatusSnapshot)

            await fake.drop_connections()
            await next_event(events, Disconnected)
            assert tracker.state is PrinterState.OFFLINE
            with pytest.raises(MoonrakerUnreachableError):
                await client.call("server.info")

            # Changes made while we were away arrive in the new snapshot.
            fake.objects["print_stats"]["state"] = "paused"
            connected = await next_event(events, Connected)
            snapshot = await next_event(events, StatusSnapshot)

            await fake.push_status({"extruder": {"temperature": 100.0}})
            await next_event(events, StatusUpdate)

    assert connected.connection_id == 2
    assert len(fake.rpc("server.connection.identify")) == 2
    subscribes = fake.rpc("printer.objects.subscribe")
    assert len(subscribes) == 2
    assert subscribes[1]["params"] == {"objects": OBJECTS}
    assert snapshot.status["print_stats"]["state"] == "paused"
    assert tracker.state is PrinterState.PAUSED
    assert tracker.status.extruder.temperature == 100.0


async def test_reconnects_when_server_starts_later() -> None:
    fake = FakeMoonraker()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    async with (
        ws_client(f"http://127.0.0.1:{port}", objects=OBJECTS) as client,
        client.events() as events,
    ):
        await next_event(events, Disconnected)  # connect refused
        assert not client.connected
    # A real server on another port: the client retries until it can connect.
    async with fake.serve(), ws_client(fake.url, objects=OBJECTS) as client:
        await client.wait_connected(5)
        assert client.connected


async def test_klippy_notifications_and_resubscribe(fake: FakeMoonraker) -> None:
    fake.klippy_state = "startup"
    tracker = PrinterStateTracker()
    async with ws_client(fake.url, objects=OBJECTS) as client:
        client.add_listener(tracker.handle)
        async with client.events() as events:
            await next_event(events, KlippyStateChanged, lambda e: e.state == "startup")
            assert tracker.state is PrinterState.STARTUP
            assert fake.rpc("printer.objects.subscribe") == []

            fake.klippy_state = "ready"
            await fake.notify("notify_klippy_ready")
            await next_event(events, StatusSnapshot)
            assert tracker.state is PrinterState.READY_IDLE

            fake.klippy_state = "shutdown"
            fake.objects["webhooks"] = {"state": "shutdown", "state_message": "MCU shutdown"}
            await fake.notify("notify_klippy_shutdown")
            await next_event(events, KlippyStateChanged, lambda e: e.state == "shutdown")
            assert tracker.state is PrinterState.SHUTDOWN
            await next_event(events, StatusSnapshot)
            assert tracker.status.message == "MCU shutdown"

            fake.klippy_state = "disconnected"
            await fake.notify("notify_klippy_disconnected")
            await next_event(events, KlippyStateChanged, lambda e: e.state == "disconnected")
            assert tracker.state is PrinterState.OFFLINE

            await fake.notify("notify_history_changed", [{"action": "added"}])
            other = await next_event(events, Notification)

    assert other.method == "notify_history_changed"


async def test_api_key_on_websocket(fake_with_key: FakeMoonraker) -> None:
    async with ws_client(fake_with_key.url, api_key="test-key") as client:
        await client.wait_connected(5)

    assert fake_with_key.ws_headers[0]["x-api-key"] == "test-key"
    assert fake_with_key.rpc("server.connection.identify")[0]["params"]["api_key"] == "test-key"


async def test_wrong_api_key_keeps_retrying(fake_with_key: FakeMoonraker) -> None:
    async with ws_client(fake_with_key.url, api_key="wrong") as client:
        async with client.events() as events:
            await next_event(events, Disconnected)
            await next_event(events, Disconnected)
        assert not client.connected
    assert len(fake_with_key.ws_headers) >= 2


async def test_close_ends_event_streams(fake: FakeMoonraker) -> None:
    client = MoonrakerWebSocket(fake.url)
    await client.start()
    await client.wait_connected(5)
    async with client.events() as events:
        await client.close()
        assert [event async for event in events] == []
    assert not client.connected
    await asyncio.sleep(0.1)
    assert fake.sockets == set()
