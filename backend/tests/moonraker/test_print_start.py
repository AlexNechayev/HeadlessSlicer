import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fake_moonraker import FakeMoonraker
from httpx import ASGITransport, AsyncClient

from headlessslicer.config import Settings
from headlessslicer.main import create_app
from headlessslicer.moonraker import MoonrakerClient, PrinterState
from headlessslicer.printstart import gcode_name, sanitize_part
from model_fixtures import binary_stl

pytestmark = pytest.mark.anyio

OK = {"bed_clear": True, "filament_loaded": True, "plate_ok": True}


class Ctx:
    def __init__(self, app: Any, client: AsyncClient, fake: FakeMoonraker, job_id: str) -> None:
        self.app, self.client, self.fake, self.job_id = app, client, fake, job_id

    async def print(self, **extra: Any):
        body = {"confirmed": OK, **extra}
        return await self.client.post(f"/api/jobs/{self.job_id}/print", json=body)

    async def state(self, state: PrinterState) -> None:
        tracker = self.app.state.printer_connection.tracker
        for _ in range(200):
            if tracker.state == state:
                return
            await asyncio.sleep(0.01)
        raise AssertionError(f"printer never reached {state}: {tracker.state}")

    def calls(self) -> list[tuple[str, str]]:
        return [
            (r.method, r.path)
            for r in self.fake.requests
            if r.path in ("/server/files/upload", "/printer/print/start", "/printer/objects/query")
        ]


def finish_slice(tmp_path: Path, job_id: str, ok: bool = True) -> None:
    jdir = tmp_path / "data" / "jobs" / job_id
    result = {"job_id": job_id, "ok": ok, "exit_code": 0 if ok else 1, "warnings": []}
    if ok:
        (jdir / "slice").mkdir(exist_ok=True)
        (jdir / "slice" / "plate_1.gcode").write_text("; gcode\nG1 X1\n")
        result["gcode"] = "slice/plate_1.gcode"
    (jdir / "slice-progress.json").write_text(
        json.dumps(
            {
                "job_id": job_id,
                "state": "done" if ok else "failed",
                "elapsed_s": 1.0,
                "updated_at": "t",
            }
        )  # fmt: skip
    )
    (jdir / "slice-result.json").write_text(json.dumps(result))
    (jdir / "slice-job.json").write_text(
        json.dumps({"model_name": "My Cube.stl", "process": "0.20mm Fast", "filament": "PLA Ü"})
    )


@pytest.fixture
async def ctx(fake: FakeMoonraker, tmp_path: Path) -> AsyncIterator[Ctx]:
    app = create_app(Settings(data_dir=tmp_path / "data", moonraker_url=fake.url))  # type: ignore[arg-type]
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client,
    ):
        resp = await client.post("/api/uploads", files={"files": ("cube.stl", binary_stl())})
        job_id = resp.json()["job_id"]
        finish_slice(tmp_path, job_id)
        c = Ctx(app, client, fake, job_id)
        await c.state(PrinterState.READY_IDLE)
        yield c


async def test_happy_path_order_and_names(ctx: Ctx) -> None:
    resp = await ctx.print()
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["started"] is True
    upload = next(r for r in ctx.fake.requests if r.path == "/server/files/upload")
    assert upload.form["root"] == "gcodes" and upload.form["path"] == "headlessslicer"
    assert upload.form["print"] == "false"
    name = upload.files["file"][0]
    assert name is not None and name.startswith("My-Cube_0-20mm-Fast_PLA-U_")
    assert name.endswith(".gcode") and "/" not in name
    assert upload.files["file"][1] == b"; gcode\nG1 X1\n"
    assert body["filename"] == f"headlessslicer/{name}"
    start = next(r for r in ctx.fake.requests if r.path == "/printer/print/start")
    assert start.query == f"filename=headlessslicer%2F{name}"
    # upload -> state re-check -> start
    paths = [p for _, p in ctx.calls()]
    up = paths.index("/server/files/upload")
    assert "/printer/objects/query" in paths[up : paths.index("/printer/print/start")]
    assert paths.index("/printer/print/start") > up


