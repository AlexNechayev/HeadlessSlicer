"""``GET /api/printer``: the current printer status snapshot."""

from fastapi import APIRouter, Request

from headlessslicer.printer import PrinterSnapshot, current_snapshot

router = APIRouter(tags=["printer"])


@router.get("/printer", response_model=PrinterSnapshot)
async def get_printer(request: Request) -> PrinterSnapshot:
    return current_snapshot(request.app.state.printer_connection.tracker)
