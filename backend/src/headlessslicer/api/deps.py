"""FastAPI dependencies for the objects the lifespan puts on ``app.state``."""

from typing import Annotated

from fastapi import Depends
from starlette.requests import HTTPConnection

from headlessslicer.config import Settings
from headlessslicer.connection import PrinterConnection
from headlessslicer.db import Database
from headlessslicer.events import EventBus
from headlessslicer.settings_store import SettingsStore


def get_settings(conn: HTTPConnection) -> Settings:
    return conn.app.state.settings


def get_db(conn: HTTPConnection) -> Database:
    return conn.app.state.db


def get_event_bus(conn: HTTPConnection) -> EventBus:
    return conn.app.state.event_bus


def get_settings_store(conn: HTTPConnection) -> SettingsStore:
    return conn.app.state.settings_store


def get_printer_connection(conn: HTTPConnection) -> PrinterConnection:
    return conn.app.state.printer_connection


SettingsDep = Annotated[Settings, Depends(get_settings)]
DatabaseDep = Annotated[Database, Depends(get_db)]
EventBusDep = Annotated[EventBus, Depends(get_event_bus)]
SettingsStoreDep = Annotated[SettingsStore, Depends(get_settings_store)]
PrinterConnectionDep = Annotated[PrinterConnection, Depends(get_printer_connection)]
