"""Moonraker WebSocket JSON-RPC client with auto-reconnect and automatic resubscribe.

Built on ``websockets`` (asyncio API): it is already in the dependency tree through
``uvicorn[standard]``, is asyncio-native like the rest of the app, has keepalive pings and
close handling built in, and is the most used Python WebSocket client. httpx-ws would add
``wsproto`` plus another abstraction layer for no gain, since we only need one long-lived
connection.

::

    ws = MoonrakerWebSocket("http://printer.lan:7125", api_key=key,
                            objects=DEFAULT_SUBSCRIPTION)
    await ws.start()                       # returns at once, connects in the background
    async with ws.events() as events:
        async for event in events:         # Connected, StatusSnapshot, StatusUpdate, ...
            ...
    await ws.close()

Per connection the client sends ``server.connection.identify``, reads ``server.info`` and,
once Klippy is ready, sends ``printer.objects.subscribe`` for the configured objects. When
the connection drops it reconnects with exponential backoff and subscribes again; when
Klippy restarts (``notify_klippy_ready``) it subscribes again too. Each (re)subscribe emits
a :class:`StatusSnapshot` that replaces earlier state; ``notify_status_update`` diffs are
emitted as :class:`StatusUpdate`, always after the snapshot they apply to.
"""

import asyncio
import contextlib
import itertools
import json
import logging
import random
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Self

from pydantic import SecretStr
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidURI

from headlessslicer import __version__
from headlessslicer.moonraker.errors import (
    KlippyNotReadyError,
    MoonrakerError,
    MoonrakerTimeoutError,
    MoonrakerUnreachableError,
    api_error,
    error_message,
)
from headlessslicer.moonraker.http import API_KEY_HEADER, _api_key_value

log = logging.getLogger(__name__)

CLIENT_NAME = "HeadlessSlicer"

# -- events ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Connected:
    """The socket is open and identified."""

    connection_id: int | None


@dataclass(frozen=True)
class Disconnected:
    """The socket closed (or a connect attempt failed); a reconnect is scheduled."""

    reason: str


@dataclass(frozen=True)
class KlippyStateChanged:
    """Klippy's state per Moonraker: ``ready``, ``startup``, ``shutdown``, ``error`` or
    ``disconnected``. Emitted when it changes, from ``server.info`` or a
    ``notify_klippy_*`` notification."""

    state: str


@dataclass(frozen=True)
class StatusSnapshot:
    """Full values of the subscribed objects (after every (re)subscribe)."""

    status: dict[str, dict[str, Any]]
    eventtime: float | None = None


@dataclass(frozen=True)
class StatusUpdate:
    """A ``notify_status_update`` diff: only the fields that changed."""

    status: dict[str, dict[str, Any]]
    eventtime: float | None = None


@dataclass(frozen=True)
class Notification:
    """Any other Moonraker notification (``notify_history_changed``, ...)."""

    method: str
    params: list[Any] = field(default_factory=list)


MoonrakerEvent = (
    Connected | Disconnected | KlippyStateChanged | StatusSnapshot | StatusUpdate | Notification
)

_KLIPPY_NOTIFICATIONS = {
    "notify_klippy_ready": "ready",
    "notify_klippy_shutdown": "shutdown",
    "notify_klippy_disconnected": "disconnected",
}
_SUBSCRIBABLE = {"ready", "shutdown", "error"}


def websocket_url(base_url: str) -> str:
    """``http://host:7125`` -> ``ws://host:7125/websocket`` (``https`` -> ``wss``)."""
    url = str(base_url).rstrip("/")
    if url.startswith("https://"):
        url = "wss://" + url.removeprefix("https://")
    elif url.startswith("http://"):
        url = "ws://" + url.removeprefix("http://")
    return url + "/websocket"


