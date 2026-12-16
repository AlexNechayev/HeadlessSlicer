"""Moonraker client: typed HTTP API, WebSocket JSON-RPC with live status, printer state.

- :class:`MoonrakerClient`: REST calls (info, objects, files, print start, history,
  Spoolman). Build it from settings with :func:`client_from_settings`.
- :class:`MoonrakerWebSocket`: persistent JSON-RPC connection with auto-reconnect and
  automatic resubscribe; events via :meth:`~MoonrakerWebSocket.events` or listeners.
- :class:`PrinterStateTracker`: merges snapshots and diffs into a typed
  :class:`PrinterStatus` with one derived :class:`PrinterState`.
"""

from headlessslicer.config import Settings
from headlessslicer.moonraker.errors import (
    KlippyNotReadyError,
    MoonrakerAPIError,
    MoonrakerError,
    MoonrakerTimeoutError,
    MoonrakerUnreachableError,
    SpoolmanError,
)
from headlessslicer.moonraker.http import MoonrakerClient
from headlessslicer.moonraker.models import (
    FileEntry,
    FileItem,
    FileMetadata,
    HistoryJob,
    HistoryList,
    ObjectsQueryResult,
    PrinterInfo,
    ServerInfo,
    SpoolmanFilament,
    SpoolmanSpool,
    SpoolmanVendor,
    Thumbnail,
    UploadResult,
)
from headlessslicer.moonraker.state import (
    DEFAULT_SUBSCRIPTION,
    PrinterState,
    PrinterStateTracker,
    PrinterStatus,
    derive_state,
)
from headlessslicer.moonraker.websocket import (
    Connected,
    Disconnected,
    EventStream,
    KlippyStateChanged,
    MoonrakerEvent,
    MoonrakerWebSocket,
    Notification,
    StatusSnapshot,
    StatusUpdate,
)


def client_from_settings(settings: Settings) -> MoonrakerClient:
    """An HTTP client for ``HS_MOONRAKER_URL`` / ``HS_MOONRAKER_API_KEY``."""
    if settings.moonraker_url is None:
        raise ValueError("HS_MOONRAKER_URL is not set")
    return MoonrakerClient(str(settings.moonraker_url), api_key=settings.moonraker_api_key)


def websocket_from_settings(settings: Settings, **kwargs: object) -> MoonrakerWebSocket:
    """A WebSocket client subscribed to :data:`DEFAULT_SUBSCRIPTION` (override with
    ``objects=``); other keyword arguments go to :class:`MoonrakerWebSocket`."""
    if settings.moonraker_url is None:
        raise ValueError("HS_MOONRAKER_URL is not set")
    kwargs.setdefault("objects", DEFAULT_SUBSCRIPTION)
    return MoonrakerWebSocket(
        str(settings.moonraker_url),
        api_key=settings.moonraker_api_key,
        **kwargs,  # type: ignore[arg-type]
    )


__all__ = [
    "DEFAULT_SUBSCRIPTION",
    "Connected",
    "Disconnected",
    "EventStream",
    "FileEntry",
    "FileItem",
    "FileMetadata",
    "HistoryJob",
    "HistoryList",
    "KlippyNotReadyError",
    "KlippyStateChanged",
    "MoonrakerAPIError",
    "MoonrakerClient",
    "MoonrakerError",
    "MoonrakerEvent",
    "MoonrakerTimeoutError",
    "MoonrakerUnreachableError",
    "MoonrakerWebSocket",
    "Notification",
    "ObjectsQueryResult",
    "PrinterInfo",
    "PrinterState",
    "PrinterStateTracker",
    "PrinterStatus",
    "ServerInfo",
    "SpoolmanError",
    "SpoolmanFilament",
    "SpoolmanSpool",
    "SpoolmanVendor",
    "StatusSnapshot",
    "StatusUpdate",
    "Thumbnail",
    "UploadResult",
    "client_from_settings",
    "derive_state",
    "websocket_from_settings",
]