async def test_explicit_names_are_used(ctx: Ctx) -> None:
    resp = await ctx.print(model_name="Benchy", quality_name="Fine", filament_name="Galaxy Black")
    name = resp.json()["filename"]
    assert name.startswith("headlessslicer/Benchy_Fine_Galaxy-Black_")


@pytest.mark.parametrize(
    "confirmed",
    [
        {},
        {"bed_clear": True, "filament_loaded": True},
        {"bed_clear": True, "filament_loaded": False, "plate_ok": True},
        {"bed_clear": False, "filament_loaded": True, "plate_ok": True},
    ],
)
async def test_unchecked_checklist_is_rejected(ctx: Ctx, confirmed: dict[str, bool]) -> None:
    resp = await ctx.client.post(f"/api/jobs/{ctx.job_id}/print", json={"confirmed": confirmed})
    assert resp.status_code == 422
    assert resp.json()["code"] == "checklist_incomplete"
    resp = await ctx.client.post(f"/api/jobs/{ctx.job_id}/print", json={})
    assert resp.json()["code"] == "checklist_incomplete"
    assert ctx.calls() == []


@pytest.mark.parametrize("state", ["printing", "paused"])
async def test_busy_printer_is_blocked(ctx: Ctx, state: str) -> None:
    await ctx.fake.push_status(
        {
            "print_stats": {"state": state, "filename": "x.gcode", "print_duration": 600.0},
            "display_status": {"progress": 0.25},
        }  # fmt: skip
    )
    await ctx.state(PrinterState(state))
    resp = await ctx.print()
    assert resp.status_code == 409
    body = resp.json()
    assert body["code"] == "printer_busy"
    assert "25%" in body["message"] and "ETA 30m" in body["message"]
    assert body["printer"]["state"] == state and body["printer"]["progress"] == 0.25
    assert ctx.calls() == []


@pytest.mark.parametrize(
    ("diff", "state"),
    [
        ({"print_stats": {"state": "error", "message": "Heater fault"}}, PrinterState.ERROR),
        ({"webhooks": {"state": "shutdown", "state_message": "MCU lost"}}, PrinterState.SHUTDOWN),
    ],
)
async def test_error_states(ctx: Ctx, diff: dict, state: PrinterState) -> None:
    await ctx.fake.push_status(diff)
    await ctx.state(state)
    resp = await ctx.print()
    assert resp.status_code == 409 and resp.json()["code"] == "printer_error"
    assert ctx.calls() == []


async def test_finished_print_does_not_block(ctx: Ctx) -> None:
    await ctx.fake.push_status({"print_stats": {"state": "complete"}})
    await ctx.state(PrinterState.COMPLETE)
    assert (await ctx.print()).status_code == 202


async def test_offline_when_unconfigured(tmp_path: Path) -> None:
    app = create_app(Settings(data_dir=tmp_path / "data", moonraker_url=None))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client,
    ):
        job_id = (
            await client.post("/api/uploads", files={"files": ("c.stl", binary_stl())})
        ).json()["job_id"]
        finish_slice(tmp_path, job_id)
        resp = await client.post(f"/api/jobs/{job_id}/print", json={"confirmed": OK})
    assert resp.status_code == 503 and resp.json()["code"] == "printer_offline"


async def test_offline_when_moonraker_down(ctx: Ctx) -> None:
    await ctx.fake.drop_connections()
    ctx.fake.http_delay = 0
    # Tracker flips to offline once the socket drops, before it reconnects.
    tracker = ctx.app.state.printer_connection.tracker
    tracker.connected = False
    resp = await ctx.print()
    assert resp.status_code == 503 and resp.json()["code"] == "printer_offline"
    assert ctx.calls() == []


