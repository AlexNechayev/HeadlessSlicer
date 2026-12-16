import socket

import pytest
from fake_moonraker import FakeMoonraker

from headlessslicer.config import Settings
from headlessslicer.moonraker import (
    KlippyNotReadyError,
    MoonrakerAPIError,
    MoonrakerClient,
    MoonrakerTimeoutError,
    MoonrakerUnreachableError,
    SpoolmanError,
    client_from_settings,
)

pytestmark = pytest.mark.anyio


async def test_server_info_is_typed(fake: FakeMoonraker) -> None:
    async with MoonrakerClient(fake.url) as client:
        info = await client.server_info()

    assert info.klippy_connected is True
    assert info.klippy_state == "ready"
    assert info.spoolman_available
    assert "x-api-key" not in fake.requests[0].headers


async def test_api_key_header_sent(fake_with_key: FakeMoonraker) -> None:
    async with MoonrakerClient(fake_with_key.url, api_key="test-key") as client:
        await client.server_info()

    assert fake_with_key.requests[0].headers["x-api-key"] == "test-key"


async def test_api_key_from_settings(fake_with_key: FakeMoonraker, tmp_path) -> None:
    settings = Settings(
        data_dir=tmp_path, moonraker_url=fake_with_key.url, moonraker_api_key="test-key"
    )
    async with client_from_settings(settings) as client:
        assert (await client.server_info()).klippy_state == "ready"


async def test_missing_api_key_maps_to_api_error(fake_with_key: FakeMoonraker) -> None:
    async with MoonrakerClient(fake_with_key.url) as client:
        with pytest.raises(MoonrakerAPIError) as excinfo:
            await client.server_info()

    assert excinfo.value.status == 401
    assert excinfo.value.message == "Unauthorized"
    assert not isinstance(excinfo.value, KlippyNotReadyError)


async def test_http_error_carries_moonraker_message(fake: FakeMoonraker) -> None:
    fake.responses[("POST", "/printer/print/start")] = (
        400,
        {"error": {"code": 400, "message": "File not found: x.gcode", "traceback": ""}},
    )
    async with MoonrakerClient(fake.url) as client:
        with pytest.raises(MoonrakerAPIError, match="File not found: x.gcode") as excinfo:
            await client.start_print("x.gcode")

    assert excinfo.value.status == 400
    assert excinfo.value.message == "File not found: x.gcode"


async def test_klippy_not_ready_maps_to_typed_error(fake: FakeMoonraker) -> None:
    fake.klippy_state = "disconnected"
    async with MoonrakerClient(fake.url) as client:
        with pytest.raises(KlippyNotReadyError, match="Klippy Host not connected"):
            await client.query_objects({"print_stats": None})


async def test_klippy_not_ready_detected_by_message(fake: FakeMoonraker) -> None:
    fake.responses[("POST", "/printer/print/start")] = (
        400,
        {"error": {"code": 400, "message": "Printer is shutdown"}},
    )
    async with MoonrakerClient(fake.url) as client:
        with pytest.raises(KlippyNotReadyError):
            await client.start_print("a.gcode")


async def test_unreachable() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]  # closed again before the request
    async with MoonrakerClient(f"http://127.0.0.1:{port}", timeout=2) as client:
        with pytest.raises(MoonrakerUnreachableError):
            await client.server_info()


async def test_timeout(fake: FakeMoonraker) -> None:
    fake.http_delay = 1.0
    async with MoonrakerClient(fake.url, timeout=0.1) as client:
        with pytest.raises(MoonrakerTimeoutError):
            await client.server_info()


async def test_upload_multipart_shape(fake: FakeMoonraker) -> None:
    async with MoonrakerClient(fake.url) as client:
        result = await client.upload_file(
            "benchy_0.2mm_PLA_20261215-1000.gcode", b"G28\n", path="headlessslicer/"
        )

    request = fake.requests[-1]
    assert (request.method, request.path) == ("POST", "/server/files/upload")
    assert request.headers["content-type"].startswith("multipart/form-data")
    assert request.form == {"root": "gcodes", "path": "headlessslicer", "print": "false"}
    assert request.files["file"][:2] == ("benchy_0.2mm_PLA_20261215-1000.gcode", b"G28\n")
    assert result.item.path == "headlessslicer/benchy_0.2mm_PLA_20261215-1000.gcode"
    assert result.item.root == "gcodes"
    assert result.print_started is False


async def test_upload_error_message(fake: FakeMoonraker) -> None:
    fake.responses[("POST", "/server/files/upload")] = (
        507,
        {"error": {"code": 507, "message": "Insufficient disk space"}},
    )
    async with MoonrakerClient(fake.url) as client:
        with pytest.raises(MoonrakerAPIError, match="Insufficient disk space"):
            await client.upload_file("a.gcode", b"x", path="headlessslicer")


