"""Diagnostics snapshot behind ``GET /api/diagnostics``.

Each check is independent and time-boxed: an exception or timeout becomes that check's
``error`` status and never breaks the others. Nothing here prints a URL: error messages are
stripped of URLs and credentials before they leave.
"""

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from headlessslicer import __version__
from headlessslicer.config import Settings
from headlessslicer.ingest.jobs import JOB_ID_RE, jobs_root
from headlessslicer.slicing.client import HEARTBEAT, HEARTBEAT_MAX_AGE_S, RESULT

log = logging.getLogger(__name__)

CHECK_TIMEOUT_S = 4.0
TAIL_LINES = 15
TAIL_LINE_CHARS = 300
MAX_JOB_SCAN = 20000
_STARTED = time.monotonic()

Status = Literal["ok", "warn", "error"]


class AppInfo(BaseModel):
    version: str
    schema_version: int | None = None
    uptime_s: float


class OrcaInfo(BaseModel):
    status: Status
    version: str | None = None
    source: Literal["worker", "image", "config"] | None = None
    """Where it came from: the worker heartbeat, the Orca resources dir or HS_ORCA_VERSION."""


class WorkerInfo(BaseModel):
    status: Status
    volume_ok: bool
    running: bool
    busy_job: str | None = None
    heartbeat_age_s: float | None = None
    error: str | None = None


class Connectivity(BaseModel):
    status: Status
    configured: bool
    reachable: bool
    latency_ms: int | None = None
    error: str | None = None
    detail: str | None = None


class StorageInfo(BaseModel):
    status: Status
    total_bytes: int | None = None
    used_bytes: int | None = None
    free_bytes: int | None = None
    jobs_count: int | None = None
    jobs_bytes: int | None = None
    error: str | None = None


class PushInfo(BaseModel):
    status: Status
    subscriptions: int | None = None
    vapid_configured: bool = False
    error: str | None = None


class SliceLog(BaseModel):
    job_id: str
    finished_at: datetime
    ok: bool
    error_code: str | None = None
    error: str | None = None
    tail: list[str] = []
    log_url: str | None = None
    """``/api/jobs/{id}/log`` when the worker recorded an Orca log."""


class Diagnostics(BaseModel):
    generated_at: datetime
    app: AppInfo
    orca: OrcaInfo
    worker: WorkerInfo
    moonraker: Connectivity
    spoolman: Connectivity
    printables: Connectivity
    storage: StorageInfo
    push: PushInfo
    logs: list[SliceLog]
    logs_error: str | None = None


# ---- helpers --------------------------------------------------------------------------

_URL = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://\S+")


def safe_message(exc_or_text: object) -> str:
    """One short line with URLs (and any credentials in them) removed."""
    text = str(exc_or_text).strip().splitlines()[0] if str(exc_or_text).strip() else ""
    text = _URL.sub("<url>", text) or type(exc_or_text).__name__
    return text[:200]


def _settings(state: Any) -> Settings:
    connection = getattr(state, "printer_connection", None)
    return getattr(connection, "settings", None) or state.settings


async def _timed(coro: Awaitable[Any]) -> tuple[Any, int]:
    start = time.monotonic()
    result = await asyncio.wait_for(coro, CHECK_TIMEOUT_S)
    return result, round((time.monotonic() - start) * 1000)


async def _connectivity(probe: Callable[[], Awaitable[str | None]]) -> Connectivity:
    try:
        detail, ms = await _timed(probe())
    except TimeoutError:
        return Connectivity(status="error", configured=True, reachable=False, error="timed out")
    except Exception as exc:
        return Connectivity(
            status="error", configured=True, reachable=False, error=safe_message(exc)
        )
    return Connectivity(status="ok", configured=True, reachable=True, latency_ms=ms, detail=detail)


# ---- checks ---------------------------------------------------------------------------


