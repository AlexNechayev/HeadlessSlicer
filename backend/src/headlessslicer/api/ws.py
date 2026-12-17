"""``/api/ws``: pushes every :class:`~headlessslicer.events.Event` on the bus to the client.

On connect the server sends a ``hello`` event (``data.version``) once the client is
subscribed, then the current ``printer.status``, so anything published after the client
has seen ``hello`` reaches it.
Messages from the client are ignored for now. When the app shuts down the server closes
the socket with code 1001 (going away); clients should reconnect with backoff.
"""

import logging

import anyio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from headlessslicer import __version__
from headlessslicer.api.deps import EventBusDep
from headlessslicer.events import Event, Subscription
from headlessslicer.printer import EVENT_TYPE, current_snapshot

router = APIRouter()
log = logging.getLogger(__name__)


@router.websocket("/ws")
async def events_socket(websocket: WebSocket, bus: EventBusDep) -> None:
    await websocket.accept()
    async with bus.subscribe() as subscription:
        log.info("websocket connected", extra={"subscribers": bus.subscriber_count})
        hello = Event(type="hello", data={"version": __version__})
        await websocket.send_text(hello.model_dump_json())
        # Current printer status right after hello (already subscribed, so no gap).
        snapshot = current_snapshot(websocket.app.state.printer_connection.tracker)
        await websocket.send_text(
            Event(type=EVENT_TYPE, data=snapshot.model_dump(mode="json")).model_dump_json()
        )

        bus_closed = False
        async with anyio.create_task_group() as tg:

            async def forward() -> None:
                nonlocal bus_closed
                bus_closed = await _forward(websocket, subscription)
                tg.cancel_scope.cancel()

            async def watch() -> None:
                await _until_disconnect(websocket)
                tg.cancel_scope.cancel()

            tg.start_soon(forward)
            tg.start_soon(watch)

    if bus_closed:
        await websocket.close(code=status.WS_1001_GOING_AWAY)
    log.info("websocket disconnected", extra={"subscribers": bus.subscriber_count})


async def _forward(websocket: WebSocket, subscription: Subscription) -> bool:
    """Send events until the bus closes (returns True) or the client goes away (False)."""
    try:
        async for event in subscription:
            await websocket.send_text(event.model_dump_json())
    except WebSocketDisconnect:
        return False
    return True


async def _until_disconnect(websocket: WebSocket) -> None:
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass
