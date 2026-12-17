import json
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from headlessslicer.diagnostics import safe_message
from headlessslicer.printables import PrintablesHealth

pytestmark = pytest.mark.anyio


class FakeMoonraker:
    def __init__(self, *, fail: Exception | None = None, spool_fail: Exception | None = None):
        self.fail = fail
        self.spool_fail = spool_fail

    async def server_info(self) -> Any:
        if self.fail:
            raise self.fail
        return SimpleNamespace(klippy_state="ready")

    async def spoolman_proxy(self, method: str, path: str, body: Any = None) -> Any:
        if self.spool_fail:
            raise self.spool_fail
        assert path == "/v1/health"
        return {"status": "healthy"}


class FakePrintables:
    def __init__(self, status: str = "ok", message: str | None = None) -> None:
        self.status, self.message = status, message

    async def health(self) -> PrintablesHealth:
        return PrintablesHealth(
            status=self.status,  # type: ignore[arg-type]
            checked_at=datetime.now(UTC),
            model_id="1",
            message=self.message,
        )


def heartbeat(data_dir: Path, **over: Any) -> None:
    data = {"pid": 1, "busy_job": None, "ts": time.time(), **over}
    (data_dir / "slicer-worker.json").write_text(json.dumps(data))


def make_job(data_dir: Path, n: int, result: dict[str, Any], age: float = 0) -> str:
    job_id = f"{n:032x}"
    job = data_dir / "jobs" / job_id
    job.mkdir(parents=True)
    path = job / "slice-result.json"
    path.write_text(json.dumps({"job_id": job_id, **result}))
    t = time.time() - age
    import os

    os.utime(path, (t, t))
    return job_id


async def get(client: AsyncClient, app: FastAPI, **state: Any) -> dict[str, Any]:
    for k, v in state.items():
        setattr(app.state, k, v)
    r = await client.get("/api/diagnostics")
    assert r.status_code == 200
    return r.json()


async def test_baseline(client: AsyncClient, app: FastAPI, data_dir: Path) -> None:
    body = await get(client, app, printables=FakePrintables())
    assert body["app"]["version"]
    assert body["app"]["schema_version"] >= 1
    assert body["app"]["uptime_s"] >= 0
    assert body["moonraker"]["configured"] is False
    assert body["moonraker"]["status"] == "warn"
    assert body["worker"]["running"] is False
    assert body["worker"]["status"] == "error"
    assert body["printables"]["status"] == "ok"
    assert body["push"] == {
        "status": "ok",
        "subscriptions": 0,
        "vapid_configured": True,
        "error": None,
    }
    assert body["storage"]["jobs_count"] == 0
    assert body["storage"]["free_bytes"] > 0
    assert body["logs"] == []
    assert body["orca"]["version"] is None


async def test_worker_heartbeat_and_orca_version(
    client: AsyncClient, app: FastAPI, data_dir: Path
) -> None:
    heartbeat(data_dir, busy_job="abc", orca_version="9.9.9")
    body = await get(client, app)
    assert body["worker"]["running"] and body["worker"]["status"] == "ok"
    assert body["worker"]["busy_job"] == "abc"
    assert body["orca"] == {"status": "ok", "version": "9.9.9", "source": "worker"}


async def test_stale_heartbeat(client: AsyncClient, app: FastAPI, data_dir: Path) -> None:
    heartbeat(data_dir, ts=time.time() - 300)
    body = await get(client, app)
    assert body["worker"]["running"] is False
    assert body["worker"]["error"] == "worker heartbeat is stale"


