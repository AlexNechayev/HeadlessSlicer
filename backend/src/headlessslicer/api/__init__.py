"""HTTP and WebSocket routes, all mounted under ``/api``."""

from fastapi import APIRouter

from headlessslicer.api import health, printables, printer, uploads, ws

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(ws.router)
api_router.include_router(printables.router)
api_router.include_router(printer.router)
api_router.include_router(uploads.router)

__all__ = ["api_router"]
