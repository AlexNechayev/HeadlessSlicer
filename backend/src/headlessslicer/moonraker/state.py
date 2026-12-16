"""Typed printer state: merges Moonraker status snapshots and diffs into one model.

:class:`PrinterStateTracker` consumes the events of
:class:`~headlessslicer.moonraker.websocket.MoonrakerWebSocket` and keeps the merged
values of the subscribed objects (``print_stats``, ``display_status``, ``virtual_sdcard``,
``extruder``, ``heater_bed``, ``webhooks``). :attr:`PrinterStateTracker.status` returns a
typed :class:`PrinterStatus` with one derived :class:`PrinterState`.

:func:`derive_state` is also usable on its own, e.g. on an HTTP ``query_objects`` result
for the busy re-check right before a print starts (PRD F9).
"""

from collections.abc import Mapping
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from headlessslicer.moonraker.websocket import (
    Connected,
    Disconnected,
    KlippyStateChanged,
    MoonrakerEvent,
    StatusSnapshot,
    StatusUpdate,
)

__all__ = [
    "DEFAULT_SUBSCRIPTION",
    "DisplayStatus",
    "Heater",
    "PrintStats",
    "PrintStatsInfo",
    "PrinterState",
    "PrinterStateTracker",
    "PrinterStatus",
    "VirtualSdcard",
    "Webhooks",
    "derive_state",
]

_HEATER_FIELDS = ["temperature", "target", "power"]

DEFAULT_SUBSCRIPTION: dict[str, list[str] | None] = {
    "print_stats": None,
    "display_status": None,
    "virtual_sdcard": None,
    "extruder": _HEATER_FIELDS,
    "heater_bed": _HEATER_FIELDS,
    "webhooks": None,
}
"""The objects the status service subscribes to (PRD §9); ``None`` = all fields."""


class PrinterState(StrEnum):
    """The single state the app shows and gates printing on."""

    OFFLINE = "offline"
    """Moonraker unreachable, or Moonraker up but Klipper not connected to it."""
    STARTUP = "startup"
    """Klipper starting, or connected but no status snapshot received yet."""
    READY_IDLE = "ready_idle"
    PRINTING = "printing"
    PAUSED = "paused"
    COMPLETE = "complete"
    CANCELLED = "cancelled"
    ERROR = "error"
    """Klipper in error (e.g. config error) or the last print ended in error."""
    SHUTDOWN = "shutdown"


class _Obj(BaseModel):
    model_config = ConfigDict(extra="ignore")


class PrintStatsInfo(_Obj):
    total_layer: int | None = None
    current_layer: int | None = None


class PrintStats(_Obj):
    state: str = "standby"
    """``standby``, ``printing``, ``paused``, ``complete``, ``cancelled`` or ``error``."""
    filename: str = ""
    message: str = ""
    print_duration: float = 0.0
    total_duration: float = 0.0
    filament_used: float = 0.0
    info: PrintStatsInfo = Field(default_factory=PrintStatsInfo)


class DisplayStatus(_Obj):
    progress: float = 0.0
    message: str | None = None


class VirtualSdcard(_Obj):
    progress: float = 0.0
    is_active: bool = False
    file_path: str | None = None
    file_position: int = 0
    file_size: int = 0


class Heater(_Obj):
    temperature: float = 0.0
    target: float = 0.0
    power: float = 0.0


class Webhooks(_Obj):
    state: str = "startup"
    """Klippy state: ``startup``, ``ready``, ``shutdown`` or ``error``."""
    state_message: str = ""


class PrinterStatus(BaseModel):
    """Everything the Printer tab shows (PRD F10)."""

    state: PrinterState
    message: str | None = None
    """Klipper's message in error/shutdown/startup, or the print error message."""
    connected: bool
    """The WebSocket to Moonraker is up."""
    klippy_state: str | None = None
    print_stats: PrintStats = Field(default_factory=PrintStats)
    display_status: DisplayStatus = Field(default_factory=DisplayStatus)
    virtual_sdcard: VirtualSdcard = Field(default_factory=VirtualSdcard)
    extruder: Heater = Field(default_factory=Heater)
    heater_bed: Heater = Field(default_factory=Heater)
    webhooks: Webhooks = Field(default_factory=Webhooks)


