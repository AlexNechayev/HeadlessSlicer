"""Read the active Spoolman spool via Moonraker, degrading gracefully.

The service never raises for Moonraker/Spoolman problems: they become ``configured`` /
``reachable`` flags with a short reason. Results are cached briefly; a change of the
reported state is published as a ``spool.active`` event. The Moonraker client is taken
from ``app.state.moonraker_client`` when present, otherwise a short-lived one is built
from settings per refresh (the 5 s cache keeps that cheap).
"""

import logging
import time
from typing import Any

from pydantic import BaseModel

from headlessslicer.config import Settings
from headlessslicer.events import EventBus
from headlessslicer.moonraker import (
    MoonrakerClient,
    MoonrakerError,
    SpoolmanSpool,
    client_from_settings,
)

log = logging.getLogger(__name__)

EVENT_TYPE = "spool.active"
CACHE_TTL_S = 5.0


class Spool(BaseModel):
    id: int
    filament_id: int | None = None
    filament_name: str | None = None
    vendor: str | None = None
    material: str | None = None
    color_hex: str | None = None
    remaining_weight: float | None = None
    """Grams left on the spool."""
    initial_weight: float | None = None
    """Filament net weight in grams."""
    diameter: float | None = None
    density: float | None = None


class SpoolSummary(BaseModel):
    id: int
    filament_id: int | None = None
    filament_name: str | None = None
    vendor: str | None = None
    material: str | None = None
    color_hex: str | None = None
    remaining_weight: float | None = None


class ActiveSpool(BaseModel):
    configured: bool
    reachable: bool
    spool: Spool | None = None
    error: str | None = None


class SpoolList(BaseModel):
    configured: bool
    reachable: bool
    spools: list[SpoolSummary] = []
    error: str | None = None


def to_spool(raw: SpoolmanSpool) -> Spool:
    fil = raw.filament
    return Spool(
        id=raw.id,
        filament_id=fil.id,
        filament_name=fil.name,
        vendor=fil.vendor.name if fil.vendor else None,
        material=fil.material,
        color_hex=fil.color_hex,
        remaining_weight=raw.remaining_weight,
        initial_weight=fil.weight,
        diameter=fil.diameter,
        density=fil.density,
    )


def _reason(exc: MoonrakerError) -> str:
    text = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    return text[:200]


class SpoolmanService:
    def __init__(self, app_state: Any, *, ttl: float = CACHE_TTL_S) -> None:
        self._state = app_state
        self._ttl = ttl
        self._cached: tuple[float, ActiveSpool] | None = None
        self._last_published: ActiveSpool | None = None

    async def _with_client(self, fn: Any) -> Any:
        client: MoonrakerClient | None = getattr(self._state, "moonraker_client", None)
        if client is not None:
            return await fn(client)
        async with client_from_settings(self._settings()) as temp:
            return await fn(temp)

    def _settings(self) -> Settings:
        # Effective settings (stored connection over env) once the printer connection exists.
        connection = getattr(self._state, "printer_connection", None)
        return getattr(connection, "settings", None) or self._state.settings

    def _bus(self) -> EventBus | None:
        return getattr(self._state, "event_bus", None)

    def _configured(self) -> bool:
        return (
            getattr(self._state, "moonraker_client", None) is not None
            or self._settings().moonraker_url is not None
        )

    async def active(self) -> ActiveSpool:
        if not self._configured():
            return ActiveSpool(configured=False, reachable=False, error="Moonraker not configured")
        now = time.monotonic()
        if self._cached and now - self._cached[0] < self._ttl:
            return self._cached[1]
        result = await self._fetch_active()
        self._cached = (time.monotonic(), result)
        if result != self._last_published:
            self._last_published = result
            if (bus := self._bus()) is not None:
                bus.publish(EVENT_TYPE, result)
        return result

    async def _fetch_active(self) -> ActiveSpool:
        async def run(client: MoonrakerClient) -> Spool | None:
            spool_id = await client.get_spool_id()
            if spool_id is None:
                return None
            return to_spool(await client.get_spool(spool_id))

        try:
            spool = await self._with_client(run)
        except MoonrakerError as exc:
            log.info("spoolman unavailable", extra={"reason": str(exc)})
            return ActiveSpool(configured=True, reachable=False, error=_reason(exc))
        return ActiveSpool(configured=True, reachable=True, spool=spool)

    async def list(self) -> SpoolList:
        if not self._configured():
            return SpoolList(configured=False, reachable=False, error="Moonraker not configured")

        async def run(client: MoonrakerClient) -> Any:
            return await client.spoolman_proxy("GET", "/v1/spool")

        try:
            raw = await self._with_client(run)
            spools = [
                SpoolSummary(
                    id=s.id,
                    filament_id=s.filament.id,
                    filament_name=s.filament.name,
                    vendor=s.filament.vendor.name if s.filament.vendor else None,
                    material=s.filament.material,
                    color_hex=s.filament.color_hex,
                    remaining_weight=s.remaining_weight,
                )
                for s in (SpoolmanSpool.model_validate(item) for item in raw)
                if not s.archived
            ]
        except MoonrakerError as exc:
            return SpoolList(configured=True, reachable=False, error=_reason(exc))
        except (TypeError, ValueError) as exc:
            return SpoolList(
                configured=True, reachable=False, error=f"bad Spoolman reply: {exc}"[:200]
            )
        return SpoolList(configured=True, reachable=True, spools=spools)