async def _app(state: Any) -> AppInfo:
    try:
        schema = await state.db.schema_version()
    except Exception:
        schema = None
    return AppInfo(
        version=__version__, schema_version=schema, uptime_s=round(time.monotonic() - _STARTED, 1)
    )


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _worker_sync(settings: Settings) -> tuple[WorkerInfo, str | None]:
    """The worker status and the Orca version its heartbeat reports (if any)."""
    data_dir = settings.data_dir
    volume_ok = data_dir.is_dir() and os.access(data_dir, os.R_OK | os.W_OK)
    if not volume_ok:
        return (
            WorkerInfo(
                status="error", volume_ok=False, running=False, error="data volume not accessible"
            ),
            None,
        )
    beat = _read_json(data_dir / HEARTBEAT)
    if beat is None:
        return (
            WorkerInfo(
                status="error",
                volume_ok=True,
                running=False,
                error="no worker heartbeat (is the slicer container running?)",
            ),
            None,
        )
    try:
        age = max(0.0, time.time() - float(beat.get("ts", 0)))
    except (TypeError, ValueError):
        age = float("inf")
    running = age <= HEARTBEAT_MAX_AGE_S
    busy = beat.get("busy_job")
    version = beat.get("orca_version")
    return (
        WorkerInfo(
            status="ok" if running else "error",
            volume_ok=True,
            running=running,
            busy_job=busy if isinstance(busy, str) else None,
            heartbeat_age_s=round(age, 1) if age != float("inf") else None,
            error=None if running else "worker heartbeat is stale",
        ),
        version if isinstance(version, str) and version else None,
    )


def _orca_sync(settings: Settings, heartbeat_version: str | None) -> OrcaInfo:
    if heartbeat_version:
        return OrcaInfo(status="ok", version=heartbeat_version, source="worker")
    if settings.orca_resources_dir is not None:
        try:
            text = (settings.orca_resources_dir.parent / "VERSION").read_text().strip()
        except OSError:
            text = ""
        if text:
            return OrcaInfo(status="ok", version=text[:40], source="image")
    if settings.orca_version:
        return OrcaInfo(status="ok", version=settings.orca_version, source="config")
    return OrcaInfo(status="warn")


async def _moonraker(state: Any) -> Connectivity:
    client = getattr(state, "moonraker_client", None)
    settings = _settings(state)
    if client is None and settings.moonraker_url is None:
        return Connectivity(
            status="warn", configured=False, reachable=False, error="not configured"
        )

    async def probe() -> str | None:
        if client is not None:
            info = await client.server_info()
        else:
            from headlessslicer.moonraker import client_from_settings

            async with client_from_settings(settings) as temp:
                info = await temp.server_info()
        klippy = getattr(info, "klippy_state", None)
        return f"klippy {klippy}" if klippy else None

    return await _connectivity(probe)


async def _spoolman(state: Any) -> Connectivity:
    client = getattr(state, "moonraker_client", None)
    settings = _settings(state)
    if client is None and settings.moonraker_url is None:
        return Connectivity(
            status="warn",
            configured=False,
            reachable=False,
            error="needs Moonraker (not configured)",
        )

    async def probe() -> str | None:
        if client is not None:
            await client.spoolman_proxy("GET", "/v1/health")
        else:
            from headlessslicer.moonraker import client_from_settings

            async with client_from_settings(settings) as temp:
                await temp.spoolman_proxy("GET", "/v1/health")
        return None

    result = await _connectivity(probe)
    if result.status == "error":
        # Spoolman is optional: unreachable is a warning, not a failure.
        result.status = "warn"
    return result


async def _printables(state: Any) -> Connectivity:
    client = getattr(state, "printables", None)
    if client is None:
        return Connectivity(
            status="warn", configured=False, reachable=False, error="client not running"
        )

    async def probe() -> str | None:
        health = await client.health()
        if health.status == "ok":
            return "cached lookup" if _is_cached(health.checked_at) else None
        raise RuntimeError(health.message or health.code or health.status)

    result = await _connectivity(probe)
    if result.status == "error":
        # Printables is only needed for pasted links: a block is a warning.
        result.status = "warn"
    return result


def _is_cached(checked_at: datetime) -> bool:
    return (datetime.now(UTC) - checked_at.astimezone(UTC)).total_seconds() > 2


def _storage_sync(settings: Settings) -> StorageInfo:
    try:
        usage = shutil.disk_usage(settings.data_dir)
    except OSError as exc:
        return StorageInfo(status="error", error=safe_message(exc))
    count = size = 0
    root = jobs_root(settings.data_dir)
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root):
        if Path(dirpath) == root:
            count = len(dirnames)
        for name in filenames:
            scanned += 1
            with contextlib.suppress(OSError):
                size += os.lstat(os.path.join(dirpath, name)).st_size
        if scanned > MAX_JOB_SCAN:
            break
    status: Status = "ok"
    if usage.total and usage.free / usage.total < 0.05:
        status = "error"
    elif usage.total and usage.free / usage.total < 0.15:
        status = "warn"
    return StorageInfo(
        status=status,
        total_bytes=usage.total,
        used_bytes=usage.used,
        free_bytes=usage.free,
        jobs_count=count,
        jobs_bytes=size,
    )


