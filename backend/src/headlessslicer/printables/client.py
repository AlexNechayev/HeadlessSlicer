"""Printables metadata lookup: the only code that talks to Printables.

Printables' GraphQL API (``api.printables.com/graphql/``) is undocumented and has
introspection disabled; the query below was confirmed against the live API on
2026-12-15. When Printables changes it, this file is the one to fix.

Ground rules (PRD F2 v1.1, R1, R2; ``spikes/printables-proxy/FINDINGS.md``):

- Metadata only. Model files are never downloaded and ``getDownloadLink`` is never called.
- Anonymous only. No cookies are sent or kept (Printables sets a ``csrftoken`` cookie on
  every answer; the jar rejects it), no session or Turnstile tokens.
- Honest User-Agent, no browser impersonation, no retries. A Cloudflare challenge, 403 or
  429 is reported as ``blocked`` and never worked around.
- One upstream request at a time, results cached in memory so the app asks at human pace.
"""

import asyncio
import http.cookiejar
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from types import TracebackType
from typing import Any, Self

import httpx
from pydantic import BaseModel, ValidationError

from headlessslicer import __version__
from headlessslicer.printables.errors import PrintablesError
from headlessslicer.printables.models import (
    FileCategory,
    PrintablesAuthor,
    PrintablesFile,
    PrintablesHealth,
    PrintablesLicense,
    PrintablesModel,
)
from headlessslicer.printables.urls import parse_model_id

log = logging.getLogger(__name__)

GRAPHQL_URL = "https://api.printables.com/graphql/"
MEDIA_URL = "https://media.printables.com/"
SITE_URL = "https://www.printables.com"
USER_AGENT = f"HeadlessSlicer/{__version__} (+https://github.com/AlexNechayev/HeadlessSlicer)"

TIMEOUT = httpx.Timeout(8.0, connect=4.0)
CACHE_TTL = 600.0
"""Seconds a successful or ``not_found`` answer is reused."""
ERROR_TTL = 60.0
"""Seconds a ``blocked`` or ``upstream_error`` answer is reused, so we back off."""
CACHE_SIZE = 256

HEALTH_MODEL_ID = "3161"
"""3D Benchy by Prusa Research: public domain, public since 2019."""

MODEL_QUERY = """
query HeadlessSlicerModel($id: ID!) {
  print(id: $id) {
    id
    name
    slug
    license { name abbreviation }
    user { publicUsername handle }
    image { filePath }
    images { filePath }
    stls { id name fileSize filePreviewPath }
    gcodes { id name fileSize }
    slas { id name fileSize }
    otherFiles { id name fileSize }
  }
}
"""


# Printables' answer, validated before we map it. Only the fields we ask for.
class _Image(BaseModel):
    filePath: str | None = None


class _File(BaseModel):
    id: str | int
    name: str
    fileSize: int | None = None
    filePreviewPath: str | None = None


class _License(BaseModel):
    name: str | None = None
    abbreviation: str | None = None


class _User(BaseModel):
    publicUsername: str | None = None
    handle: str | None = None


class _Print(BaseModel):
    id: str | int
    name: str
    slug: str | None = None
    license: _License | None = None
    user: _User | None = None
    image: _Image | None = None
    images: list[_Image] | None = None
    stls: list[_File] | None = None
    gcodes: list[_File] | None = None
    slas: list[_File] | None = None
    otherFiles: list[_File] | None = None


class _RejectAllCookies(http.cookiejar.DefaultCookiePolicy):
    """Never store a cookie and never send one."""

    def set_ok(self, cookie: http.cookiejar.Cookie, request: Any) -> bool:
        return False

    def return_ok(self, cookie: http.cookiejar.Cookie, request: Any) -> bool:
        return False


@dataclass(frozen=True)
class _Entry:
    result: PrintablesModel | PrintablesError
    checked_at: datetime
    expires: float


