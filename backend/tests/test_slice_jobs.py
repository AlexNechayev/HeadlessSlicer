"""Slice job API (HS-20) against a fake slicer worker: the tests write the worker's files."""

import asyncio
import json
import os
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from headlessslicer.config import Settings
from headlessslicer.events import Event
from headlessslicer.profiles import ProfileService
from headlessslicer.slicejobs import JobBackground, cleanup_jobs
from model_fixtures import binary_stl

FIX = Path(__file__).parent / "fixtures" / "threemf"
BED250 = ["0x0", "250x0", "250x250", "0x250"]
OK_RESULT = {
    "ok": True,
    "exit_code": 0,
    "gcode": "slice/plate_1.gcode",
    "log": "slice/orca.log",
    "metadata": {
        "estimated_time_s": 3725,
        "estimated_time": "1h 2m 5s",
        "filament_mm": 4321.5,
        "filament_g": 12.9,
        "layer_height": 0.2,
        "layer_count": 150,
    },
    "warnings": ["thin wall"],
}


def make_profiles(data_dir: Path, printable_area: list[str] = BED250) -> str:
    set_id = "a" * 32
    root = data_dir / "profiles" / set_id
    files = {
        "machine": ("flat/machine.json", {"name": "M", "printable_area": printable_area}),
        "process": ("flat/process/fast.json", {"name": "Fast", "layer_height": "0.2"}),
        "filament": ("flat/filament/pla.json", {"name": "PLA", "filament_type": "PLA"}),
    }
    presets = []
    for kind, (rel, data) in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(json.dumps(data))
        presets.append(
            {
                "type": kind,
                "name": data["name"],
                "file": rel,
                "system_name": data["name"],
                "chain": [],
                "provenance": {},
            }  # fmt: skip
        )
    manifest = {"version": 1, "id": set_id, "created_at": "t", "printer_vendor": "V",
                "warnings": [], "vendors": [], "presets": presets}  # fmt: skip
    (root / "manifest.json").write_text(json.dumps(manifest))
    return set_id


@pytest.fixture
async def active(app: FastAPI, client: AsyncClient, settings: Settings) -> None:
    await ProfileService(settings, app.state.db).activate(make_profiles(settings.data_dir))
    app.state.job_background.tracker.interval_s = 0.01


async def upload(client: AsyncClient, name: str, content: bytes) -> tuple[str, str]:
    resp = await client.post("/api/uploads", files={"files": (name, content)})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    return body["job_id"], body["files"][0]["id"]


def body(file_id: str, **extra) -> dict:
    return {"file_id": file_id, "process": "Fast", "filament": "PLA", **extra}


def job_dir(settings: Settings, job_id: str) -> Path:
    return settings.data_dir / "jobs" / job_id


def worker_writes(jdir: Path, **progress) -> None:
    (jdir / "slice-progress.json").write_text(
        json.dumps({"job_id": jdir.name, "elapsed_s": 1.0, "updated_at": "t", **progress})
    )


def worker_finishes(jdir: Path, result: dict) -> None:
    final = "done" if result["ok"] else "failed"
    worker_writes(jdir, state=final, queue_position=0, stage=final, percent=100)
    for name in ("gcode", "log"):
        if result.get(name):
            target = jdir / result[name]
            target.parent.mkdir(exist_ok=True)
            target.write_text(f"; fake {name}\n")
    (jdir / "slice-result.json").write_text(json.dumps({"job_id": jdir.name, **result}))


async def next_event(sub, type_: str) -> Event:
    async with asyncio.timeout(5):
        while (event := await sub.get()) is not None:
            if event.type == type_:
                return event
    raise AssertionError("bus closed")


def last_request(jdir: Path) -> dict:
    return json.loads((jdir / "slice-request.json").read_text())


