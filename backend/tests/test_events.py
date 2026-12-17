import time
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from headlessslicer import __version__
from headlessslicer.events import Event, EventBus


class Progress(BaseModel):
    job_id: str
    percent: int


@pytest.mark.anyio
async def test_bus_delivers_to_every_subscriber() -> None:
    bus = EventBus()
    async with bus.subscribe() as first, bus.subscribe() as second:
        sent = bus.publish("slice.progress", Progress(job_id="j1", percent=42))

        assert await first.get() == sent
        assert await second.get() == sent
        assert sent.data == {"job_id": "j1", "percent": 42}
    assert bus.subscriber_count == 0


@pytest.mark.anyio
async def test_slow_subscriber_drops_oldest_events() -> None:
    bus = EventBus(max_queue=2)
    async with bus.subscribe() as sub:
        for n in range(3):
            bus.publish("tick", {"n": n})
        bus.close()

        assert [event.data["n"] async for event in sub] == [1, 2]


@pytest.mark.anyio
async def test_close_ends_subscriptions() -> None:
    bus = EventBus()
    async with bus.subscribe() as sub:
        bus.close()
        bus.publish("ignored")

        assert [event async for event in sub] == []


def test_event_envelope_serialises_to_json() -> None:
    event = Event(type="printer.status", data={"state": "printing"})

    payload = event.model_dump(mode="json")

    assert set(payload) == {"type", "ts", "data"}
    assert payload["ts"].endswith("Z")


def _wait_for(condition: Callable[[], bool], timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.01)


def test_websocket_receives_published_events(app: FastAPI) -> None:
    with TestClient(app) as client:
        bus: EventBus = app.state.event_bus

        with client.websocket_connect("/api/ws") as ws:
            hello = ws.receive_json()
            assert hello["type"] == "hello"
            assert hello["data"] == {"version": __version__}
            assert ws.receive_json()["data"]["state"] == "offline"  # printer snapshot

            # The bus lives on the app's event loop, which the TestClient runs in a thread.
            client.portal.call(bus.publish, "printer.status", {"state": "printing"})
            event = Event.model_validate(ws.receive_json())

            assert event.type == "printer.status"
            assert event.data == {"state": "printing"}
            assert bus.subscriber_count == 2  # this client + the print notifier

        # Closing the socket unsubscribes the client.
        _wait_for(lambda: bus.subscriber_count == 1)
