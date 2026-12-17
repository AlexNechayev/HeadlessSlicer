"""``PrintEventNotifier``: push a notification when a print ends or needs attention.

It subscribes to ``printer.status`` events on the :class:`~headlessslicer.events.EventBus`
(which survives ``PrinterConnection`` reconnects, unlike the tracker) and watches for
state transitions:

* printing/paused -> complete: "Print complete"
* printing/paused -> error/shutdown: "Print failed" with Klipper's message
* printing/paused -> cancelled: "Print cancelled"
* printing -> paused: "Print paused"

Noise control:

* ``offline`` / ``startup`` snapshots are ignored, so the "previous" state is always the last
  stable one and reconnect blips cause no transitions.
* The first stable snapshot after startup is only a baseline (no notification), except for
  the restart catch-up below.
* Identical notifications (same kind and job) within ``debounce_s`` are dropped.
* The job being printed and the last notified key persist in the settings table, so a restart
  never repeats a notification, yet a print that ended while the backend was down is notified
  once on the next start.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from typing import Any, Protocol

from headlessslicer.events import EventBus
from headlessslicer.moonraker import PrinterState
from headlessslicer.printer import EVENT_TYPE, PrinterSnapshot
from headlessslicer.push.service import PushService

log = logging.getLogger(__name__)

SETTINGS_KEY = "push.print_notifier"
DEEP_LINK = "/#/printer"
DEBOUNCE_S = 60.0

_ACTIVE = {PrinterState.PRINTING, PrinterState.PAUSED}
_IGNORED = {PrinterState.OFFLINE, PrinterState.STARTUP}
_ENDED_KINDS = {
    PrinterState.COMPLETE: "complete",
    PrinterState.ERROR: "error",
    PrinterState.SHUTDOWN: "error",
    PrinterState.CANCELLED: "cancelled",
}
_TITLES = {
    "complete": "Print complete",
    "error": "Print failed",
    "cancelled": "Print cancelled",
    "paused": "Print paused",
}


class KeyValueStore(Protocol):
    async def get(self, key: str, default: Any = None) -> Any: ...
    async def set(self, key: str, value: Any) -> None: ...


def model_name(file_name: str | None) -> str:
    """``headlessslicer/cube.gcode`` -> ``cube``."""
    name = (file_name or "").removeprefix("headlessslicer/")
    return name.removesuffix(".gcode") or "Print"


def format_duration(seconds: float | None) -> str | None:
    if not seconds or seconds < 1:
        return None
    minutes = int(seconds // 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} h {minutes} min"
    return f"{minutes} min" if minutes else f"{int(seconds)} s"


class PrintEventNotifier:
    def __init__(
        self,
        bus: EventBus,
        push: PushService,
        store: KeyValueStore,
        *,
        debounce_s: float = DEBOUNCE_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._bus = bus
        self._push = push
        self._store = store
        self._debounce_s = debounce_s
        self._clock = clock
        self._prev: PrinterState | None = None
        self._job: str | None = None  # file of the print in progress (or just ended)
        self._notified_key: str | None = None
        self._persisted: dict[str, Any] = {}
        self._recent: dict[str, float] = {}
        self._task: asyncio.Task[None] | None = None
        self._ready = asyncio.Event()

    async def start(self) -> None:
        """Load persisted state and subscribe; returns once subscribed."""
        saved = await self._store.get(SETTINGS_KEY, {}) or {}
        self._job = saved.get("job")
        self._notified_key = saved.get("notified")
        self._persisted = {"job": self._job, "notified": self._notified_key}
        self._task = asyncio.create_task(self._run(), name="print-event-notifier")
        await self._ready.wait()

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _run(self) -> None:
        async with self._bus.subscribe() as sub:
            self._ready.set()
            async for event in sub:
                if event.type != EVENT_TYPE:
                    continue
                try:
                    snap = PrinterSnapshot.model_validate(event.data)
                except ValueError:
                    log.debug("ignoring malformed printer.status event")
                    continue
                try:
                    await self.handle(snap)
                except Exception:
                    log.exception("print notifier failed")

    async def handle(self, snap: PrinterSnapshot) -> None:
        state = snap.state
        if state in _IGNORED:
            return
        prev, self._prev = self._prev, state
        if state in _ACTIVE:
            if snap.file_name and snap.file_name != self._job:
                self._job = snap.file_name
                await self._persist()
            if prev is PrinterState.PRINTING and state is PrinterState.PAUSED:
                await self._notify("paused", snap)
            return
        if prev is None and self._job is not None:
            # Baseline after a restart: a print we saw running has ended meanwhile.
            prev = PrinterState.PRINTING
        if prev in _ACTIVE and state in _ENDED_KINDS:
            await self._notify(_ENDED_KINDS[state], snap)
            self._job = None
            await self._persist()
        elif state is PrinterState.READY_IDLE:
            self._job = None
            await self._persist()

    async def _notify(self, kind: str, snap: PrinterSnapshot) -> None:
        file = snap.file_name or self._job
        job_key = f"{file}:{int(snap.elapsed_s or 0)}" if kind != "paused" else str(file)
        key = f"{kind}:{job_key}"
        now = self._clock()
        if key == self._notified_key or now - self._recent.get(key, -1e9) < self._debounce_s:
            log.info("duplicate print notification suppressed", extra={"key": key})
            return
        self._recent[key] = now
        if kind != "paused":
            self._notified_key = key
        name = model_name(file)
        parts = [name]
        if kind == "error" and snap.message:
            parts.append(snap.message)
        elif (duration := format_duration(snap.elapsed_s)) and kind != "paused":
            parts.append(f"took {duration}" if kind == "complete" else f"after {duration}")
        await self._persist()
        await self._push.notify(
            _TITLES[kind],
            " - ".join(parts),
            url=DEEP_LINK,
            tag=f"print-{file}",
            data={"file": file, "state": snap.state.value},
            kind=kind,
        )

    async def _persist(self) -> None:
        value = {"job": self._job, "notified": self._notified_key}
        if value != self._persisted:
            self._persisted = value
            await self._store.set(SETTINGS_KEY, value)
