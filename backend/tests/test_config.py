from pathlib import Path

import pytest
from pydantic import ValidationError

from headlessslicer.config import Settings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "HS_DATA_DIR",
        "HS_LOG_LEVEL",
        "HS_MOONRAKER_URL",
        "HS_MOONRAKER_API_KEY",
        "HS_HOST",
        "HS_PORT",
    ):
        monkeypatch.delenv(name, raising=False)


def test_defaults() -> None:
    settings = Settings()

    assert settings.data_dir == Path("/data")
    assert settings.db_path == Path("/data/app.db")
    assert settings.log_level == "INFO"
    assert settings.moonraker_url is None
    assert settings.moonraker_api_key is None
    assert settings.host == "0.0.0.0"
    assert settings.port == 8000


def test_loads_hs_prefixed_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HS_LOG_LEVEL", "debug")
    monkeypatch.setenv("HS_MOONRAKER_URL", "http://printer.lan:7125")
    monkeypatch.setenv("HS_MOONRAKER_API_KEY", "secret-key")
    monkeypatch.setenv("HS_PORT", "9000")

    settings = Settings()

    assert settings.data_dir == tmp_path
    assert settings.db_path == tmp_path / "app.db"
    assert settings.log_level == "DEBUG"
    assert str(settings.moonraker_url) == "http://printer.lan:7125/"
    assert settings.moonraker_api_key is not None
    assert settings.moonraker_api_key.get_secret_value() == "secret-key"
    assert "secret-key" not in repr(settings)
    assert settings.port == 9000


def test_ignores_unprefixed_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "ERROR")

    assert Settings().log_level == "INFO"


@pytest.mark.parametrize(
    ("name", "value"),
    [("HS_LOG_LEVEL", "chatty"), ("HS_MOONRAKER_URL", "not a url"), ("HS_PORT", "eighty")],
)
def test_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings()