_PRINT_STATES = {
    "printing": PrinterState.PRINTING,
    "paused": PrinterState.PAUSED,
    "complete": PrinterState.COMPLETE,
    "cancelled": PrinterState.CANCELLED,
    "error": PrinterState.ERROR,
    "standby": PrinterState.READY_IDLE,
}
_KLIPPY_STATES = {
    "startup": PrinterState.STARTUP,
    "shutdown": PrinterState.SHUTDOWN,
    "error": PrinterState.ERROR,
    "disconnected": PrinterState.OFFLINE,
}


def derive_state(
    objects: Mapping[str, Mapping[str, Any]],
    *,
    connected: bool = True,
    klippy_state: str | None = None,
) -> tuple[PrinterState, str | None]:
    """Derive ``(state, message)`` from printer object values.

    Precedence: no connection > Klippy state (a non-ready ``klippy_state`` from Moonraker,
    else ``webhooks.state``) > ``print_stats.state``. Without ``print_stats`` (no snapshot
    yet) a ready printer is reported as ``startup``.
    """
    if not connected:
        return PrinterState.OFFLINE, None
    webhooks = objects.get("webhooks", {})
    klippy_message = webhooks.get("state_message") or None
    if klippy_state == "disconnected":
        return PrinterState.OFFLINE, "Klipper is not connected to Moonraker"
    if klippy_state in (None, "ready"):
        klippy = webhooks.get("state") or klippy_state
    else:
        klippy = klippy_state
    if klippy in _KLIPPY_STATES:
        return _KLIPPY_STATES[klippy], klippy_message
    print_stats = objects.get("print_stats")
    if not print_stats or "state" not in print_stats:
        return PrinterState.STARTUP, None  # no snapshot yet
    state = _PRINT_STATES.get(print_stats["state"], PrinterState.READY_IDLE)
    message = (print_stats.get("message") or None) if state is PrinterState.ERROR else None
    return state, message


class PrinterStateTracker:
    """Merged printer objects plus connection and Klippy state.

    Feed it every WebSocket event (:meth:`handle`) or drive it directly with
    :meth:`apply_snapshot` / :meth:`apply_update`.
    """

    def __init__(self) -> None:
        self.connected = False
        self.klippy_state: str | None = None
        self.objects: dict[str, dict[str, Any]] = {}

    def handle(self, event: MoonrakerEvent) -> bool:
        """Apply a WebSocket event. Returns True when the status may have changed."""
        match event:
            case Connected():
                self.connected = True
            case Disconnected():
                self.connected = False
                self.klippy_state = None
            case KlippyStateChanged(state=state):
                self.klippy_state = state
                if state != "ready" and "webhooks" in self.objects:
                    # Klipper won't send a webhooks diff once it is disconnected.
                    self.objects["webhooks"]["state"] = (
                        "startup" if state == "disconnected" else state
                    )
            case StatusSnapshot(status=status):
                self.apply_snapshot(status)
            case StatusUpdate(status=status):
                self.apply_update(status)
            case _:
                return False
        return True

    def apply_snapshot(self, status: Mapping[str, Mapping[str, Any]]) -> None:
        """Replace all objects with a full snapshot (subscribe or query result)."""
        self.objects = {name: dict(fields) for name, fields in status.items()}

    def apply_update(self, status: Mapping[str, Mapping[str, Any]]) -> None:
        """Merge a ``notify_status_update`` diff. Klipper sends changed fields in full, so
        a per-object shallow update is exact."""
        for name, fields in status.items():
            self.objects.setdefault(name, {}).update(fields)

    @property
    def state(self) -> PrinterState:
        return self.status.state

    @property
    def status(self) -> PrinterStatus:
        state, message = derive_state(
            self.objects, connected=self.connected, klippy_state=self.klippy_state
        )
        typed = {name: self.objects[name] for name in DEFAULT_SUBSCRIPTION if name in self.objects}
        return PrinterStatus(
            state=state,
            message=message,
            connected=self.connected,
            klippy_state=self.klippy_state,
            **typed,
        )