@pytest.mark.anyio
async def test_stl_slice_end_to_end(client: AsyncClient, app: FastAPI, settings: Settings, active):
    job_id, file_id = await upload(client, "cube.stl", binary_stl())
    jdir = job_dir(settings, job_id)
    overrides = {"supports": "tree", "brim": "auto", "infill": 30, "bed_type": "Cool Plate"}
    async with app.state.event_bus.subscribe() as sub:
        resp = await client.post(
            f"/api/jobs/{job_id}/slice", json=body(file_id, overrides=overrides)
        )
        assert resp.status_code == 202
        assert resp.json() == {"job_id": job_id, "state": "queued", "queue_position": 1}

        request = last_request(jdir)
        assert request["model"] == "source/cube.stl" and "args" not in request
        assert request["machine"].endswith("flat/machine.json")
        assert request["filaments"][0].endswith("flat/filament/pla.json")
        derived = json.loads((jdir / "process.json").read_text())
        assert derived["layer_height"] == "0.2" and derived["enable_support"] == "1"
        assert (
            derived["sparse_infill_density"] == "30%" and derived["curr_bed_type"] == "Cool Plate"
        )

        queued = (await client.get(f"/api/jobs/{job_id}/slice")).json()
        assert queued["state"] == "queued" and "gcode_url" not in queued
        assert (await client.get(f"/api/jobs/{job_id}/gcode")).status_code == 404

        worker_writes(jdir, state="running", queue_position=0, stage="slicing", percent=40)
        running = await next_event(sub, "slice.progress")
        while running.data["state"] != "running":
            running = await next_event(sub, "slice.progress")
        assert running.data["stage"] == "slicing" and running.data["percent"] == 40
        assert (await client.get(f"/api/jobs/{job_id}/slice")).json()["percent"] == 40

        worker_finishes(jdir, OK_RESULT)
        done = await next_event(sub, "slice.done")
    assert done.data["job_id"] == job_id and done.data["ok"] is True
    assert done.data["metadata"]["layer_count"] == 150

    result = (await client.get(f"/api/jobs/{job_id}/slice")).json()
    assert (
        result["state"] == "done" and result["ok"] is True and result["warnings"] == ["thin wall"]
    )
    assert (
        result["metadata"]["filament_g"] == 12.9 and result["metadata"]["estimated_time_s"] == 3725
    )
    assert result["gcode_url"] == f"/api/jobs/{job_id}/gcode"
    assert result["log_url"] == f"/api/jobs/{job_id}/log" and "thumbnail_url" not in result
    gcode = await client.get(result["gcode_url"])
    assert gcode.status_code == 200 and gcode.text == "; fake gcode\n"
    assert 'filename="cube.gcode"' in gcode.headers["content-disposition"]
    assert (await client.get(result["log_url"])).text == "; fake log\n"
    assert (await client.get(f"/api/jobs/{job_id}/thumbnail")).status_code == 404

    # slicing again is allowed once the first slice ended; stale outcome files are cleared
    again = await client.post(f"/api/jobs/{job_id}/slice", json=body(file_id))
    assert again.status_code == 202
    assert (await client.get(f"/api/jobs/{job_id}/slice")).json()["state"] == "queued"


@pytest.mark.anyio
async def test_project_3mf_plate_and_thumbnail(client: AsyncClient, settings: Settings, active):
    job_id, file_id = await upload(client, "multi.3mf", (FIX / "bambu_multiplate.3mf").read_bytes())
    resp = await client.post(f"/api/jobs/{job_id}/slice", json=body(file_id, plate=2))
    assert resp.status_code == 202, resp.text
    jdir = job_dir(settings, job_id)
    request = last_request(jdir)
    assert request["model"] == "prepared.3mf" and (jdir / "prepared.3mf").is_file()
    assert request["args"][-2:] == ["--slice", "2"] and "--allow-newer-file" in request["args"]
    assert request["thumbnail_png"] == "thumbs/plate_2.png"

    worker_finishes(jdir, {**OK_RESULT, "gcode": "slice/plate_2.gcode"})
    result = (await client.get(f"/api/jobs/{job_id}/slice")).json()
    assert result["plate"] == 2 and result["gcode_url"]
    thumb = await client.get(result["thumbnail_url"])
    assert thumb.status_code == 200 and thumb.content.startswith(b"\x89PNG")
    assert thumb.headers["content-type"] == "image/png"