class EventStream:
    """An async iterator of :class:`MoonrakerEvent`; ends when the client closes."""

    def __init__(self) -> None:
        # Unbounded: status diffs must not be dropped or the merged state would be wrong.
        self._queue: asyncio.Queue[MoonrakerEvent | None] = asyncio.Queue()

    def __aiter__(self) -> AsyncIterator[MoonrakerEvent]:
        return self._iter()

    async def _iter(self) -> AsyncIterator[MoonrakerEvent]:
        while (event := await self._queue.get()) is not None:
            yield event

    async def get(self) -> MoonrakerEvent | None:
        """The next event, or ``None`` once the client has closed."""
        return await self._queue.get()


class MoonrakerWebSocket:
    """One persistent JSON-RPC connection to Moonraker.

    ``objects`` is the subscription restored on every (re)connect; change it with
    :meth:`subscribe`. Backoff starts at ``reconnect_initial`` seconds, doubles per failed
    attempt up to ``reconnect_max`` (with ±20% jitter) and resets after a successful
    connect. While Klippy is not ready, ``server.info`` is polled every
    ``klippy_poll_interval`` seconds.
    """

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | SecretStr | None = None,
        objects: Mapping[str, Sequence[str] | None] | None = None,
        request_timeout: float = 10.0,
        connect_timeout: float = 10.0,
        reconnect_initial: float = 1.0,
        reconnect_max: float = 30.0,
        klippy_poll_interval: float = 2.0,
    ) -> None:
        self.url = websocket_url(base_url)
        self._api_key = _api_key_value(api_key)
        self._objects = self._normalise(objects)
        self._request_timeout = request_timeout
        self._connect_timeout = connect_timeout
        self._reconnect_initial = reconnect_initial
        self._reconnect_max = reconnect_max
        self._klippy_poll_interval = klippy_poll_interval

        self._ids = itertools.count(1)
        self._pending: dict[int, tuple[asyncio.Future[Any], Callable[[Any], None] | None]] = {}
        self._listeners: list[Callable[[MoonrakerEvent], None]] = []
        self._streams: set[EventStream] = set()
        self._ws: ClientConnection | None = None
        self._connected = asyncio.Event()
        self._sync_needed = asyncio.Event()
        self._runner: asyncio.Task[None] | None = None
        self._closing = False
        self.connection_id: int | None = None
        self.klippy_state: str | None = None

    # -- lifecycle ------------------------------------------------------------------------

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def start(self) -> None:
        """Start connecting in the background. Returns immediately."""
        if self._runner is None:
            self._closing = False
            self._runner = asyncio.create_task(self._run(), name="moonraker-websocket")

    async def close(self) -> None:
        """Close the socket, stop reconnecting, end every event stream."""
        self._closing = True
        if self._runner is not None:
            self._runner.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._runner
            self._runner = None
        for stream in tuple(self._streams):
            stream._queue.put_nowait(None)
        self._streams.clear()

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    async def wait_connected(self, timeout: float | None = None) -> None:  # noqa: ASYNC109
        """Wait until the socket is open and identified."""
        try:
            await asyncio.wait_for(self._connected.wait(), timeout)
        except TimeoutError as exc:
            raise MoonrakerTimeoutError(f"no connection to {self.url}") from exc

    # -- events --------------------------------------------------------------------------

    def add_listener(self, callback: Callable[[MoonrakerEvent], None]) -> Callable[[], None]:
        """Call ``callback(event)`` for every event, in order, on the event loop. It must
        not block. Returns a function that removes the listener."""
        self._listeners.append(callback)
        return lambda: self._listeners.remove(callback)

    @contextlib.asynccontextmanager
    async def events(self) -> AsyncIterator[EventStream]:
        """Receive events emitted while the context is open."""
        stream = EventStream()
        if self._closing:
            stream._queue.put_nowait(None)
        self._streams.add(stream)
        try:
            yield stream
        finally:
            self._streams.discard(stream)

    def _emit(self, event: MoonrakerEvent) -> None:
        for callback in tuple(self._listeners):
            try:
                callback(event)
            except Exception:
                log.exception("moonraker event listener failed")
        for stream in tuple(self._streams):
            stream._queue.put_nowait(event)

    # -- requests ------------------------------------------------------------------------

    async def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,  # noqa: ASYNC109 - per-request override
        _on_result: Callable[[Any], None] | None = None,
    ) -> Any:
        """Send a JSON-RPC request and return its ``result``.

        Raises :class:`MoonrakerUnreachableError` when not connected or the connection
        drops, :class:`MoonrakerTimeoutError` after ``timeout`` (default
        ``request_timeout``), and :class:`MoonrakerAPIError` /
        :class:`KlippyNotReadyError` for JSON-RPC errors.
        """
        ws = self._ws
        if ws is None:
            raise MoonrakerUnreachableError(f"{method}: not connected to {self.url}")
        request_id = next(self._ids)
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "id": request_id}
        if params is not None:
            message["params"] = dict(params)
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = (future, _on_result)
        try:
            await ws.send(json.dumps(message))
            return await asyncio.wait_for(future, timeout or self._request_timeout)
        except ConnectionClosed as exc:
            raise MoonrakerUnreachableError(f"{method}: connection closed") from exc
        except TimeoutError as exc:
            raise MoonrakerTimeoutError(f"{method}: no response") from exc
        finally:
            self._pending.pop(request_id, None)

    async def subscribe(
        self, objects: Mapping[str, Sequence[str] | None]
    ) -> dict[str, dict[str, Any]] | None:
        """Replace the subscription (Moonraker keeps one per connection).

        It is restored after every reconnect. Returns the snapshot when it could be
        applied now, ``None`` when it will be applied once connected and Klippy is ready.
        """
        self._objects = self._normalise(objects)
        if not self.connected or self.klippy_state not in _SUBSCRIBABLE:
            return None
        return await self._subscribe()

    # -- internals -----------------------------------------------------------------------

    @staticmethod
    def _normalise(
        objects: Mapping[str, Sequence[str] | None] | None,
    ) -> dict[str, list[str] | None]:
        return {
            name: None if fields is None else list(fields)
            for name, fields in (objects or {}).items()
        }

    async def _subscribe(self) -> dict[str, dict[str, Any]]:
        def emit_snapshot(result: Any) -> None:
            # Runs in the reader before it handles the next message, so the snapshot is
            # always emitted before the diffs that follow it.
            self._emit(StatusSnapshot(status=result["status"], eventtime=result.get("eventtime")))

        result = await self.call(
            "printer.objects.subscribe", {"objects": self._objects}, _on_result=emit_snapshot
        )
        return result["status"]

    def _set_klippy_state(self, state: str) -> None:
        if state != self.klippy_state:
            self.klippy_state = state
            self._emit(KlippyStateChanged(state))

    def _backoff(self, attempt: int) -> float:
        delay = min(self._reconnect_max, self._reconnect_initial * 2**attempt)
        return delay * random.uniform(0.8, 1.2)

    async def _run(self) -> None:
        attempt = 0
        while not self._closing:
            try:
                ws = await connect(
                    self.url,
                    additional_headers={API_KEY_HEADER: self._api_key} if self._api_key else None,
                    open_timeout=self._connect_timeout,
                    proxy=None,  # LAN printer
                    max_size=16 * 1024 * 1024,
                    user_agent_header=f"{CLIENT_NAME}/{__version__}",
                )
            except (OSError, TimeoutError, InvalidHandshake, InvalidURI) as exc:
                log.warning("moonraker connect failed", extra={"url": self.url, "error": repr(exc)})
                self._emit(Disconnected(reason=f"connect failed: {exc!r}"))
                await asyncio.sleep(self._backoff(attempt))
                attempt += 1
                continue

            reason = "connection closed"
            try:
                reason = await self._serve(ws)
                attempt = 0
            finally:
                self._ws = None
                self._connected.clear()
                self.connection_id = None
                self.klippy_state = None
                for future, _ in self._pending.values():
                    if not future.done():
                        future.set_exception(
                            MoonrakerUnreachableError("connection to Moonraker lost")
                        )
                self._pending.clear()
                with contextlib.suppress(Exception):
                    await ws.close()
                if not self._closing:
                    log.warning("moonraker disconnected", extra={"reason": reason})
                    self._emit(Disconnected(reason=reason))
            await asyncio.sleep(self._backoff(attempt))
            attempt += 1

    async def _serve(self, ws: ClientConnection) -> str:
        """Run one connection until it closes. Returns the reason."""
        self._ws = ws
        reader = asyncio.create_task(self._read(ws), name="moonraker-reader")
        session = asyncio.create_task(self._session(), name="moonraker-session")
        try:
            done, _ = await asyncio.wait({reader, session}, return_when=asyncio.FIRST_COMPLETED)
            if session in done and not session.cancelled() and session.exception():
                exc = session.exception()
                log.warning("moonraker session failed", extra={"error": repr(exc)})
                return f"session failed: {exc!r}"
            return "connection closed"
        finally:
            for task in (reader, session):
                task.cancel()
            await asyncio.gather(reader, session, return_exceptions=True)

    async def _session(self) -> None:
        params: dict[str, Any] = {
            "client_name": CLIENT_NAME,
            "version": __version__,
            "type": "web",
            "url": "https://github.com/AlexNechayev/HeadlessSlicer",
        }
        if self._api_key:
            params["api_key"] = self._api_key
        identity = await self.call("server.connection.identify", params)
        self.connection_id = identity.get("connection_id") if isinstance(identity, dict) else None
        self._connected.set()
        self._emit(Connected(connection_id=self.connection_id))
        log.info("moonraker connected", extra={"connection_id": self.connection_id})

        while True:
            self._sync_needed.clear()
            info = await self.call("server.info")
            self._set_klippy_state(info.get("klippy_state", "disconnected"))
            settled = self.klippy_state == "ready"
            if self._objects and self.klippy_state in _SUBSCRIBABLE:
                try:
                    await self._subscribe()
                except KlippyNotReadyError:
                    settled = False
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    self._sync_needed.wait(), None if settled else self._klippy_poll_interval
                )

    async def _read(self, ws: ClientConnection) -> None:
        with contextlib.suppress(ConnectionClosed):
            async for raw in ws:
                try:
                    message = json.loads(raw)
                except ValueError:
                    log.warning("moonraker sent invalid JSON")
                    continue
                if isinstance(message, dict):
                    self._dispatch(message)

    def _dispatch(self, message: dict[str, Any]) -> None:
        if "id" in message and ("result" in message or "error" in message):
            pending = self._pending.get(message["id"])
            if pending is None:
                return  # timed out already
            future, on_result = pending
            if future.done():
                return
            if "error" in message:
                code, text = error_message(message, "unknown error")
                future.set_exception(api_error(code or 500, text))
                return
            if on_result is not None:
                try:
                    on_result(message["result"])
                except Exception as exc:  # malformed result
                    future.set_exception(MoonrakerError(f"bad result: {exc!r}"))
                    return
            future.set_result(message["result"])
            return

        method = message.get("method")
        if not isinstance(method, str):
            return
        params = message.get("params") or []
        if method == "notify_status_update" and params:
            eventtime = params[1] if len(params) > 1 else None
            self._emit(StatusUpdate(status=params[0], eventtime=eventtime))
        elif method in _KLIPPY_NOTIFICATIONS:
            self._set_klippy_state(_KLIPPY_NOTIFICATIONS[method])
            self._sync_needed.set()  # re-read server.info and resubscribe
        else:
            self._emit(Notification(method=method, params=list(params)))
