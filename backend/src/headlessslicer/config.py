"""Application settings, loaded from ``HS_``-prefixed environment variables.

Every setting is documented in ``backend/README.md``; keep the two in sync.
"""

from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, SecretStr, field_validator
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

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @property
    def db_path(self) -> Path:
        """SQLite database file inside the data dir."""
        return self.data_dir / "app.db"