@pytest.mark.anyio
async def test_failure_is_mapped_and_published(
    client: AsyncClient, app: FastAPI, settings: Settings, active
):
    job_id, file_id = await upload(client, "cube.stl", binary_stl())
    jdir = job_dir(settings, job_id)
    async with app.state.event_bus.subscribe() as sub:
        await client.post(f"/api/jobs/{job_id}/slice", json=body(file_id))
        worker_finishes(
            jdir,
            {"ok": False, "error_code": "object_too_large", "error": "Too big for the bed.",
             "log": "slice/orca.log", "log_tail": ["line 1", "line 2"]},
        )  # fmt: skip
        failed = await next_event(sub, "slice.failed")
    assert failed.data["error"] == {"code": "object_too_large", "message": "Too big for the bed."}
    result = (await client.get(f"/api/jobs/{job_id}/slice")).json()
    assert result["state"] == "failed" and result["ok"] is False
    assert result["error"]["code"] == "object_too_large" and result["log_tail"] == [
        "line 1",
        "line 2",
    ]
    assert "gcode_url" not in result and "metadata" not in result
    assert (await client.get(result["log_url"])).status_code == 200
    assert (await client.get(f"/api/jobs/{job_id}/gcode")).status_code == 404


@pytest.mark.anyio
async def test_request_errors(client: AsyncClient, settings: Settings):
    job_id, file_id = await upload(client, "cube.stl", binary_stl())
    url = f"/api/jobs/{job_id}/slice"
    no_profiles = await client.post(url, json=body(file_id))
    assert no_profiles.status_code == 409 and no_profiles.json()["code"] == "no_active_profiles"
    assert (await client.get(url)).json()["code"] == "slice_not_found"

    await ProfileService(settings, client._transport.app.state.db).activate(  # type: ignore[attr-defined]
        make_profiles(settings.data_dir)
    )

    async def code(resp, status: int) -> str:
        assert resp.status_code == status, resp.text
        return resp.json()["code"]

    assert await code(await client.post(url, json=body("nope")), 404) == "file_not_found"
    assert (
        await code(await client.post(url, json={**body(file_id), "process": "x"}), 404)
        == "preset_not_found"
    )
    assert (
        await code(await client.post(url, json={**body(file_id), "filament": "x"}), 404)
        == "preset_not_found"
    )
    missing = f"/api/jobs/{'0' * 32}/slice"
    assert await code(await client.post(missing, json=body(file_id)), 404) == "job_not_found"
    assert await code(await client.get("/api/jobs/not-an-id/slice"), 404) == "job_not_found"
    bad = await client.post(url, json=body(file_id, overrides={"infill": 500}))
    assert bad.status_code == 422
    # in progress: a second submit is refused until the worker has a result
    assert (await client.post(url, json=body(file_id))).status_code == 202
    assert await code(await client.post(url, json=body(file_id)), 409) == "slice_in_progress"


@pytest.mark.anyio
async def test_unsupported_file(client: AsyncClient, active):
    resp = await client.post(
        "/api/uploads", files={"files": ("part.step", b"ISO-10303-21;\nEND;\n")}
    )
    job_id, file_id = resp.json()["job_id"], resp.json()["files"][0]["id"]
    assert resp.json()["files"][0]["supported"] is False
    err = await client.post(f"/api/jobs/{job_id}/slice", json=body(file_id))
    assert err.status_code == 422 and err.json()["code"] == "unsupported_file"


