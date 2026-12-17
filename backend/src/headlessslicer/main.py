"""FastAPI application factory and lifespan.

Run locally with ``uv run python -m headlessslicer`` (JSON logs for everything) or
``uv run uvicorn headlessslicer.main:app --reload``.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from headlessslicer import __version__
from headlessslicer.api import api_router
from headlessslicer.api.middleware import RequestContextMiddleware
from headlessslicer.config import Settings
from headlessslicer.connection import PrinterConnection, effective_settings
from headlessslicer.db import Database
from headlessslicer.events import EventBus
from headlessslicer.logging import configure_logging
from headlessslicer.push import PrintEventNotifier, PushService, SubscriptionStore, VapidKeys
from headlessslicer.settings_store import SettingsStore
from headlessslicer.slicejobs import JobBackground

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the app. Pass ``settings`` to override the environment (tests do)."""
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.log_level)
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        db = Database(settings.db_path)
        await db.connect()
        bus = EventBus()
        app.state.settings = settings
        app.state.db = db
        app.state.event_bus = bus
        store = SettingsStore(db)
        app.state.push_service = PushService(
            SubscriptionStore(db),
            VapidKeys.load_or_create(settings.data_dir),
            settings.vapid_contact,
        )
        notifier = PrintEventNotifier(bus, app.state.push_service, store)
        await notifier.start()
        connection = PrinterConnection(bus)
        app.state.settings_store = store
        app.state.printer_connection = connection
        await connection.connect(await effective_settings(settings, store))
        app.state.job_background = background = JobBackground(settings, bus)
        await background.start()
        log.info(
            "startup complete",
            extra={"version": __version__, "data_dir": str(settings.data_dir)},
        )
        try:
            yield
        finally:
            await background.close()
            await notifier.close()
            await connection.close()
            bus.close()
            await db.close()
            log.info("shutdown complete")

    app = FastAPI(title="HeadlessSlicer API", version=__version__, lifespan=lifespan)
    app.add_middleware(RequestContextMiddleware)
    app.include_router(api_router)
    return app


app = create_app()
