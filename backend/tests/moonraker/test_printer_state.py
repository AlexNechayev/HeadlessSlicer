from typing import Any

import pytest

from headlessslicer.moonraker import (
    Connected,
    Disconnected,
    KlippyStateChanged,
    PrinterState,
    PrinterStateTracker,
    StatusSnapshot,
    StatusUpdate,
    derive_state,
)


def objects(klippy: str = "ready", print_state: str | None = "standby", **extra: Any) -> dict:
    result: dict[str, dict[str, Any]] = {
        "webhooks": {"state": klippy, "state_message": f"klippy {klippy}"}
    }
    if print_state is not None:
        result["print_stats"] = {"state": print_state, "message": "", **extra}
    return result


@pytest.mark.parametrize(
    ("print_state", "expected"),
    [
        ("standby", PrinterState.READY_IDLE),
        ("printing", PrinterState.PRINTING),
        ("paused", PrinterState.PAUSED),
        ("complete", PrinterState.COMPLETE),
        ("cancelled", PrinterState.CANCELLED),
        ("error", PrinterState.ERROR),
    ],
)
def test_print_stats_states(print_state: str, expected: PrinterState) -> None:
    assert derive_state(objects(print_state=print_state), klippy_state="ready")[0] is expected


@pytest.mark.parametrize(
    ("klippy", "expected"),
    [
        ("startup", PrinterState.STARTUP),
        ("shutdown", PrinterState.SHUTDOWN),
        ("error", PrinterState.ERROR),
    ],
)
def test_klippy_states_override_print_stats(klippy: str, expected: PrinterState) -> None:
    state, message = derive_state(objects(klippy, "printing"))

    assert state is expected
    assert message == f"klippy {klippy}"


def test_offline_when_not_connected() -> None:
    assert derive_state(objects(print_state="printing"), connected=False) == (
        PrinterState.OFFLINE,
        None,
    )


def test_offline_when_klippy_disconnected() -> None:
    state, message = derive_state(objects(print_state="printing"), klippy_state="disconnected")

    assert state is PrinterState.OFFLINE
    assert message is not None


def test_moonraker_klippy_state_wins_over_stale_webhooks() -> None:
    assert derive_state(objects("ready"), klippy_state="shutdown")[0] is PrinterState.SHUTDOWN


def test_startup_until_first_snapshot() -> None:
    assert derive_state({}, klippy_state="ready")[0] is PrinterState.STARTUP


def test_print_error_message() -> None:
    state, message = derive_state(objects(print_state="error", message="Move out of range"))

    assert state is PrinterState.ERROR
    assert message == "Move out of range"


def test_http_query_result_without_webhooks() -> None:
    assert derive_state({"print_stats": {"state": "printing"}})[0] is PrinterState.PRINTING


def test_tracker_lifecycle() -> None:
    tracker = PrinterStateTracker()
    assert tracker.state is PrinterState.OFFLINE

    assert tracker.handle(Connected(connection_id=1))
    tracker.handle(KlippyStateChanged("ready"))
    assert tracker.state is PrinterState.STARTUP  # no snapshot yet

    tracker.handle(
        StatusSnapshot(
            {
                **objects(),
                "extruder": {"temperature": 20.0, "target": 0.0},
                "display_status": {"progress": 0.0},
            }
        )
    )
    assert tracker.state is PrinterState.READY_IDLE

    tracker.handle(StatusUpdate({"print_stats": {"state": "printing", "filename": "a.gcode"}}))
    tracker.handle(StatusUpdate({"display_status": {"progress": 0.42}}))
    tracker.handle(StatusUpdate({"print_stats": {"info": {"current_layer": 3, "total_layer": 9}}}))
    status = tracker.status
    assert status.state is PrinterState.PRINTING
    assert status.print_stats.filename == "a.gcode"
    assert status.print_stats.info.current_layer == 3
    assert status.display_status.progress == 0.42
    assert status.extruder.temperature == 20.0

    tracker.handle(KlippyStateChanged("shutdown"))
    assert tracker.state is PrinterState.SHUTDOWN

    tracker.handle(Disconnected("connection closed"))
    assert tracker.status.state is PrinterState.OFFLINE
    assert tracker.status.connected is False

    # A new snapshot after reconnect replaces the old values.
    tracker.handle(Connected(connection_id=2))
    tracker.handle(KlippyStateChanged("ready"))
    tracker.handle(StatusSnapshot(objects(print_state="complete")))
    assert tracker.state is PrinterState.COMPLETE
    assert tracker.status.extruder.temperature == 0.0


def test_status_serialises_for_the_event_bus() -> None:
    tracker = PrinterStateTracker()
    tracker.handle(Connected(connection_id=1))
    tracker.handle(StatusSnapshot(objects(print_state="paused")))

    payload = tracker.status.model_dump(mode="json")

    assert payload["state"] == "paused"
    assert payload["connected"] is True