async def _push(state: Any, settings: Settings) -> PushInfo:
    service = getattr(state, "push_service", None)
    if service is None:
        return PushInfo(status="warn", error="push service not running")
    try:
        count = await service.store.count()
    except Exception as exc:
        return PushInfo(status="error", vapid_configured=True, error=safe_message(exc))
    return PushInfo(status="ok", subscriptions=count, vapid_configured=service.keys is not None)


def _logs_sync(settings: Settings, limit: int) -> list[SliceLog]:
    root = jobs_root(settings.data_dir)
    if limit <= 0 or not root.is_dir():
        return []
    found: list[tuple[float, Path]] = []
    with os.scandir(root) as entries:
        for i, entry in enumerate(entries):
            if i >= MAX_JOB_SCAN:
                break
            if not JOB_ID_RE.fullmatch(entry.name):
                continue
            try:
                found.append((os.stat(os.path.join(entry.path, RESULT)).st_mtime, Path(entry.path)))
            except OSError:
                continue
    found.sort(key=lambda item: item[0], reverse=True)
    logs: list[SliceLog] = []
    for mtime, job_dir in found:
        data = _read_json(job_dir / RESULT)
        if data is None:
            continue
        tail = data.get("log_tail")
        lines = (
            [str(x)[:TAIL_LINE_CHARS] for x in tail[-TAIL_LINES:]] if isinstance(tail, list) else []
        )
        error = data.get("error")
        code = data.get("error_code")
        logs.append(
            SliceLog(
                job_id=job_dir.name,
                finished_at=datetime.fromtimestamp(mtime, UTC),
                ok=data.get("ok") is True,
                error_code=code if isinstance(code, str) else None,
                error=safe_message(error) if isinstance(error, str) else None,
                tail=lines,
                log_url=f"/api/jobs/{job_dir.name}/log" if data.get("log") else None,
            )
        )
        if len(logs) >= limit:
            break
    return logs


# ---- entry point ----------------------------------------------------------------------


async def collect(state: Any, *, log_count: int = 10) -> Diagnostics:
    settings: Settings = state.settings

    async def worker_and_orca() -> tuple[WorkerInfo, OrcaInfo]:
        try:
            worker, version = await asyncio.to_thread(_worker_sync, settings)
        except Exception as exc:
            worker, version = (
                WorkerInfo(status="error", volume_ok=False, running=False, error=safe_message(exc)),
                None,
            )
        try:
            orca = await asyncio.to_thread(_orca_sync, settings, version)
        except Exception:
            orca = OrcaInfo(status="warn")
        return worker, orca

    async def logs() -> tuple[list[SliceLog], str | None]:
        try:
            return await asyncio.to_thread(_logs_sync, settings, log_count), None
        except Exception as exc:
            return [], safe_message(exc)

    async def storage() -> StorageInfo:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(_storage_sync, settings), CHECK_TIMEOUT_S
            )
        except Exception as exc:
            return StorageInfo(status="error", error=safe_message(exc) or "timed out")

    async def guarded[T](coro: Awaitable[T], fallback: Callable[[str], T]) -> T:
        try:
            return await coro
        except Exception as exc:
            log.warning("diagnostic check failed", exc_info=True)
            return fallback(safe_message(exc))

    def unreachable(message: str) -> Connectivity:
        return Connectivity(status="error", configured=True, reachable=False, error=message)

    (
        app,
        (worker, orca),
        moonraker,
        spoolman,
        printables,
        stor,
        push,
        (slice_logs, logs_error),
    ) = await asyncio.gather(
        _app(state),
        worker_and_orca(),
        guarded(_moonraker(state), unreachable),
        guarded(_spoolman(state), unreachable),
        guarded(_printables(state), unreachable),
        storage(),
        guarded(_push(state, settings), lambda m: PushInfo(status="error", error=m)),
        logs(),
    )
    return Diagnostics(
        generated_at=datetime.now(UTC),
        app=app,
        orca=orca,
        worker=worker,
        moonraker=moonraker,
        spoolman=spoolman,
        printables=printables,
        storage=stor,
        push=push,
        logs=slice_logs,
        logs_error=logs_error,
    )