async def test_start_print_sends_filename(fake: FakeMoonraker) -> None:
    fake.responses[("POST", "/printer/print/start")] = (200, {"result": "ok"})
    async with MoonrakerClient(fake.url) as client:
        await client.start_print("headlessslicer/a b.gcode")

    assert fake.requests[-1].query == "filename=headlessslicer%2Fa+b.gcode"


async def test_query_objects(fake: FakeMoonraker) -> None:
    async with MoonrakerClient(fake.url) as client:
        result = await client.query_objects(
            {"print_stats": None, "extruder": ["temperature", "target"]}
        )

    assert fake.requests[-1].query == "print_stats&extruder=temperature,target"
    assert result.status["print_stats"]["state"] == "standby"
    assert result.eventtime == 5.0


async def test_printer_info(fake: FakeMoonraker) -> None:
    fake.responses[("GET", "/printer/info")] = (
        200,
        {"result": {"state": "shutdown", "state_message": "MCU 'mcu' shutdown", "hostname": "p"}},
    )
    async with MoonrakerClient(fake.url) as client:
        info = await client.printer_info()

    assert info.state == "shutdown"
    assert info.state_message == "MCU 'mcu' shutdown"


JOB = {
    "job_id": "000001",
    "exists": True,
    "end_time": 1700003600.0,
    "filament_used": 1234.5,
    "filename": "headlessslicer/benchy.gcode",
    "metadata": {
        "size": 1000,
        "slicer": "OrcaSlicer",
        "estimated_time": 3500,
        "filament_weight_total": 12.3,
        "thumbnails": [
            {"width": 300, "height": 300, "size": 9000, "relative_path": ".thumbs/b.png"}
        ],
    },
    "print_duration": 3400.0,
    "status": "completed",
    "start_time": 1700000000.0,
    "total_duration": 3600.0,
    "user": "_TRUSTED_USER_",
}


async def test_history(fake: FakeMoonraker) -> None:
    fake.responses[("GET", "/server/history/list")] = (
        200,
        {"result": {"count": 1, "jobs": [JOB]}},
    )
    fake.responses[("GET", "/server/history/job")] = (200, {"result": {"job": JOB}})
    async with MoonrakerClient(fake.url) as client:
        history = await client.list_history(limit=10)
        job = await client.history_job("000001")

    assert history.count == 1
    assert history.jobs[0].metadata.thumbnails[0].relative_path == ".thumbs/b.png"
    assert job.status == "completed"
    assert job.exists
    assert fake.requests[-2].query == "limit=10&start=0&order=desc"
    assert fake.requests[-1].query == "uid=000001"


async def test_files(fake: FakeMoonraker) -> None:
    fake.responses[("GET", "/server/files/list")] = (
        200,
        {"result": [{"path": "headlessslicer/a.gcode", "modified": 1.0, "size": 3}]},
    )
    fake.responses[("GET", "/server/files/metadata")] = (
        200,
        {"result": {**JOB["metadata"], "filename": "headlessslicer/a.gcode", "layer_count": 50}},
    )
    async with MoonrakerClient(fake.url) as client:
        files = await client.list_files()
        metadata = await client.file_metadata("headlessslicer/a.gcode")

    assert files[0].path == "headlessslicer/a.gcode"
    assert metadata.layer_count == 50
    assert metadata.filament_weight_total == 12.3
    assert fake.requests[-2].query == "root=gcodes"


SPOOL = {
    "id": 3,
    "filament": {
        "id": 7,
        "name": "PLA Basic",
        "material": "PLA",
        "color_hex": "1A1A1A",
        "vendor": {"id": 1, "name": "Bambu"},
    },
    "remaining_weight": 640.5,
    "used_weight": 359.5,
}


async def test_spoolman(fake: FakeMoonraker) -> None:
    fake.responses[("GET", "/server/spoolman/spool_id")] = (200, {"result": {"spool_id": 3}})
    fake.responses[("POST", "/server/spoolman/spool_id")] = (200, {"result": {"spool_id": 4}})
    fake.responses[("POST", "/server/spoolman/proxy")] = (
        200,
        {"result": {"response": SPOOL, "error": None}},
    )
    async with MoonrakerClient(fake.url) as client:
        assert await client.get_spool_id() == 3
        assert await client.set_spool_id(4) == 4
        set_body = fake.requests[-1].json
        spool = await client.get_spool(3)

    assert set_body == {"spool_id": 4}
    assert fake.requests[-1].json == {
        "request_method": "GET",
        "path": "/v1/spool/3",
        "use_v2_response": True,
    }
    assert spool.filament.material == "PLA"
    assert spool.filament.vendor is not None and spool.filament.vendor.name == "Bambu"
    assert spool.remaining_weight == 640.5


async def test_spoolman_proxy_error(fake: FakeMoonraker) -> None:
    fake.responses[("POST", "/server/spoolman/proxy")] = (
        200,
        {"result": {"response": None, "error": {"status_code": 404, "message": "No spool"}}},
    )
    async with MoonrakerClient(fake.url) as client:
        with pytest.raises(SpoolmanError, match="No spool") as excinfo:
            await client.get_spool(99)

    assert excinfo.value.status == 404
