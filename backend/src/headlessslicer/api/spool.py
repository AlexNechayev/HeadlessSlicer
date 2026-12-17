"""``GET /api/spool/active`` and ``GET /api/spool/list``: Spoolman through Moonraker."""

from fastapi import APIRouter, Request

from headlessslicer.spoolman.service import ActiveSpool, SpoolList, SpoolmanService

router = APIRouter(prefix="/spool", tags=["spool"])


def _service(request: Request) -> SpoolmanService:
    state = request.app.state
    if getattr(state, "spoolman_service", None) is None:
        state.spoolman_service = SpoolmanService(state)
    return state.spoolman_service


@router.get("/active", response_model=ActiveSpool)
async def get_active_spool(request: Request) -> ActiveSpool:
    return await _service(request).active()


@router.get("/list", response_model=SpoolList)
async def list_spools(request: Request) -> SpoolList:
    return await _service(request).list()
