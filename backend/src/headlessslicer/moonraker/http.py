"""Async HTTP client for Moonraker's REST API.

::

    async with MoonrakerClient("http://printer.lan:7125", api_key=key) as moonraker:
        info = await moonraker.server_info()
        await moonraker.upload_file("benchy.gcode", data, path="headlessslicer")
        await moonraker.start_print("headlessslicer/benchy.gcode")

Every method returns a pydantic model (or plain data) and raises a
:class:`~headlessslicer.moonraker.errors.MoonrakerError` subclass on failure. Moonraker
wraps successful responses in ``{"result": ...}``; the client unwraps them.
"""

import logging
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import Any, Self

import httpx
from pydantic import SecretStr

from headlessslicer.moonraker.errors import (
    MoonrakerAPIError,
    MoonrakerTimeoutError,
    MoonrakerUnreachableError,
    SpoolmanError,
    api_error,
    error_message,
)
from headlessslicer.moonraker.models import (
    FileEntry,
    FileMetadata,
    HistoryJob,
    HistoryList,
    ObjectsQueryResult,
    PrinterInfo,
    ServerInfo,
    SpoolmanSpool,
    UploadResult,
)

log = logging.getLogger(__name__)

API_KEY_HEADER = "X-Api-Key"
DEFAULT_TIMEOUT = 10.0
DEFAULT_UPLOAD_TIMEOUT = 300.0

ObjectFields = Mapping[str, Sequence[str] | None]
"""Printer objects to query/subscribe: name -> fields (``None`` = every field)."""


def _api_key_value(api_key: str | SecretStr | None) -> str | None:
    if isinstance(api_key, SecretStr):
        return api_key.get_secret_value() or None
    return api_key or None