async def test_orca_version_from_image_then_config(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    resources = tmp_path / "orca" / "resources"
    resources.mkdir(parents=True)
    (tmp_path / "orca" / "VERSION").write_text("2.4.2\n")
    object.__setattr__(app.state.settings, "orca_resources_dir", resources)
    body = await get(client, app)
    assert body["orca"] == {"status": "ok", "version": "2.4.2", "source": "image"}
    (tmp_path / "orca" / "VERSION").unlink()
    object.__setattr__(app.state.settings, "orca_version", "2.0.0")
    body = await get(client, app)
    assert body["orca"]["source"] == "config" and body["orca"]["version"] == "2.0.0"


async def test_connectivity_ok_with_latency(client: AsyncClient, app: FastAPI) -> None:
    body = await get(client, app, moonraker_client=FakeMoonraker())
    for key in ("moonraker", "spoolman"):
        assert body[key]["status"] == "ok" and body[key]["reachable"] is True
        assert isinstance(body[key]["latency_ms"], int)
    assert body["moonraker"]["detail"] == "klippy ready"


async def test_failures_are_isolated_and_redacted(client: AsyncClient, app: FastAPI) -> None:
    boom = FakeMoonraker(
        fail=ConnectionError("cannot reach http://user:secret@printer.lan:7125/server/info"),
        spool_fail=RuntimeError("spoolman down"),
    )
    body = await get(client, app, moonraker_client=boom, printables=FakePrintables())
    assert body["moonraker"]["status"] == "error"
    assert "secret" not in json.dumps(body) and "printer.lan" not in json.dumps(body)
    assert "<url>" in body["moonraker"]["error"]
    assert body["spoolman"]["status"] == "warn"
    assert body["spoolman"]["error"] == "spoolman down"
    # The rest still answered.
    assert body["printables"]["status"] == "ok"
    assert body["push"]["status"] == "ok"


async def test_printables_blocked_is_a_warning(client: AsyncClient, app: FastAPI) -> None:
    body = await get(client, app, printables=FakePrintables("blocked", "Cloudflare challenge"))
    assert body["printables"]["status"] == "warn"
    assert body["printables"]["error"] == "Cloudflare challenge"


async def test_check_that_raises_unexpectedly_does_not_break_the_rest(
    client: AsyncClient, app: FastAPI
) -> None:
    class Broken:
        async def health(self) -> None:
            raise RuntimeError("kaboom")

    body = await get(client, app, printables=Broken())
    assert body["printables"]["status"] == "warn"
    assert body["printables"]["error"] == "kaboom"
    assert body["app"]["version"]


async def test_slow_check_times_out(
    client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from headlessslicer import diagnostics

    monkeypatch.setattr(diagnostics, "CHECK_TIMEOUT_S", 0.05)

    class Slow(FakeMoonraker):
        async def server_info(self) -> Any:
            await asyncio.sleep(5)

    body = await get(client, app, moonraker_client=Slow())
    assert body["moonraker"]["error"] == "timed out"
    assert body["moonraker"]["status"] == "error"


async def test_logs_newest_first_limited_with_tail(
    client: AsyncClient, app: FastAPI, data_dir: Path
) -> None:
    old = make_job(data_dir, 1, {"ok": True, "log": "slice/orca.log"}, age=100)
    bad = make_job(
        data_dir,
        2,
        {
            "ok": False,
            "error_code": "out_of_memory",
            "error": "Ran out of memory",
            "log": "slice/orca.log",
            "log_tail": [f"line {i}" for i in range(40)] + ["x" * 1000],
        },
        age=50,
    )
    new = make_job(data_dir, 3, {"ok": True}, age=1)
    (data_dir / "jobs" / "not-a-job").mkdir()
    body = await get(client, app)
    ids = [entry["job_id"] for entry in body["logs"]]
    assert ids == [new, bad, old]
    failed = body["logs"][1]
    assert failed["ok"] is False and failed["error_code"] == "out_of_memory"
    assert failed["log_url"] == f"/api/jobs/{bad}/log"
    assert len(failed["tail"]) == 15 and len(failed["tail"][-1]) == 300
    assert body["logs"][0]["log_url"] is None
    assert body["storage"]["jobs_count"] == 4
    assert body["storage"]["jobs_bytes"] > 0
    limited = (await client.get("/api/diagnostics?logs=1")).json()
    assert [e["job_id"] for e in limited["logs"]] == [new]
    assert (await client.get("/api/diagnostics?logs=999")).status_code == 422


async def test_corrupt_result_is_skipped(client: AsyncClient, app: FastAPI, data_dir: Path) -> None:
    job = data_dir / "jobs" / f"{9:032x}"
    job.mkdir(parents=True)
    (job / "slice-result.json").write_text("{not json")
    body = await get(client, app)
    assert body["logs"] == []


def test_safe_message() -> None:
    assert safe_message(Exception("fail https://a:b@host/x y")) == "fail <url> y"
    assert safe_message(ValueError()) == "ValueError"
    assert len(safe_message("x" * 500)) == 200
