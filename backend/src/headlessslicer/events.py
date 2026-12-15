"""In-process pub/sub for pushing live events to WebSocket clients.

Producers (printer status, slice progress, ...) publish; every connected ``/api/ws``
client receives each event as a JSON :class:`Event` envelope::

    bus: EventBus = request.app.state.event_bus   # or Depends(get_event_bus)
    bus.publish("slice.progress", {"job_id": job_id, "percent": 42})

Event types are dotted ``area.name`` strings. ``publish`` must be called from the event
loop thread; from a worker thread use ``loop.call_soon_threadsafe(bus.publish, ...)``.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

log = logging.getLogger(__name__)


class Event(BaseModel):
    """The envelope every WebSocket message uses."""

    type: str = Field(description="Dotted event name, e.g. 'printer.status'.")
    ts: datetime = Field(
        default_factory=lambda: datetime.now(UTC), description="When the event was created."
    )
    data: dict[str, Any] = Field(default_factory=dict, description="Type-specific payload.")


class Subscription:
    """A subscriber's queue of events. Iterate it to receive events until the bus closes."""

    def __init__(self, maxsize: int) -> None:
        self._maxsize = maxsize
        # Unbounded at the asyncio level; _put enforces maxsize for events so the
        # end-of-stream sentinel never displaces one.
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue()

    def _put(self, event: Event) -> None:
        # A slow subscriber loses its oldest events rather than blocking the publisher or
        # growing without bound: for live status, the newest event matters most.
        while self._queue.qsize() >= self._maxsize:
            dropped = self._queue.get_nowait()
            if dropped is not None:
                log.warning("event dropped for slow subscriber", extra={"event": dropped.type})
        self._queue.put_nowait(event)

    def _end(self) -> None:
        self._queue.put_nowait(None)

    async def get(self) -> Event | None:
        """The next event, or ``None`` once the bus has closed."""
        return await self._queue.get()

    def __aiter__(self) -> AsyncIterator[Event]:
        return self._iter()

    async def _iter(self) -> AsyncIterator[Event]:
        while (event := await self.get()) is not None:
            yield event


class EventBus:
    """Fan-out of :class:`Event` objects to every current subscriber."""

    def __init__(self, max_queue: int = 100) -> None:
        self._max_queue = max_queue
        self._subscribers: set[Subscription] = set()
        self._closed = False

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def publish(self, event_type: str, data: Mapping[str, Any] | BaseModel | None = None) -> Event:
        """Build an event and deliver it to all subscribers. Never blocks."""
        payload = data.model_dump(mode="json") if isinstance(data, BaseModel) else dict(data or {})
        event = Event(type=event_type, data=payload)
        self.publish_event(event)
        return event

    def publish_event(self, event: Event) -> None:
        """Deliver an already-built event to all subscribers. Never blocks."""
        if self._closed:
            return
        for subscription in tuple(self._subscribers):
            subscription._put(event)

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[Subscription]:
        """Receive events published while the context is open."""
        subscription = Subscription(self._max_queue)
        if self._closed:
            subscription._end()
        self._subscribers.add(subscription)
        try:
            yield subscription
        finally:
            self._subscribers.discard(subscription)

    def close(self) -> None:
        """Stop accepting events and end every subscriber's iteration (app shutdown)."""
        self._closed = True
        for subscription in tuple(self._subscribers):
            subscription._end()