class MoonrakerClient:
    """Typed access to Moonraker over HTTP. Use as an async context manager or call
    :meth:`aclose`.

    ``timeout`` applies to every request except uploads, which use ``upload_timeout``.
    ``transport`` is for tests.
    """

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | SecretStr | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        upload_timeout: float = DEFAULT_UPLOAD_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {}
        if (key := _api_key_value(api_key)) is not None:
            headers[API_KEY_HEADER] = key
        self.base_url = str(base_url).rstrip("/")
        self._upload_timeout = upload_timeout
        self._http = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout,
            transport=transport,
            # The printer is on the LAN: don't route it through a system proxy.
            trust_env=False,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    # -- plumbing -----------------------------------------------------------------------

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise MoonrakerTimeoutError(f"{method} {path}: timed out") from exc
        except httpx.TransportError as exc:
            raise MoonrakerUnreachableError(f"{method} {path}: {exc!r}") from exc
        if response.is_error:
            try:
                payload: Any = response.json()
            except ValueError:
                payload = None
            code, message = error_message(payload, response.text.strip() or response.reason_phrase)
            raise api_error(code or response.status_code, message, method=f"{method} {path}")
        return response

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Send a request and return the unwrapped ``result`` (or the whole JSON body when
        Moonraker did not wrap it). ``kwargs`` go to :meth:`httpx.AsyncClient.request`."""
        response = await self._send(method, path, **kwargs)
        try:
            payload = response.json()
        except ValueError as exc:
            raise MoonrakerAPIError(
                response.status_code, "response is not JSON", method=f"{method} {path}"
            ) from exc
        if isinstance(payload, dict) and "result" in payload:
            return payload["result"]
        return payload

    # -- server / printer ---------------------------------------------------------------

    async def server_info(self) -> ServerInfo:
        return ServerInfo.model_validate(await self.request("GET", "/server/info"))

    async def printer_info(self) -> PrinterInfo:
        return PrinterInfo.model_validate(await self.request("GET", "/printer/info"))

    async def query_objects(self, objects: ObjectFields) -> ObjectsQueryResult:
        """Current values of printer objects, e.g. ``{"print_stats": None,
        "extruder": ["temperature", "target"]}``."""
        query = "&".join(
            name if fields is None else f"{name}={','.join(fields)}"
            for name, fields in objects.items()
        )
        result = await self.request("GET", f"/printer/objects/query?{query}")
        return ObjectsQueryResult.model_validate(result)

    async def start_print(self, filename: str) -> None:
        """Start printing ``filename`` (relative to the ``gcodes`` root)."""
        await self.request("POST", "/printer/print/start", params={"filename": filename})

    # -- files ----------------------------------------------------------------------------

    async def upload_file(
        self,
        filename: str,
        content: bytes,
        *,
        path: str = "",
        root: str = "gcodes",
        checksum: str | None = None,
    ) -> UploadResult:
        """Upload a file into ``root``/``path`` (multipart). Never starts a print: start is
        a separate call (PRD F9). ``checksum`` is an optional SHA-256 hex digest that
        Moonraker verifies."""
        data = {"root": root, "print": "false"}
        if path:
            data["path"] = path.strip("/")
        if checksum:
            data["checksum"] = checksum
        result = await self.request(
            "POST",
            "/server/files/upload",
            data=data,
            files={"file": (filename, content, "application/octet-stream")},
            timeout=self._upload_timeout,
        )
        return UploadResult.model_validate(result)

    async def list_files(self, root: str = "gcodes") -> list[FileEntry]:
        result = await self.request("GET", "/server/files/list", params={"root": root})
        return [FileEntry.model_validate(entry) for entry in result]

    async def file_metadata(self, filename: str) -> FileMetadata:
        """Slicer metadata of a G-code file (relative to the ``gcodes`` root)."""
        result = await self.request("GET", "/server/files/metadata", params={"filename": filename})
        return FileMetadata.model_validate(result)

    async def download_file(self, path: str, root: str = "gcodes") -> bytes:
        """Raw bytes of a file, e.g. a thumbnail at ``<gcode dir>/<relative_path>``."""
        response = await self._send("GET", f"/server/files/{root}/{path.lstrip('/')}")
        return response.content

    # -- history ----------------------------------------------------------------------

    async def list_history(
        self,
        *,
        limit: int = 50,
        start: int = 0,
        since: float | None = None,
        before: float | None = None,
        order: str = "desc",
    ) -> HistoryList:
        params: dict[str, Any] = {"limit": limit, "start": start, "order": order}
        if since is not None:
            params["since"] = since
        if before is not None:
            params["before"] = before
        result = await self.request("GET", "/server/history/list", params=params)
        return HistoryList.model_validate(result)

    async def history_job(self, uid: str) -> HistoryJob:
        result = await self.request("GET", "/server/history/job", params={"uid": uid})
        return HistoryJob.model_validate(result["job"])

    # -- spoolman -----------------------------------------------------------------------

    async def get_spool_id(self) -> int | None:
        """The active Spoolman spool id, or ``None`` when no spool is set."""
        result = await self.request("GET", "/server/spoolman/spool_id")
        return result.get("spool_id")

    async def set_spool_id(self, spool_id: int | None) -> int | None:
        """Set (or with ``None`` clear) the active spool. Returns the new active id."""
        body = {} if spool_id is None else {"spool_id": spool_id}
        result = await self.request("POST", "/server/spoolman/spool_id", json=body)
        return result.get("spool_id")

    async def spoolman_proxy(self, request_method: str, path: str, body: Any | None = None) -> Any:
        """Call Spoolman's API through Moonraker (``path`` like ``/v1/spool/3``).

        Raises :class:`SpoolmanError` with Spoolman's message when Spoolman fails.
        """
        payload: dict[str, Any] = {
            "request_method": request_method,
            "path": path,
            "use_v2_response": True,
        }
        if body is not None:
            payload["body"] = body
        result = await self.request("POST", "/server/spoolman/proxy", json=payload)
        if not isinstance(result, dict) or "response" not in result:
            return result  # pre-v2 Moonraker: the Spoolman response itself
        if error := result.get("error"):
            status = error.get("status_code", 502) if isinstance(error, dict) else 502
            message = error.get("message", str(error)) if isinstance(error, dict) else error
            raise SpoolmanError(status, str(message), method=f"spoolman {path}")
        return result["response"]

    async def get_spool(self, spool_id: int) -> SpoolmanSpool:
        return SpoolmanSpool.model_validate(
            await self.spoolman_proxy("GET", f"/v1/spool/{spool_id}")
        )
