import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fake_moonraker import FakeMoonraker
from httpx import ASGITransport, AsyncClient

from headlessslicer.config import Settings
from headlessslicer.main import create_app
from headlessslicer.moonraker import PrinterState

pytestmark = pytest.mark.anyio

OK = {"bed_clear": True, "filament_loaded": True, "plate_ok": True}


def job(uid: str, filename: str) -> dict[str, Any]:
    return {
        "job_id": uid,
        "filename": filename,
        "status": "completed",
        "start_time": 1.0,
        "end_time": 2.0,
        "print_duration": 1.0,
        "total_duration": 1.0,
        "filament_used": 1.0,
        "exists": True,
        "metadata": {},
    }


class Ctx:
    def __init__(self, app: Any, client: AsyncClient, fake: FakeMoonraker) -> None:
        self.app, self.client, self.fake = app, client, fake

    async def reprint(self, uid: str = "0A", confirmed: dict[str, bool] | None = OK) -> Any:
        body = {} if confirmed is None else {"confirmed": confirmed}
        return await self.client.post(f"/api/history/{uid}/reprint", json=body)

    def started(self) -> list[str]:
        return [r.query for r in self.fake.requests if r.path == "/printer/print/start"]

    def job_for(self, uid: str) -> None:
        self.fake.responses[("GET", "/server/history/job")] = (
            200,
            {"result": {"job": job(uid, "headlessslicer/benchy.gcode")}},
        )


@pytest.fixture
async def ctx(fake: FakeMoonraker, tmp_path: Path) -> AsyncIterator[Ctx]:
    fake.responses[("GET", "/server/files/list")] = (
        200,
        {"result": [{"path": "headlessslicer/benchy.gcode", "modified": 1.0, "size": 5}]},
    )
    fake.responses[("GET", "/server/history/job")] = (
        200,
        {"result": {"job": job("0A", "headlessslicer/benchy.gcode")}},
    )
    app = create_app(Settings(data_dir=tmp_path / "data", moonraker_url=fake.url))  # type: ignore[arg-type]
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client,
    ):
        c = Ctx(app, client, fake)
        tracker = app.state.printer_connection.tracker
        for _ in range(200):
            if tracker.state == PrinterState.READY_IDLE:
                break
            await asyncio.sleep(0.01)
        yield c


async def test_reprint_starts_existing_file(ctx: Ctx) -> None:
    resp = await ctx.reprint()
    assert resp.status_code == 202, resp.text
    assert resp.json() == {"started": True, "filename": "headlessslicer/benchy.gcode"}
    assert ctx.started() == ["filename=headlessslicer%2Fbenchy.gcode"]
    assert not any(r.path == "/server/files/upload" for r in ctx.fake.requests)


@pytest.mark.parametrize("confirmed", [None, {}, {**OK, "plate_ok": False}])
async def test_unchecked_checklist_is_rejected(ctx: Ctx, confirmed: Any) -> None:
    resp = await ctx.reprint(confirmed=confirmed)
    assert resp.status_code == 422
    assert resp.json()["code"] == "checklist_incomplete"
    assert ctx.started() == []


async def test_file_missing(ctx: Ctx) -> None:
    ctx.fake.responses[("GET", "/server/files/list")] = (200, {"result": []})
    resp = await ctx.reprint()
    assert resp.status_code == 409
    assert resp.json()["code"] == "file_missing"
    assert ctx.started() == []


async def test_unknown_job(ctx: Ctx) -> None:
    ctx.fake.responses[("GET", "/server/history/job")] = (200, {"result": {"job": None}})
    resp = await ctx.reprint("nope")
    assert resp.status_code == 404
    assert resp.json()["code"] == "job_not_found"


async def test_busy_printer_is_blocked(ctx: Ctx) -> None:
    await ctx.fake.push_status(
        {"print_stats": {"state": "printing", "filename": "x.gcode", "print_duration": 60.0}}
    )
    tracker = ctx.app.state.printer_connection.tracker
    for _ in range(200):
        if tracker.state == PrinterState.PRINTING:
            break
        await asyncio.sleep(0.01)
    resp = await ctx.reprint()
    assert resp.status_code == 409
    assert resp.json()["code"] == "printer_busy"
    assert ctx.started() == []


async def test_start_failure(ctx: Ctx) -> None:
    ctx.fake.responses[("POST", "/printer/print/start")] = (400, {"error": {"message": "nope"}})
    resp = await ctx.reprint()
    assert resp.status_code == 502
    assert resp.json()["code"] == "start_failed"


async def test_offline_when_not_configured(tmp_path: Path) -> None:
    app = create_app(Settings(data_dir=tmp_path / "data", moonraker_url=None))  # type: ignore[arg-type]
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client,
    ):
        resp = await client.post("/api/history/0A/reprint", json={"confirmed": OK})
    assert resp.status_code == 503
    assert resp.json()["code"] == "printer_offline"
