"""Safe print start (PRD F9): checklist, busy checks, upload, re-check, separate start call.

Order: upload the G-code to ``gcodes/headlessslicer/`` (never starting it), re-check the
printer over HTTP right before the start call, then start. A failed or aborted start leaves
the uploaded file on the printer, which is harmless.
"""

import re
import unicodedata
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from headlessslicer.moonraker import (
    DEFAULT_SUBSCRIPTION,
    MoonrakerClient,
    MoonrakerError,
    MoonrakerUnreachableError,
    PrinterState,
    PrinterStatus,
)
from headlessslicer.moonraker.state import derive_state
from headlessslicer.printer import PrinterSnapshot, snapshot_from_status

UPLOAD_DIR = "headlessslicer"
PART_MAX = 40
IDLE_STATES = (PrinterState.READY_IDLE, PrinterState.COMPLETE, PrinterState.CANCELLED)

_UNSAFE = re.compile(r"[^A-Za-z0-9]+")


class PrintFailure(Exception):
    """A refusal with an API error code; ``printer`` carries the status for busy/offline."""

    def __init__(
        self,
        code: str,
        message: str,
        status: int,
        *,
        printer: PrinterSnapshot | None = None,
        filename: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status
        self.printer, self.filename = printer, filename


class PrintStarted(BaseModel):
    started: bool = True
    filename: str
    """Path under the printer's ``gcodes`` root, e.g. ``headlessslicer/cube_fast_pla_....gcode``."""


def sanitize_part(value: str | None, fallback: str) -> str:
    """ASCII-only, no separators or spaces, at most :data:`PART_MAX` characters."""
    text = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    text = _UNSAFE.sub("-", text).strip("-")[:PART_MAX].strip("-")
    return text or fallback


def gcode_name(model: str | None, quality: str | None, filament: str | None, now: datetime) -> str:
    parts = [
        sanitize_part(model, "model"),
        sanitize_part(quality, "quality"),
        sanitize_part(filament, "filament"),
        now.strftime("%Y%m%d-%H%M"),
    ]
    return "_".join(parts) + ".gcode"


def _duration(seconds: float | None) -> str:
    hours, minutes = divmod(int(seconds or 0) // 60, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m"


def check_state(snapshot: PrinterSnapshot) -> None:
    """Raise :class:`PrintFailure` unless the printer can take a new print."""
    state = snapshot.state
    if state in IDLE_STATES:
        return
    if state in (PrinterState.PRINTING, PrinterState.PAUSED):
        pct = f" · {round((snapshot.progress or 0) * 100)}%"
        eta = f" · ETA {_duration(snapshot.eta_s)}" if snapshot.eta_s is not None else ""
        raise PrintFailure(
            "printer_busy", f"Printer busy ({state.value}{pct}{eta})", 409, printer=snapshot
        )
    if state in (PrinterState.ERROR, PrinterState.SHUTDOWN):
        detail = f": {snapshot.message}" if snapshot.message else ""
        raise PrintFailure(
            "printer_error", f"Printer is in {state.value}{detail}", 409, printer=snapshot
        )
    if state is PrinterState.STARTUP:
        raise PrintFailure("printer_busy", "Printer is still starting up", 409, printer=snapshot)
    raise PrintFailure(
        "printer_offline", snapshot.message or "Printer is offline", 503, printer=snapshot
    )


def require_checklist(confirmed: dict[str, bool]) -> None:
    """Raise ``checklist_incomplete`` (422) unless every checklist item is confirmed."""
    missing = [k for k, v in confirmed.items() if not v]
    if missing:
        raise PrintFailure(
            "checklist_incomplete",
            f"Confirm every checklist item before printing (missing: {', '.join(missing)}).",
            422,
        )


def _message(exc: Exception) -> str:
    return getattr(exc, "message", None) or str(exc)


async def query_snapshot(client: MoonrakerClient) -> PrinterSnapshot:
    """The printer's state right now, straight from Moonraker over HTTP."""
    try:
        result = await client.query_objects(dict.fromkeys(DEFAULT_SUBSCRIPTION))
    except MoonrakerUnreachableError as exc:
        raise PrintFailure("printer_offline", "Moonraker is unreachable", 503) from exc
    except MoonrakerError as exc:
        raise PrintFailure(
            "printer_offline", f"Printer not available: {_message(exc)}", 503
        ) from exc
    objects: dict[str, Any] = dict(result.status)
    state, message = derive_state(objects, connected=True)
    typed = {k: v for k, v in objects.items() if k in DEFAULT_SUBSCRIPTION}
    return snapshot_from_status(
        PrinterStatus(state=state, message=message, connected=True, **typed)
    )


async def unique_name(client: MoonrakerClient, name: str, taken: set[str]) -> str:
    """``name``, suffixed ``-2``, ``-3`` ... if it exists on the printer or was used by this
    process (best effort: a failing file listing is ignored)."""
    try:
        existing = {entry.path for entry in await client.list_files()}
    except MoonrakerError:
        existing = set()
    stem = name.removesuffix(".gcode")
    candidate, n = name, 1
    while f"{UPLOAD_DIR}/{candidate}" in existing | taken:
        n += 1
        candidate = f"{stem}-{n}.gcode"
    return candidate


async def upload_and_start(
    client: MoonrakerClient, content: bytes, name: str, taken: set[str]
) -> PrintStarted:
    name = await unique_name(client, name, taken)
    path = f"{UPLOAD_DIR}/{name}"
    taken.add(path)
    try:
        await client.upload_file(name, content, path=UPLOAD_DIR)
    except MoonrakerUnreachableError as exc:
        raise PrintFailure("printer_offline", "Moonraker is unreachable", 503) from exc
    except MoonrakerError as exc:
        raise PrintFailure("upload_failed", _message(exc), 502) from exc
    return await start_existing(client, path)


async def start_existing(client: MoonrakerClient, path: str) -> PrintStarted:
    """Re-check the printer over HTTP, then start the file already on it (``path`` is under
    the ``gcodes`` root)."""
    # The printer may have changed since the caller's last check.
    check_state(await query_snapshot(client))
    try:
        await client.start_print(path)
    except MoonrakerUnreachableError as exc:
        raise PrintFailure(
            "printer_offline",
            f"Moonraker is unreachable; the file remains on the printer as {path}",
            503,
            filename=path,
        ) from exc
    except MoonrakerError as exc:
        raise PrintFailure(
            "start_failed",
            f"{_message(exc)} (the file remains on the printer as {path})",
            502,
            filename=path,
        ) from exc
    return PrintStarted(filename=path)
