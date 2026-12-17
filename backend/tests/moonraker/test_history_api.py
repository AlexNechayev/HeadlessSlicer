from pathlib import Path
from typing import Any

import pytest
from fake_moonraker import FakeMoonraker
from httpx import ASGITransport, AsyncClient

from headlessslicer.config import Settings
from headlessslicer.main import create_app

pytestmark = pytest.mark.anyio

THUMB = {"width": 300, "height": 300, "size": 3, "relative_path": ".thumbs/a-300x300.png"}
SMALL = {"width": 32, "height": 32, "size": 3, "relative_path": ".thumbs/a-32x32.png"}


def job(uid: str, filename: str, *, status: str = "completed", thumbs: bool = True) -> dict:
    return {
        "job_id": uid,
        "filename": filename,
        "status": status,
        "start_time": 1000.0 + int(uid, 16),
        "end_time": 2000.0,
        "print_duration": 900.0,
        "total_duration": 950.0,
        "filament_used": 500.0,
        "exists": True,
        "metadata": {
            "slicer": "OrcaSlicer",
            "layer_height": 0.2,
            "estimated_time": 880,
            "object_height": 20.0,
            "filament_total": 1000.0,
            "filament_weight_total": 3.0,
            "thumbnails": [SMALL, THUMB] if thumbs else [],
        },
    }


JOBS = [
    job("0A", "headlessslicer/benchy.gcode"),
    job("0B", "other/cube.gcode", status="klippy_shutdown", thumbs=False),
    job("0C", "headlessslicer/gone.gcode", status="cancelled"),
    job("0D", "headlessslicer/sub/vase.gcode"),
]


def setup(fake: FakeMoonraker) -> None:
    fake.responses[("GET", "/server/files/list")] = (
        200,
        {
            "result": [
                {"path": "headlessslicer/benchy.gcode", "modified": 1.0, "size": 5},
                {"path": "other/cube.gcode", "modified": 1.0, "size": 5},
                {"path": "headlessslicer/sub/vase.gcode", "modified": 1.0, "size": 5},
            ]
        },
    )
    fake.responses[("GET", "/server/history/list")] = (
        200,
        {"result": {"count": len(JOBS), "jobs": JOBS}},
    )
    fake.responses[("GET", "/server/history/job")] = (200, {"result": {"job": JOBS[0]}})
    fake.responses[("GET", "/server/files/metadata")] = (
        200,
        {"result": {"filename": "headlessslicer/benchy.gcode", "thumbnails": [SMALL, THUMB]}},
    )
    fake.raw_files["headlessslicer/.thumbs/a-300x300.png"] = b"BIG"
    fake.raw_files["headlessslicer/.thumbs/a-32x32.png"] = b"small"


async def get(app: Any, path: str) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as ac:
        return await ac.get(path)


def make_app(tmp_path: Path, url: str | None) -> Any:
    return create_app(Settings(data_dir=tmp_path / "data", moonraker_url=url))  # type: ignore[arg-type]


async def test_list_all(fake: FakeMoonraker, tmp_path: Path) -> None:
    setup(fake)
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        r = await get(app, "/api/history")
    assert r.status_code == 200
    body = r.json()
    assert (body["total"], body["limit"], body["offset"]) == (4, 50, 0)
    first = body["jobs"][0]
    assert first["id"] == "0A"
    assert first["display_name"] == "benchy"
    assert first["status"] == "completed"
    assert first["filament_used_mm"] == 500.0
    assert first["filament_used_g"] == 1.5
    assert first["file_exists"] is True
    assert first["thumbnail_url"] == "/api/history/thumbnail?path=headlessslicer/benchy.gcode"
    by_id = {j["id"]: j for j in body["jobs"]}
    assert by_id["0B"]["thumbnail_url"] is None
    assert by_id["0B"]["status"] == "error"
    assert by_id["0C"]["file_exists"] is False
    assert by_id["0D"]["file_exists"] is True
    # one bulk file listing, not one call per job
    assert sum(1 for q in fake.requests if q.path == "/server/files/list") == 1


async def test_list_pagination_passed_to_moonraker(fake: FakeMoonraker, tmp_path: Path) -> None:
    setup(fake)
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        r = await get(app, "/api/history?limit=2&offset=1")
        bad = await get(app, "/api/history?limit=0")
    assert r.json()["limit"] == 2 and r.json()["offset"] == 1
    query = next(q.query for q in fake.requests if q.path == "/server/history/list")
    assert "limit=2" in query and "start=1" in query
    assert bad.status_code == 422