async def test_slice_requirements(ctx: Ctx, tmp_path: Path) -> None:
    resp = await ctx.client.post("/api/jobs/" + "f" * 32 + "/print", json={"confirmed": OK})
    assert resp.status_code == 404 and resp.json()["code"] == "job_not_found"
    jdir = tmp_path / "data" / "jobs" / ctx.job_id
    (jdir / "slice-result.json").unlink()
    (jdir / "slice-progress.json").write_text(
        json.dumps({"job_id": ctx.job_id, "state": "running", "elapsed_s": 1.0, "updated_at": "t"})
    )
    resp = await ctx.print()
    assert resp.status_code == 409 and resp.json()["code"] == "slice_not_ready"
    finish_slice(tmp_path, ctx.job_id, ok=False)
    resp = await ctx.print()
    assert resp.status_code == 409 and resp.json()["code"] == "slice_failed"
    (jdir / "slice-progress.json").unlink()
    (jdir / "slice-result.json").unlink()
    (jdir / "slice-request.json").unlink(missing_ok=True)
    resp = await ctx.print()
    assert resp.status_code == 404 and resp.json()["code"] == "slice_not_found"
    assert ctx.calls() == []


async def test_state_changes_during_upload(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    original = MoonrakerClient.upload_file

    async def upload_then_start_printing(self: MoonrakerClient, *args: Any, **kwargs: Any):
        result = await original(self, *args, **kwargs)
        ctx.fake.objects["print_stats"]["state"] = "printing"  # someone else started a print
        return result

    monkeypatch.setattr(MoonrakerClient, "upload_file", upload_then_start_printing)
    resp = await ctx.print()
    assert resp.status_code == 409 and resp.json()["code"] == "printer_busy"
    assert resp.json()["printer"]["state"] == "printing"
    assert any(r.path == "/server/files/upload" for r in ctx.fake.requests)
    assert not any(r.path == "/printer/print/start" for r in ctx.fake.requests)


async def test_upload_failure_shows_moonraker_message(ctx: Ctx) -> None:
    ctx.fake.responses[("POST", "/server/files/upload")] = (
        507,
        {"error": {"code": 507, "message": "Insufficient storage"}},
    )
    resp = await ctx.print()
    assert resp.status_code == 502
    assert resp.json()["code"] == "upload_failed"
    assert resp.json()["message"] == "Insufficient storage"
    assert not any(r.path == "/printer/print/start" for r in ctx.fake.requests)


async def test_start_failure_mentions_remaining_file(ctx: Ctx) -> None:
    ctx.fake.responses[("POST", "/printer/print/start")] = (
        400,
        {"error": {"code": 400, "message": "Unable to start: bed not homed"}},
    )
    resp = await ctx.print()
    assert resp.status_code == 502
    body = resp.json()
    assert body["code"] == "start_failed"
    assert "Unable to start: bed not homed" in body["message"]
    assert "remains on the printer" in body["message"]
    assert body["filename"].startswith("headlessslicer/")


async def test_double_submit_starts_once(ctx: Ctx) -> None:
    ctx.fake.http_delay = 0.05
    ctx.fake.responses[("POST", "/printer/print/start")] = (200, {"result": "ok"})
    a, b = await asyncio.gather(ctx.print(), ctx.print())
    assert sorted([a.status_code, b.status_code]) == [202, 409]
    loser = a if a.status_code == 409 else b
    assert loser.json()["code"] == "print_in_progress"
    starts = [r for r in ctx.fake.requests if r.path == "/printer/print/start"]
    uploads = [r for r in ctx.fake.requests if r.path == "/server/files/upload"]
    assert len(starts) == 1 and len(uploads) == 1


async def test_name_collision_gets_suffix(ctx: Ctx) -> None:
    first = (await ctx.print(model_name="m", quality_name="q", filament_name="f")).json()
    second = (await ctx.print(model_name="m", quality_name="q", filament_name="f")).json()
    assert first["filename"] != second["filename"]
    assert second["filename"].endswith("-2.gcode")


def test_filename_sanitising() -> None:
    from datetime import datetime

    now = datetime(2026, 3, 4, 5, 6)
    assert sanitize_part("../../etc/passwd", "x") == "etc-passwd"
    assert sanitize_part("Würfel ✓ v2", "x") == "Wurfel-v2"
    assert sanitize_part("日本語", "fallback") == "fallback"
    assert sanitize_part(None, "fb") == "fb"
    assert len(sanitize_part("a" * 200, "x")) == 40
    name = gcode_name("a/b\\c", "0.2 Fast", "PLA+", now)
    assert name == "a-b-c_0-2-Fast_PLA_20260304-0506.gcode"
