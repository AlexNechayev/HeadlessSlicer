"""``GET /api/diagnostics``: one cheap snapshot of everything that can be wrong."""

from typing import Annotated

from fastapi import APIRouter, Query, Request

from headlessslicer.diagnostics import Diagnostics, collect

router = APIRouter(tags=["diagnostics"])


@router.get("/diagnostics", response_model=Diagnostics)
async def get_diagnostics(
    request: Request, logs: Annotated[int, Query(ge=0, le=50)] = 10
) -> Diagnostics:
    """Versions, slicer worker, Moonraker/Spoolman/Printables reachability, disk, push and the
    last ``logs`` slice logs. Every check is independent and time-boxed; a failing one is
    reported in its own field and never fails the request."""
    return await collect(request.app.state, log_count=logs)