async def test_list_source_filter(fake: FakeMoonraker, tmp_path: Path) -> None:
    setup(fake)
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        r = await get(app, "/api/history?source=headlessslicer")
        r2 = await get(app, "/api/history?source=headlessslicer&limit=1&offset=1")
    assert [j["id"] for j in r.json()["jobs"]] == ["0A", "0C", "0D"]
    assert r.json()["total"] == 3
    assert [j["id"] for j in r2.json()["jobs"]] == ["0C"]
    assert r2.json()["total"] == 3


async def test_detail(fake: FakeMoonraker, tmp_path: Path) -> None:
    setup(fake)
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        r = await get(app, "/api/history/0A")
    body = r.json()
    assert r.status_code == 200
    assert body["id"] == "0A" and body["file_exists"] is True
    assert body["metadata"]["layer_height"] == 0.2
    assert body["metadata"]["slicer"] == "OrcaSlicer"
    assert body["metadata"]["object_height"] == 20.0
    assert body["metadata"]["estimated_time"] == 880


async def test_detail_unknown(fake: FakeMoonraker, tmp_path: Path) -> None:
    setup(fake)
    fake.responses[("GET", "/server/history/job")] = (200, {"result": {"job": None}})
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        r = await get(app, "/api/history/FF")
    assert r.status_code == 404 and r.json()["code"] == "job_not_found"


async def test_thumbnail_largest(fake: FakeMoonraker, tmp_path: Path) -> None:
    setup(fake)
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        r = await get(app, "/api/history/thumbnail?path=headlessslicer/benchy.gcode")
    assert r.status_code == 200
    assert r.content == b"BIG"
    assert r.headers["content-type"] == "image/png"
    assert "max-age" in r.headers["cache-control"]


async def test_thumbnail_none(fake: FakeMoonraker, tmp_path: Path) -> None:
    setup(fake)
    fake.responses[("GET", "/server/files/metadata")] = (200, {"result": {"thumbnails": []}})
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        r = await get(app, "/api/history/thumbnail?path=headlessslicer/benchy.gcode")
    assert r.status_code == 404 and r.json()["code"] == "thumbnail_not_found"


@pytest.mark.parametrize(
    "path",
    [
        "../etc/passwd",
        "headlessslicer/../../x.gcode",
        "/etc/passwd",
        "a//b.gcode",
        "%2e%2e/x.gcode",
        "a/./b.gcode",
        "a\\b.gcode",
        "~/x.gcode",
        "",
    ],
)
async def test_thumbnail_rejects_bad_paths(fake: FakeMoonraker, tmp_path: Path, path: str) -> None:
    setup(fake)
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        r = await get(app, f"/api/history/thumbnail?path={path}")
    assert r.status_code == 400 and r.json()["code"] == "invalid_path"
    assert not [q for q in fake.requests if q.path.startswith("/server/files/")]


async def test_thumbnail_relative_path_traversal_blocked(
    fake: FakeMoonraker, tmp_path: Path
) -> None:
    setup(fake)
    evil = {"width": 9, "height": 9, "relative_path": "../../secret.png"}
    fake.responses[("GET", "/server/files/metadata")] = (200, {"result": {"thumbnails": [evil]}})
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        r = await get(app, "/api/history/thumbnail?path=headlessslicer/benchy.gcode")
    assert r.status_code == 404
    assert not [q for q in fake.requests if "secret" in q.path]


async def test_totals(fake: FakeMoonraker, tmp_path: Path) -> None:
    fake.responses[("GET", "/server/history/totals")] = (
        200,
        {"result": {"job_totals": {"total_jobs": 7, "total_print_time": 12.5}}},
    )
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        r = await get(app, "/api/history/totals")
    assert r.json() == {"total_jobs": 7, "total_print_time": 12.5}


async def test_not_configured(tmp_path: Path) -> None:
    app = make_app(tmp_path, None)
    async with app.router.lifespan_context(app):
        for path in ("/api/history", "/api/history/0A", "/api/history/thumbnail?path=a.gcode"):
            r = await get(app, path)
            assert r.status_code == 503
            assert r.json()["code"] == "printer_offline"
            assert r.json()["message"]


async def test_unreachable(tmp_path: Path) -> None:
    app = make_app(tmp_path, "http://127.0.0.1:9")
    async with app.router.lifespan_context(app):
        r = await get(app, "/api/history")
    assert r.status_code == 503 and r.json()["code"] == "printer_offline"


async def test_file_listing_failure_falls_back_to_moonraker_flag(
    fake: FakeMoonraker, tmp_path: Path
) -> None:
    setup(fake)
    fake.responses[("GET", "/server/files/list")] = (500, {"error": {"code": 500, "message": "x"}})
    app = make_app(tmp_path, fake.url)
    async with app.router.lifespan_context(app):
        r = await get(app, "/api/history")
    assert r.status_code == 200
    assert all(j["file_exists"] for j in r.json()["jobs"])
