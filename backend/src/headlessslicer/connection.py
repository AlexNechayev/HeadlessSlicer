"""The printer connection: stored settings over the ``HS_MOONRAKER_*`` defaults, and the
live status service (WebSocket + tracker) that can be rebuilt without a restart."""

import logging

from pydantic import SecretStr

from headlessslicer.config import Settings
from headlessslicer.events import EventBus
from headlessslicer.moonraker import MoonrakerWebSocket, PrinterStateTracker
from headlessslicer.printer import EVENT_TYPE, current_snapshot, start_printer_status
from headlessslicer.settings_store import SettingsStore

log = logging.getLogger(__name__)

KEY_URL = "moonraker.url"
KEY_API_KEY = "moonraker.api_key"
KEY_MAINSAIL = "mainsail.url"
_KEYS = [KEY_URL, KEY_API_KEY, KEY_MAINSAIL]


async def effective_settings(base: Settings, store: SettingsStore) -> Settings:
    """``base`` (environment) with the stored connection values laid over it."""
    stored = await store.get_many(_KEYS)
    update: dict[str, object] = {}
    if stored.get(KEY_URL):
        update["moonraker_url"] = stored[KEY_URL]
    if stored.get(KEY_API_KEY):
        update["moonraker_api_key"] = SecretStr(stored[KEY_API_KEY])
    return base.model_copy(update=update) if update else base


class PrinterConnection:
    """Owns the Moonraker WebSocket and state tracker; :meth:`reconnect` swaps them."""

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self.ws: MoonrakerWebSocket | None = None
        self.tracker: PrinterStateTracker | None = None
        self.settings: Settings | None = None
        """The effective settings (env + stored) the live connection was built from."""

    async def connect(self, settings: Settings) -> None:
        """Start the status service for ``settings`` (nothing when no URL is set)."""
        self.settings = settings
        printer = start_printer_status(settings, self._bus)
        self.ws, self.tracker = printer or (None, None)
        if self.ws:
            await self.ws.start()

    async def close(self) -> None:
        ws, self.ws, self.tracker = self.ws, None, None
        if ws:
            await ws.close()

    async def reconnect(self, settings: Settings) -> None:
        """Tear down the current connection, connect with ``settings`` and publish the
        fresh snapshot so open clients drop the old printer's state."""
        await self.close()
        await self.connect(settings)
        self._bus.publish(EVENT_TYPE, current_snapshot(self.tracker))
        log.info("printer connection applied", extra={"configured": self.ws is not None})