@pytest.mark.anyio
async def test_plate_errors(client: AsyncClient, settings: Settings, active, app: FastAPI):
    job_id, file_id = await upload(client, "multi.3mf", (FIX / "bambu_multiplate.3mf").read_bytes())
    url = f"/api/jobs/{job_id}/slice"
    gone = await client.post(url, json=body(file_id, plate=9))
    assert gone.status_code == 404 and gone.json()["code"] == "plate_not_found"

    wide_id, wide_file = await upload(client, "w.3mf", (FIX / "bambu_wide_layout.3mf").read_bytes())
    wide_url = f"/api/jobs/{wide_id}/slice"
    nofit = await client.post(wide_url, json=body(wide_file))
    assert nofit.status_code == 422 and nofit.json()["code"] == "plate_does_not_fit"
    assert nofit.json()["recommendation"] == "arrange"
    assert not (job_dir(settings, wide_id) / "slice-request.json").exists()
    retry = await client.post(wide_url, json=body(wide_file, arrange=True))
    assert retry.status_code == 202
    assert last_request(job_dir(settings, wide_id))["args"][-2:] == ["--arrange", "1"]

    await ProfileService(settings, app.state.db).activate(
        make_profiles(settings.data_dir, ["0x0", "12x0", "12x12", "0x12"])
    )
    tiny = await client.post(url, json=body(file_id, plate=1))
    assert tiny.status_code == 422 and tiny.json()["code"] == "object_too_large"


@pytest.mark.anyio
async def test_result_paths_are_confined_to_the_job(
    client: AsyncClient, settings: Settings, active, tmp_path: Path
):
    job_id, file_id = await upload(client, "cube.stl", binary_stl())
    await client.post(f"/api/jobs/{job_id}/slice", json=body(file_id))
    jdir = job_dir(settings, job_id)
    secret = settings.data_dir / "secret.txt"
    secret.write_text("secret")
    worker_finishes(
        jdir, {"ok": True, "gcode": "../../secret.txt", "log": str(secret), "metadata": {}}
    )
    result = (await client.get(f"/api/jobs/{job_id}/slice")).json()
    assert "gcode_url" not in result and "log_url" not in result
    assert (await client.get(f"/api/jobs/{job_id}/gcode")).status_code == 404
    assert (await client.get(f"/api/jobs/{job_id}/log")).status_code == 404


# ---- cleanup and lifecycle -------------------------------------------------------------


def old_job(data_dir: Path, name: str, age_h: float, now: float, files: dict | None = None) -> Path:
    job = data_dir / "jobs" / name
    (job / "source").mkdir(parents=True)
    for fname, text in (files or {}).items():
        (job / fname).write_text(text)
    when = now - age_h * 3600
    for path in [*job.rglob("*"), job]:
        os.utime(path, (when, when))
    return job


REQ = "slice-request.json"
RUNNING = '{"state": "running"}'


def test_cleanup_deletes_only_old_idle_jobs(tmp_path: Path):
    now = 2_000_000_000.0
    ids = [c * 32 for c in "abcdefg"]
    fresh = old_job(tmp_path, ids[0], 1, now)
    old = old_job(tmp_path, ids[1], 25, now, {"ingest.json": "{}"})
    queued = old_job(tmp_path, ids[2], 30, now, {"slice-request.json": "{}"})
    running = old_job(tmp_path, ids[3], 30, now, {REQ: "{}", "slice-progress.json": RUNNING})
    finished = old_job(tmp_path, ids[4], 30, now, {REQ: "{}", "slice-result.json": "{}"})
    abandoned = old_job(tmp_path, ids[5], 7 * 24, now, {"slice-request.json": "{}"})
    touched = old_job(tmp_path, ids[6], 30, now, {"slice-result.json": "{}"})
    os.utime(touched / "slice-result.json", (now - 3600, now - 3600))  # recent activity
    for job in (queued, running):  # the dir is old, but the slice was requested an hour ago
        os.utime(job / "slice-request.json", (now - 3600, now - 3600))
        os.utime(job / "source", (now - 3600, now - 3600))
    stranger = tmp_path / "jobs" / "not-a-job"
    stranger.mkdir()
    os.utime(stranger, (0, 0))

    deleted = cleanup_jobs(tmp_path, 24 * 3600, clock=lambda: now)
    assert sorted(deleted) == sorted([ids[1], ids[4], ids[5]])
    assert all(p.exists() for p in (fresh, queued, running, touched, stranger))
    assert not any(p.exists() for p in (old, finished, abandoned))
    assert cleanup_jobs(tmp_path / "missing", 1) == []