class PrintablesClient:
    """Resolves Printables model links to :class:`PrintablesModel`, with a small cache.

    Use as an async context manager (or call :meth:`aclose`). ``transport`` and ``clock``
    exist for tests.
    """

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = httpx.AsyncClient(
            transport=transport,
            headers={"user-agent": USER_AGENT, "accept": "application/json"},
            cookies=http.cookiejar.CookieJar(policy=_RejectAllCookies()),
            timeout=TIMEOUT,
            follow_redirects=False,
        )
        self._clock = clock
        self._cache: OrderedDict[str, _Entry] = OrderedDict()
        self._lock = asyncio.Lock()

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

    @property
    def closed(self) -> bool:
        return self._http.is_closed

    async def resolve(self, url_or_id: str) -> PrintablesModel:
        """Look up a pasted model link or id. Raises :class:`PrintablesError`."""
        entry = await self._lookup(parse_model_id(url_or_id))
        if isinstance(entry.result, PrintablesError):
            raise PrintablesError(entry.result.code, entry.result.message)
        return entry.result

    async def health(self) -> PrintablesHealth:
        """Resolve a fixed public model (cached) and report whether that works."""
        entry = await self._lookup(HEALTH_MODEL_ID)
        result = entry.result
        if isinstance(result, PrintablesModel):
            return PrintablesHealth(
                status="ok", checked_at=entry.checked_at, model_id=HEALTH_MODEL_ID
            )
        return PrintablesHealth(
            status="blocked" if result.code == "blocked" else "error",
            checked_at=entry.checked_at,
            model_id=HEALTH_MODEL_ID,
            code=result.code,
            message=result.message,
        )

    async def _lookup(self, model_id: str) -> _Entry:
        entry = self._cached(model_id)
        if entry is not None:
            return entry
        # One upstream request at a time; a concurrent lookup of the same id reuses it.
        async with self._lock:
            entry = self._cached(model_id)
            if entry is not None:
                return entry
            started = time.perf_counter()
            result: PrintablesModel | PrintablesError
            try:
                result = await self._fetch(model_id)
            except PrintablesError as exc:
                result = exc
            self._log(model_id, result, started)
            ok = isinstance(result, PrintablesModel) or result.code == "not_found"
            entry = _Entry(
                result=result,
                checked_at=datetime.now(UTC),
                expires=self._clock() + (CACHE_TTL if ok else ERROR_TTL),
            )
            self._cache[model_id] = entry
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
            return entry

    def _cached(self, model_id: str) -> _Entry | None:
        entry = self._cache.get(model_id)
        if entry is None:
            return None
        if entry.expires <= self._clock():
            del self._cache[model_id]
            return None
        self._cache.move_to_end(model_id)
        return entry

    async def _fetch(self, model_id: str) -> PrintablesModel:
        try:
            response = await self._http.post(
                GRAPHQL_URL, json={"query": MODEL_QUERY, "variables": {"id": model_id}}
            )
        except httpx.TimeoutException as exc:
            raise PrintablesError("upstream_error", "Printables did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise PrintablesError(
                "upstream_error", f"Could not reach Printables ({type(exc).__name__})."
            ) from exc

        if _is_blocked(response):
            raise PrintablesError(
                "blocked",
                f"Printables refused the request (HTTP {response.status_code}"
                + (", Cloudflare challenge" if _is_challenge(response) else "")
                + "). Open the model in Safari instead.",
            )

        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise PrintablesError(
                "upstream_error",
                f"Unexpected answer from Printables (HTTP {response.status_code}).",
            )
        if payload.get("errors"):
            # Most likely the undocumented schema changed under us (Printables answers
            # unknown fields with HTTP 400 and an ``errors`` list).
            messages = [str(e.get("message", e)) for e in payload["errors"] if e]
            log.warning("printables graphql errors", extra={"errors": messages[:5]})
            raise PrintablesError(
                "upstream_error",
                "Printables rejected the metadata query; the API may have changed.",
            )
        if response.status_code != 200:
            raise PrintablesError(
                "upstream_error", f"Printables answered HTTP {response.status_code}."
            )

        raw = (payload.get("data") or {}).get("print")
        if raw is None:
            raise PrintablesError("not_found", f"Printables has no public model {model_id}.")
        try:
            return _to_model(_Print.model_validate(raw))
        except ValidationError as exc:
            log.warning("printables answer did not validate", extra={"errors": exc.errors()[:5]})
            raise PrintablesError(
                "upstream_error", "Printables answered in an unexpected shape."
            ) from exc

    @staticmethod
    def _log(model_id: str, result: PrintablesModel | PrintablesError, started: float) -> None:
        outcome = "ok" if isinstance(result, PrintablesModel) else result.code
        log.log(
            logging.WARNING if outcome in ("blocked", "upstream_error") else logging.INFO,
            "printables lookup",
            extra={
                "model_id": model_id,
                "outcome": outcome,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            },
        )


def _is_challenge(response: httpx.Response) -> bool:
    return response.headers.get("cf-mitigated", "").lower() == "challenge"


def _is_blocked(response: httpx.Response) -> bool:
    return _is_challenge(response) or response.status_code in (403, 429)


def _media_url(path: str | None) -> str | None:
    if not path:
        return None
    if path.startswith(("https://", "http://")):
        return path
    return MEDIA_URL + path.lstrip("/")


def _file_type(name: str) -> str | None:
    suffix = PurePosixPath(name).suffix
    return suffix[1:].lower() if suffix else None


def _files(items: list[_File] | None, category: FileCategory) -> list[PrintablesFile]:
    return [
        PrintablesFile(
            id=str(item.id),
            name=item.name,
            category=category,
            type=_file_type(item.name),
            size_bytes=item.fileSize,
            preview_url=_media_url(item.filePreviewPath),
        )
        for item in items or []
    ]


def _to_model(raw: _Print) -> PrintablesModel:
    model_id = str(raw.id)
    images: list[str] = []
    for image in [raw.image, *(raw.images or [])]:
        url = _media_url(image.filePath) if image else None
        if url and url not in images:
            images.append(url)

    author = None
    if raw.user and raw.user.publicUsername:
        author = PrintablesAuthor(name=raw.user.publicUsername, handle=raw.user.handle)
    license_ = None
    if raw.license and raw.license.name:
        license_ = PrintablesLicense(name=raw.license.name, abbreviation=raw.license.abbreviation)

    return PrintablesModel(
        id=model_id,
        name=raw.name,
        url=f"{SITE_URL}/model/{model_id}" + (f"-{raw.slug}" if raw.slug else ""),
        author=author,
        license=license_,
        preview_url=images[0] if images else None,
        images=images,
        files=[
            *_files(raw.stls, "model"),
            *_files(raw.gcodes, "gcode"),
            *_files(raw.slas, "sla"),
            *_files(raw.otherFiles, "other"),
        ],
    )
