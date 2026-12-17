import asyncio
from typing import Any

import pytest

from headlessslicer.events import EventBus
from headlessslicer.moonraker import PrinterState as S
from headlessslicer.printer import EVENT_TYPE, PrinterSnapshot, Temperature
from headlessslicer.push.notifier import SETTINGS_KEY, PrintEventNotifier, model_name

pytestmark = pytest.mark.anyio

FILE = "headlessslicer/cube.gcode"


class FakePush:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def notify(self, title: str, body: str, **kw: Any) -> list[Any]:
        self.sent.append({"title": title, "body": body, **kw})
        return []


class MemStore:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    async def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    async def set(self, key: str, value: Any) -> None:
        self.data[key] = value


def snap(state: S, file: str | None = FILE, elapsed: float | None = 3720, **kw: Any):
    return PrinterSnapshot(
        state=state,
        connected=state is not S.OFFLINE,
        file_name=file,
        elapsed_s=elapsed,
        hotend=Temperature(actual=0, target=0),
        bed=Temperature(actual=0, target=0),
        **kw,
    )


class Clock:
    t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def push() -> FakePush:
    return FakePush()


@pytest.fixture
def store() -> MemStore:
    return MemStore()


@pytest.fixture
def clock() -> Clock:
    return Clock()


def make(push: FakePush, store: MemStore, clock: Clock) -> PrintEventNotifier:
    return PrintEventNotifier(EventBus(), push, store, clock=clock)  # type: ignore[arg-type]


async def feed(n: PrintEventNotifier, *snaps: PrinterSnapshot) -> None:
    for s in snaps:
        await n.handle(s)


def test_model_name() -> None:
    assert model_name(FILE) == "cube"
    assert model_name("other/x.gcode") == "other/x"
    assert model_name(None) == "Print"


async def test_complete(push: FakePush, store: MemStore, clock: Clock) -> None:
    n = make(push, store, clock)
    await feed(n, snap(S.READY_IDLE, None), snap(S.PRINTING), snap(S.COMPLETE))
    [msg] = push.sent
    assert msg["title"] == "Print complete"
    assert msg["kind"] == "complete"
    assert msg["body"] == "cube - took 1 h 2 min"
    assert msg["url"] == "/#/printer"
    assert msg["tag"] == f"print-{FILE}"


async def test_error_includes_klipper_message(
    push: FakePush, store: MemStore, clock: Clock
) -> None:
    n = make(push, store, clock)
    await feed(n, snap(S.PRINTING), snap(S.ERROR, message="Heater extruder not heating"))
    assert push.sent[0]["title"] == "Print failed"
    assert push.sent[0]["kind"] == "error"
    assert "Heater extruder not heating" in push.sent[0]["body"]


async def test_shutdown_from_paused(push: FakePush, store: MemStore, clock: Clock) -> None:
    n = make(push, store, clock)
    await feed(n, snap(S.PAUSED), snap(S.SHUTDOWN, message="MCU lost"))
    assert [m["kind"] for m in push.sent] == ["error"]


async def test_cancelled_and_paused(push: FakePush, store: MemStore, clock: Clock) -> None:
    n = make(push, store, clock)
    await feed(n, snap(S.PRINTING), snap(S.PAUSED), snap(S.CANCELLED))
    assert [m["kind"] for m in push.sent] == ["paused", "cancelled"]
    assert push.sent[0]["title"] == "Print paused"


async def test_baseline_on_startup_is_silent(push: FakePush, store: MemStore, clock: Clock) -> None:
    n = make(push, store, clock)
    await feed(n, snap(S.COMPLETE), snap(S.COMPLETE), snap(S.READY_IDLE, None))
    assert push.sent == []
    n2 = make(push, store, clock)
    await feed(n2, snap(S.ERROR, message="x"))
    assert push.sent == []


async def test_offline_and_startup_are_ignored(
    push: FakePush, store: MemStore, clock: Clock
) -> None:
    n = make(push, store, clock)
    await feed(n, snap(S.OFFLINE, None), snap(S.STARTUP, None), snap(S.COMPLETE))
    assert push.sent == []
    # A reconnect blip during a print is not a transition.
    await feed(n, snap(S.PRINTING), snap(S.OFFLINE), snap(S.STARTUP), snap(S.PRINTING))
    assert push.sent == []
    await feed(n, snap(S.OFFLINE), snap(S.COMPLETE))
    assert [m["kind"] for m in push.sent] == ["complete"]


async def test_flapping_pause_is_debounced(push: FakePush, store: MemStore, clock: Clock) -> None:
    n = make(push, store, clock)
    await feed(n, snap(S.PRINTING), snap(S.PAUSED), snap(S.PRINTING), snap(S.PAUSED))
    assert len(push.sent) == 1
    clock.t += 120
    await feed(n, snap(S.PRINTING), snap(S.PAUSED))
    assert len(push.sent) == 2


async def test_duplicate_end_suppressed(push: FakePush, store: MemStore, clock: Clock) -> None:
    n = make(push, store, clock)
    await feed(n, snap(S.PRINTING), snap(S.COMPLETE), snap(S.PRINTING), snap(S.COMPLETE))
    assert len(push.sent) == 1


async def test_restart_does_not_renotify(push: FakePush, store: MemStore, clock: Clock) -> None:
    n = make(push, store, clock)
    await n.start()
    await feed(n, snap(S.PRINTING), snap(S.COMPLETE))
    await n.close()
    assert len(push.sent) == 1
    n2 = make(push, store, clock)
    await n2.start()
    await feed(n2, snap(S.COMPLETE))
    await n2.close()
    assert len(push.sent) == 1


async def test_restart_catches_up_print_that_ended_while_down(
    push: FakePush, store: MemStore, clock: Clock
) -> None:
    n = make(push, store, clock)
    await n.start()
    await feed(n, snap(S.PRINTING))
    await n.close()
    assert store.data[SETTINGS_KEY]["job"] == FILE
    n2 = make(push, store, clock)
    await n2.start()
    await feed(n2, snap(S.COMPLETE))
    await n2.close()
    assert [m["kind"] for m in push.sent] == ["complete"]
    # ...and only once, even across another restart.
    n3 = make(push, store, clock)
    await n3.start()
    await feed(n3, snap(S.COMPLETE))
    await n3.close()
    assert len(push.sent) == 1


async def test_consumes_bus_events(push: FakePush, store: MemStore, clock: Clock) -> None:
    bus = EventBus()
    n = PrintEventNotifier(bus, push, store, clock=clock)  # type: ignore[arg-type]
    await n.start()
    bus.publish(EVENT_TYPE, snap(S.PRINTING))
    bus.publish("other.event", {"x": 1})
    bus.publish(EVENT_TYPE, snap(S.COMPLETE))
    await asyncio.sleep(0.05)
    await n.close()
    assert [m["kind"] for m in push.sent] == ["complete"]
