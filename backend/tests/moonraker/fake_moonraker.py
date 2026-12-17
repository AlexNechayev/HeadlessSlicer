"""An in-process fake Moonraker: just enough HTTP and JSON-RPC for the client tests.

It runs a Starlette app under uvicorn on 127.0.0.1 (random port) in the test's event loop.
Tests read ``requests`` / ``rpc_calls`` and drive it with ``push_status``, ``notify`` and
``drop_connections``. No real printer is involved.
"""

import asyncio
import contextlib
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect


@dataclass
class RecordedRequest:
    method: str
    path: str
    query: str
    headers: dict[str, str]
    form: dict[str, Any] = field(default_factory=dict)
    files: dict[str, tuple[str | None, bytes, str | None]] = field(default_factory=dict)
    json: Any = None


class FakeMoonraker:
    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key
        self.klippy_state = "ready"
        self.objects: dict[str, dict[str, Any]] = {
            "webhooks": {"state": "ready", "state_message": "Printer is ready"},
            "print_stats": {"state": "standby", "filename": "", "message": ""},
            "extruder": {"temperature": 21.0, "target": 0.0, "power": 0.0},
        }
        # (METHOD, path) -> (status, body); overrides the built-in routes.
        self.responses: dict[tuple[str, str], tuple[int, Any]] = {}
        self.http_delay = 0.0
        # path under the gcodes root -> bytes served by GET /server/files/gcodes/<path>
        self.raw_files: dict[str, bytes] = {}
        self.requests: list[RecordedRequest] = []
        self.rpc_calls: list[dict[str, Any]] = []
        self.ws_headers: list[dict[str, str]] = []
        self.sockets: set[WebSocket] = set()
        self.connections = 0
        self.url = ""
        self.app = Starlette(
            routes=[
                Route("/{path:path}", self._http, methods=["GET", "POST"]),
                WebSocketRoute("/websocket", self._websocket),
            ]
        )

    # -- driving the fake ---------------------------------------------------------------

    def rpc(self, method: str) -> list[dict[str, Any]]:
        return [call for call in self.rpc_calls if call["method"] == method]

    async def push_status(self, diff: dict[str, dict[str, Any]], eventtime: float = 1.0) -> None:
        for name, fields in diff.items():
            self.objects.setdefault(name, {}).update(fields)
        await self.notify("notify_status_update", [diff, eventtime])

    async def notify(self, method: str, params: list[Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        for ws in tuple(self.sockets):
            await ws.send_text(json.dumps(message))

    async def drop_connections(self) -> None:
        for ws in tuple(self.sockets):
            await ws.close(code=1011)

    # -- HTTP ---------------------------------------------------------------------------

    async def _http(self, request: Request) -> Response:
        recorded = RecordedRequest(
            method=request.method,
            path=request.url.path,
            query=request.url.query,
            headers={k.lower(): v for k, v in request.headers.items()},
        )
        content_type = request.headers.get("content-type", "")
        if content_type.startswith("multipart/form-data"):
            form = await request.form()
            for key, value in form.multi_items():
                if isinstance(value, str):
                    recorded.form[key] = value
                else:
                    recorded.files[key] = (value.filename, await value.read(), value.content_type)
        elif content_type.startswith("application/json"):
            recorded.json = await request.json()
        self.requests.append(recorded)

        if self.http_delay:
            await asyncio.sleep(self.http_delay)
        if self.api_key and request.headers.get("x-api-key") != self.api_key:
            return _error(401, "Unauthorized")
        key = (request.method, request.url.path)
        if key in self.responses:
            status, body = self.responses[key]
            return JSONResponse(body, status_code=status)
        if request.method == "GET" and request.url.path.startswith("/server/files/gcodes/"):
            name = request.url.path.removeprefix("/server/files/gcodes/")
            if name in self.raw_files:
                return Response(self.raw_files[name], media_type="image/png")
            return _error(404, f"File not found: {name}")
        if key == ("GET", "/server/info"):
            return _ok(self._server_info())
        if key == ("GET", "/printer/objects/query"):
            if self.klippy_state != "ready":
                return _error(503, "Klippy Host not connected")
            names = [part.split("=")[0] for part in request.url.query.split("&") if part]
            return _ok({"eventtime": 5.0, "status": self._select(names)})
        if key == ("POST", "/printer/print/start"):
            return _ok("ok")
        if key == ("POST", "/server/files/upload"):
            path = recorded.form.get("path", "")
            filename = recorded.files["file"][0]
            # Moonraker answers uploads without the "result" wrapper.
            return JSONResponse(
                {
                    "item": {
                        "path": f"{path}/{filename}" if path else filename,
                        "root": recorded.form["root"],
                        "modified": 1.0,
                        "size": len(recorded.files["file"][1]),
                        "permissions": "rw",
                    },
                    "print_started": False,
                    "print_queued": False,
                    "action": "create_file",
                },
                status_code=201,
            )
        return _error(404, f"Not Found: {request.url.path}")

    def _server_info(self) -> dict[str, Any]:
        return {
            "klippy_connected": self.klippy_state != "disconnected",
            "klippy_state": self.klippy_state,
            "components": ["server", "file_manager", "history", "spoolman"],
            "failed_components": [],
            "warnings": [],
            "moonraker_version": "v0.9.3",
            "api_version_string": "1.5.0",
        }

    def _select(self, names: list[str]) -> dict[str, dict[str, Any]]:
        return {name: dict(self.objects.get(name, {})) for name in names}

    # -- WebSocket JSON-RPC ---------------------------------------------------------------

    async def _websocket(self, ws: WebSocket) -> None:
        headers = {k.lower(): v for k, v in ws.headers.items()}
        self.ws_headers.append(headers)
        if self.api_key and headers.get("x-api-key") != self.api_key:
            await ws.close(code=1008)
            return
        await ws.accept()
        self.connections += 1
        connection_id = self.connections
        self.sockets.add(ws)
        lock = asyncio.Lock()
        tasks: set[asyncio.Task[None]] = set()

        async def reply(message: dict[str, Any]) -> None:
            request_id = message.get("id")
            try:
                result = await self._handle_rpc(message, connection_id)
                body: dict[str, Any] = {"jsonrpc": "2.0", "result": result, "id": request_id}
            except RpcError as exc:
                body = {
                    "jsonrpc": "2.0",
                    "error": {"code": exc.code, "message": exc.message},
                    "id": request_id,
                }
            async with lock:
                await ws.send_text(json.dumps(body))

        try:
            while True:
                message = json.loads(await ws.receive_text())
                self.rpc_calls.append(message)
                task = asyncio.create_task(reply(message))  # out-of-order responses allowed
                tasks.add(task)
                task.add_done_callback(tasks.discard)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            self.sockets.discard(ws)
            for task in tasks:
                task.cancel()

    async def _handle_rpc(self, message: dict[str, Any], connection_id: int) -> Any:
        method = message["method"]
        params = message.get("params") or {}
        if method == "server.connection.identify":
            return {"connection_id": connection_id}
        if method == "server.info":
            return self._server_info()
        if method == "printer.objects.subscribe":
            if self.klippy_state not in ("ready", "shutdown", "error"):
                raise RpcError(503, "Klippy Host not connected")
            return {"eventtime": 10.0, "status": self._select(list(params["objects"]))}
        if method == "test.echo":
            await asyncio.sleep(params.get("delay", 0))
            return params["value"]
        if method == "test.fail":
            raise RpcError(params.get("code", 400), params.get("message", "failed"))
        if method == "test.never":
            await asyncio.Event().wait()
        raise RpcError(-32601, f"Method not found: {method}")

    # -- serving ------------------------------------------------------------------------

    @asynccontextmanager
    async def serve(self) -> AsyncIterator["FakeMoonraker"]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        config = uvicorn.Config(
            self.app, lifespan="off", log_level="warning", timeout_graceful_shutdown=1
        )
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:
            if task.done():
                task.result()
            await asyncio.sleep(0.01)
        try:
            yield self
        finally:
            for ws in tuple(self.sockets):
                with contextlib.suppress(Exception):
                    await ws.close()
            server.should_exit = True
            await task
            sock.close()


class RpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        self.code = code
        self.message = message


def _ok(result: Any) -> JSONResponse:
    return JSONResponse({"result": result})


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": status, "message": message, "traceback": ""}}, status_code=status
    )
