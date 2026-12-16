"""Typed errors raised by the Moonraker HTTP and WebSocket clients.

Everything derives from :class:`MoonrakerError`, so callers that only need "it failed" can
catch that. The useful distinctions for the app are:

- :class:`MoonrakerUnreachableError`: no answer at all (connection refused, DNS, timeout,
  WebSocket not connected). The printer is "offline" (PRD §7).
- :class:`MoonrakerAPIError`: Moonraker answered with an error; ``message`` is Moonraker's
  own text, suitable for showing to the user ("upload failed: disk full").
- :class:`KlippyNotReadyError`: Moonraker is up but Klipper is not (disconnected, starting,
  shutdown). A subclass of :class:`MoonrakerAPIError`.
"""

import re
from typing import Any

__all__ = [
    "KlippyNotReadyError",
    "MoonrakerAPIError",
    "MoonrakerError",
    "MoonrakerTimeoutError",
    "MoonrakerUnreachableError",
    "SpoolmanError",
    "api_error",
]


class MoonrakerError(Exception):
    """Base class for every Moonraker client error."""


class MoonrakerUnreachableError(MoonrakerError):
    """Moonraker did not answer: connection refused, DNS failure, socket closed, ..."""


class MoonrakerTimeoutError(MoonrakerUnreachableError):
    """Moonraker did not answer within the timeout."""


class MoonrakerAPIError(MoonrakerError):
    """Moonraker answered with an error.

    ``status`` is the HTTP status (HTTP client) or the JSON-RPC error code (WebSocket
    client); Moonraker uses HTTP-like codes for both. ``message`` is Moonraker's message.
    """

    def __init__(self, status: int, message: str, *, method: str | None = None) -> None:
        self.status = status
        self.message = message
        self.method = method
        prefix = f"{method}: " if method else ""
        super().__init__(f"{prefix}{message} ({status})")


class KlippyNotReadyError(MoonrakerAPIError):
    """Moonraker is reachable but Klipper is not ready (disconnected, startup, shutdown)."""


class SpoolmanError(MoonrakerAPIError):
    """Moonraker's Spoolman proxy reported an error (Spoolman down, unknown spool, ...)."""


# Moonraker answers 503 when Klippy is not connected ("Klippy Host not connected"); requests
# that reach Klippy while it is not ready fail with messages like these instead.
_KLIPPY_NOT_READY = re.compile(
    r"klippy (host )?(not connected|disconnected|not ready)|printer is (not ready|shutdown)"
    r"|klipper (is )?(not ready|shutdown)",
    re.IGNORECASE,
)


def api_error(status: int, message: str, *, method: str | None = None) -> MoonrakerAPIError:
    """Build the most specific :class:`MoonrakerAPIError` for a status code and message."""
    if status == 503 or _KLIPPY_NOT_READY.search(message):
        return KlippyNotReadyError(status, message, method=method)
    return MoonrakerAPIError(status, message, method=method)


def error_message(payload: Any, default: str) -> tuple[int | None, str]:
    """Extract ``(code, message)`` from Moonraker's ``{"error": {...}}`` error shape."""
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        code = error.get("code")
        message = error.get("message")
        return (code if isinstance(code, int) else None), (str(message) if message else default)
    if isinstance(error, str) and error:
        return None, error
    return None, default
