"""``/api/settings/connection``: read, save and test the Moonraker connection.

The API key is write-only: it is stored in the SQLite ``settings`` table (plain text,
acceptable for a LAN-only app), never returned and never logged.
"""

import logging
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter
from pydantic import AfterValidator, BaseModel, Field, SecretStr

from headlessslicer.api.deps import (
    PrinterConnectionDep,
    SettingsDep,
    SettingsStoreDep,
)
from headlessslicer.connection import (
    KEY_API_KEY,
    KEY_MAINSAIL,
    KEY_URL,
    effective_settings,
)
from headlessslicer.moonraker import (
    MoonrakerAPIError,
    MoonrakerClient,
    MoonrakerError,
    MoonrakerTimeoutError,
    MoonrakerUnreachableError,
)

router = APIRouter(prefix="/settings/connection", tags=["settings"])
log = logging.getLogger(__name__)

TEST_TIMEOUT_S = 5.0


def _http_url(value: str) -> str:
    value = value.strip()
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("must be an http:// or https:// URL")
    try:
        parts.port  # noqa: B018  (raises ValueError on a bad port)
    except ValueError:
        raise ValueError("invalid port") from None
    return value.rstrip("/")


HttpUrl = Annotated[str, AfterValidator(_http_url)]


class ConnectionSettings(BaseModel):
    moonraker_url: str | None
    has_api_key: bool
    mainsail_url: str | None


class ConnectionUpdate(BaseModel):
    moonraker_url: HttpUrl
    api_key: SecretStr | None = Field(
        default=None, description="Omit to keep the saved key; an empty string removes it."
    )
    mainsail_url: HttpUrl | None = Field(
        default=None, description="Null or empty clears it.", validate_default=False
    )


class ConnectionTest(BaseModel):
    moonraker_url: HttpUrl | None = Field(default=None, description="Defaults to the saved URL.")
    api_key: SecretStr | None = Field(default=None, description="Defaults to the saved key.")


class ConnectionTestResult(BaseModel):
    ok: bool
    klippy_state: str | None = None
    moonraker_version: str | None = None
    error: str | None = None


async def _read(store: SettingsStoreDep, base: SettingsDep) -> ConnectionSettings:
    eff = await effective_settings(base, store)
    return ConnectionSettings(
        moonraker_url=str(eff.moonraker_url).rstrip("/") if eff.moonraker_url else None,
        has_api_key=bool(eff.moonraker_api_key and eff.moonraker_api_key.get_secret_value()),
        mainsail_url=await store.get(KEY_MAINSAIL),
    )


@router.get("", response_model=ConnectionSettings)
async def get_connection(store: SettingsStoreDep, base: SettingsDep) -> ConnectionSettings:
    return await _read(store, base)


@router.put("", response_model=ConnectionSettings)
async def put_connection(
    body: ConnectionUpdate,
    store: SettingsStoreDep,
    base: SettingsDep,
    connection: PrinterConnectionDep,
) -> ConnectionSettings:
    await store.set(KEY_URL, body.moonraker_url)
    if body.api_key is not None:
        key = body.api_key.get_secret_value()
        if key:
            await store.set(KEY_API_KEY, key)
        else:
            await store.delete(KEY_API_KEY)
    if body.mainsail_url:
        await store.set(KEY_MAINSAIL, body.mainsail_url)
    else:
        await store.delete(KEY_MAINSAIL)
    log.info("connection settings saved", extra={"moonraker_url": body.moonraker_url})
    await connection.reconnect(await effective_settings(base, store))
    return await _read(store, base)


def describe_error(exc: MoonrakerError, url: str) -> str:
    """A user-facing message for a typed Moonraker failure."""
    if isinstance(exc, MoonrakerTimeoutError):
        return f"Timed out waiting for Moonraker at {url}."
    if isinstance(exc, MoonrakerUnreachableError):
        return f"Could not reach Moonraker at {url}. Check the address and that the printer is on."
    if isinstance(exc, MoonrakerAPIError):
        if exc.status in (401, 403):
            return "Moonraker rejected the API key (or requires one)."
        if exc.status == 404:
            return f"{url} answered but does not look like Moonraker (not found)."
        return f"Moonraker returned an error: {exc.message} ({exc.status})."
    return "Unexpected error talking to Moonraker."


@router.post("/test", response_model=ConnectionTestResult)
async def test_connection(
    body: ConnectionTest, store: SettingsStoreDep, base: SettingsDep
) -> ConnectionTestResult:
    eff = await effective_settings(base, store)
    url = body.moonraker_url or (str(eff.moonraker_url).rstrip("/") if eff.moonraker_url else None)
    if not url:
        return ConnectionTestResult(ok=False, error="Enter the Moonraker URL first.")
    key = body.api_key if body.api_key is not None else eff.moonraker_api_key
    try:
        async with MoonrakerClient(url, api_key=key, timeout=TEST_TIMEOUT_S) as client:
            info = await client.server_info()
    except MoonrakerError as exc:
        return ConnectionTestResult(ok=False, error=describe_error(exc, url))
    return ConnectionTestResult(
        ok=True, klippy_state=info.klippy_state, moonraker_version=info.moonraker_version
    )
