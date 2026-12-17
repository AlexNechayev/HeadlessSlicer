"""HTTP and WebSocket routes, all mounted under ``/api``."""

from fastapi import APIRouter

from headlessslicer.api import (
    diagnostics,
    filament_mapping,
    health,
    history,
    models,
    printables,
    printer,
    prints,
    profiles,
    push,
    settings,
    slices,
    spool,
    uploads,
    ws,
)

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(ws.router)
api_router.include_router(printables.router)
api_router.include_router(printer.router)
api_router.include_router(uploads.router)
api_router.include_router(slices.router)
api_router.include_router(models.router)
api_router.include_router(prints.router)
api_router.include_router(profiles.router)
api_router.include_router(spool.router)
api_router.include_router(filament_mapping.router)
api_router.include_router(history.router)
api_router.include_router(push.router)
api_router.include_router(settings.router)
api_router.include_router(diagnostics.router)

__all__ = ["api_router"]
