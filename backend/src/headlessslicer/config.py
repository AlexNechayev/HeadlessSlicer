"""Application settings, loaded from ``HS_``-prefixed environment variables.

Every setting is documented in ``backend/README.md``; keep the two in sync.
"""

from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, PositiveFloat, PositiveInt, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Runtime configuration. Construct with keyword arguments to override in tests."""

    model_config = SettingsConfigDict(env_prefix="HS_", extra="ignore", frozen=True)

    data_dir: Path = Path("/data")
    """Root of persistent state: ``app.db``, ``profiles/``, ``jobs/``."""

    log_level: LogLevel = "INFO"
    """Minimum level for the JSON logs written to stdout."""

    moonraker_url: AnyHttpUrl | None = None
    """Base URL of the printer's Moonraker API, e.g. ``http://printer.lan:7125``."""

    moonraker_api_key: SecretStr | None = None
    """Optional Moonraker API key, sent as ``X-Api-Key`` (HTTP and WebSocket handshake)."""

    host: str = "0.0.0.0"
    """Interface the server binds to when started with ``python -m headlessslicer``."""

    port: int = 8000
    """Port the server listens on when started with ``python -m headlessslicer``."""

    max_upload_mb: PositiveInt = 200
    """Largest accepted uploaded file, in MiB (per file)."""

    max_extract_mb: PositiveInt = 1024
    """Most bytes a job's ZIP archives may extract to in total, in MiB. Also caps the
    uncompressed size of a single 3MF."""

    max_files_per_job: PositiveInt = 500
    """Most files a job may hold: uploads plus extracted archive entries (junk excluded)."""

    job_ttl_hours: PositiveFloat = 24
    """Job directories untouched for this long are deleted (hourly sweep); queued or running
    slices are kept."""

    orca_resources_dir: Path | None = None
    """OrcaSlicer's ``resources`` directory of the pinned version (its ``profiles/`` holds the
    vendor profiles). In Docker the api image carries a copy at ``/opt/orca/resources``."""

    orca_version: str | None = None
    """The pinned OrcaSlicer version, shown in diagnostics. The worker heartbeat or
    ``<orca_resources_dir>/../VERSION`` win when present."""

    vapid_contact: str = "mailto:headlessslicer@example.com"
    """VAPID contact (``sub`` claim) sent to push services: a ``mailto:`` or ``https://`` URI on a
    public domain. Apple rejects private domains (localhost, ``*.lan``) with 403."""

    @field_validator("vapid_contact")
    @classmethod
    def _vapid_contact(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith(("mailto:", "https://")):
            raise ValueError("must start with mailto: or https://")
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @property
    def db_path(self) -> Path:
        """SQLite database file inside the data dir."""
        return self.data_dir / "app.db"
