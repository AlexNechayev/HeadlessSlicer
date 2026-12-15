import json
import logging

import pytest
from httpx import AsyncClient

from headlessslicer.logging import JsonFormatter, request_id_var


def _record(**extra: object) -> logging.LogRecord:
    record = logging.makeLogRecord({"name": "headlessslicer.test", "levelname": "INFO"})
    record.msg, record.args = "sliced %s", ("benchy",)
    record.__dict__.update(extra)
    return record


def test_formats_record_as_json_with_extras() -> None:
    token = request_id_var.set("req-1")
    try:
        line = JsonFormatter().format(_record(job_id="j1", duration_ms=12.5))
    finally:
        request_id_var.reset(token)

    entry = json.loads(line)
    assert entry["level"] == "INFO"
    assert entry["logger"] == "headlessslicer.test"
    assert entry["msg"] == "sliced benchy"
    assert entry["request_id"] == "req-1"
    assert entry["job_id"] == "j1"
    assert entry["duration_ms"] == 12.5
    assert entry["ts"].endswith("+00:00")


def test_formats_exceptions() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.makeLogRecord({"msg": "failed"})
        record.exc_info = __import__("sys").exc_info()

    entry = json.loads(JsonFormatter().format(record))
    assert "ValueError: boom" in entry["exc"]


@pytest.mark.anyio
async def test_access_log_records_request(
    client: AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="headlessslicer.access"):
        response = await client.get("/api/health", headers={"X-Request-ID": "trace-me"})

    [record] = [r for r in caplog.records if r.name == "headlessslicer.access"]
    assert response.status_code == 200
    assert record.getMessage() == "GET /api/health 200"
    assert record.__dict__["status"] == 200
    assert record.__dict__["path"] == "/api/health"
    entry = json.loads(JsonFormatter().format(record))
    assert entry["method"] == "GET"