@pytest.mark.anyio
async def test_startup_sweeps_and_recovers_and_shutdown_cancels(app: FastAPI, settings: Settings):
    import time

    now = time.time()
    stale = old_job(settings.data_dir, "1" * 32, 48, now, {"ingest.json": "{}"})
    flight = old_job(settings.data_dir, "2" * 32, 0.1, now, {"slice-request.json": "{}"})
    async with app.router.lifespan_context(app):
        background: JobBackground = app.state.job_background
        for _ in range(100):
            if not stale.exists():
                break
            await asyncio.sleep(0.02)
        assert not stale.exists() and flight.exists()
        assert background.tracker.watching() == {flight.name}  # recovered after "restart"
        background.tracker.interval_s = 0.01
        async with app.state.event_bus.subscribe() as sub:
            worker_finishes(flight, OK_RESULT)
            assert (await next_event(sub, "slice.done")).data["job_id"] == flight.name
        flight2 = old_job(settings.data_dir, "3" * 32, 0.1, now, {"slice-request.json": "{}"})
        background.tracker.watch(
            __import__("headlessslicer.ingest.jobs", fromlist=["Job"]).Job(flight2.name, flight2)
        )
        assert background.tracker.watching() == {flight2.name}
    assert background.tracker.watching() == set()  # cancelled cleanly on shutdown


@pytest.mark.anyio
async def test_watcher_ends_when_job_is_deleted(app: FastAPI, settings: Settings, active, client):
    job_id, file_id = await upload(client, "cube.stl", binary_stl())
    await client.post(f"/api/jobs/{job_id}/slice", json=body(file_id))
    tracker = app.state.job_background.tracker
    assert tracker.watching() == {job_id}
    assert (await client.delete(f"/api/jobs/{job_id}")).status_code == 204
    for _ in range(100):
        if not tracker.watching():
            break
        await asyncio.sleep(0.02)
    assert tracker.watching() == set()


@pytest.mark.anyio
async def test_model_endpoint_serves_the_upload(client: AsyncClient):
    data = binary_stl(3)
    job_id, file_id = await upload(client, "cube.stl", data)
    resp = await client.get(f"/api/jobs/{job_id}/files/{file_id}/model")
    assert resp.status_code == 200
    assert resp.content == data
    assert resp.headers["content-type"].startswith("model/stl")


@pytest.mark.anyio
async def test_model_endpoint_rejects_unknown_and_unsafe_ids(client: AsyncClient):
    job_id, file_id = await upload(client, "cube.stl", binary_stl(3))
    assert (await client.get(f"/api/jobs/{job_id}/files/nope/model")).status_code == 404
    assert (await client.get(f"/api/jobs/{'0' * 32}/files/{file_id}/model")).status_code == 404
    assert (await client.get(f"/api/jobs/..%2F..%2Fx/files/{file_id}/model")).status_code == 404


@pytest.mark.anyio
async def test_model_endpoint_size_limit(client: AsyncClient, monkeypatch: pytest.MonkeyPatch):
    from headlessslicer.api import models

    job_id, file_id = await upload(client, "cube.stl", binary_stl(3))
    monkeypatch.setattr(models, "MAX_VIEW_BYTES", 10)
    resp = await client.get(f"/api/jobs/{job_id}/files/{file_id}/model")
    assert resp.status_code == 413


@pytest.mark.anyio
async def test_profiles_bed(client: AsyncClient, active, app: FastAPI, settings: Settings):
    assert (await client.get("/api/profiles/bed")).json() == {
        "x0": 0, "y0": 0, "width": 250, "depth": 250, "height": None,
    }  # fmt: skip
    flat = settings.data_dir / "profiles" / ("a" * 32) / "flat" / "machine.json"
    flat.write_text(json.dumps({"name": "M", "printable_area": BED250, "printable_height": "300"}))
    assert (await client.get("/api/profiles/bed")).json()["height"] == 300


@pytest.mark.anyio
async def test_profiles_bed_without_profiles(client: AsyncClient):
    resp = await client.get("/api/profiles/bed")
    assert resp.status_code == 404
    assert resp.json()["code"] == "not_found"
