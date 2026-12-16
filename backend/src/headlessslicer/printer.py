"""Live printer status: the flat snapshot served by ``GET /api/printer`` and pushed as
``printer.status`` events.

:func:`start_printer_status` wires the Moonraker WebSocket and
:class:`~headlessslicer.moonraker.PrinterStateTracker` into the app; every change is
published on the :class:`~headlessslicer.events.EventBus` as a :class:`PrinterSnapshot`.
"""

from pydantic import BaseModel

from headlessslicer.config import Settings
from headlessslicer.events import EventBus
from headlessslicer.moonraker import (
    MoonrakerEvent,
    MoonrakerWebSocket,
    PrinterState,
    PrinterStateTracker,
    PrinterStatus,
    websocket_from_settings,
)

EVENT_TYPE = "printer.status"
NOT_CONFIGURED = "Moonraker not configured"


class Temperature(BaseModel):
    actual: float
    target: float


class PrinterSnapshot(BaseModel):
    """What the Printer tab shows. Progress is a 0..1 fraction; times are seconds."""

    state: PrinterState
    connected: bool
    """The WebSocket to Moonraker is up."""
    message: str | None = None
    """Klipper's message in error/shutdown, or why the printer is offline."""
    file_name: str | None = None
    progress: float | None = None
    elapsed_s: float | None = None
    eta_s: float | None = None
    """Estimated seconds left while printing (extrapolated from progress)."""
    current_layer: int | None = None
    total_layer: int | None = None
    hotend: Temperature
    bed: Temperature


def snapshot_from_status(status: PrinterStatus) -> PrinterSnapshot:
    stats = status.print_stats
    active = status.state in (PrinterState.PRINTING, PrinterState.PAUSED)
    has_job = active or status.state is PrinterState.COMPLETE
    progress = status.display_status.progress or status.virtual_sdcard.progress
    elapsed = stats.print_duration if has_job else None
    eta = None
    if active and elapsed and progress > 0:
        eta = max(elapsed / progress - elapsed, 0.0)
    return PrinterSnapshot(
        state=status.state,
        connected=status.connected,
        message=status.message,
        file_name=stats.filename or None,
        progress=progress if has_job else None,
        elapsed_s=elapsed,
        eta_s=eta,
        current_layer=stats.info.current_layer if active else None,
        total_layer=stats.info.total_layer if active else None,
        hotend=Temperature(actual=status.extruder.temperature, target=status.extruder.target),
        bed=Temperature(actual=status.heater_bed.temperature, target=status.heater_bed.target),
    )


def current_snapshot(tracker: PrinterStateTracker | None) -> PrinterSnapshot:
    """The snapshot for ``tracker``; offline with a reason when Moonraker is not configured."""
    if tracker is None:
        status = PrinterStatus(state=PrinterState.OFFLINE, connected=False, message=NOT_CONFIGURED)
    else:
        status = tracker.status
        if status.state is PrinterState.OFFLINE and not status.message:
            status.message = "Moonraker unreachable" if not status.connected else None
    return snapshot_from_status(status)


def start_printer_status(
    settings: Settings, bus: EventBus
) -> tuple[MoonrakerWebSocket, PrinterStateTracker] | None:
    """Create (but do not start) the WebSocket and tracker; None when not configured."""
    if settings.moonraker_url is None:
        return None
    ws = websocket_from_settings(settings)
    tracker = PrinterStateTracker()
    last: PrinterSnapshot | None = None

    def on_event(event: MoonrakerEvent) -> None:
        nonlocal last
        if tracker.handle(event):
            snapshot = current_snapshot(tracker)
            if snapshot != last:
                last = snapshot
                bus.publish(EVENT_TYPE, snapshot)

    ws.add_listener(on_event)
    return ws, tracker
