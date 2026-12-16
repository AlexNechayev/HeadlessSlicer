import asyncio
import json
import time
from pathlib import Path

import pytest

from headlessslicer.events import EventBus
from headlessslicer.ingest.jobs import create_job
from headlessslicer.slicing import (
    SliceRequest,
    read_progress,
    read_result,
    submit_slice,
    watch_slice,
    worker_status,
)


def request() -> SliceRequest:
    return SliceRequest(model="source/m.stl", machine="/data/m.json", process="/data/p.json",
                        filaments=["/data/f.json"])  # fmt: skip


def test_submit_writes_request_and_clears_old_outcome(tmp_path: Path) -> None:
    job = create_job(tmp_path)
    (job.dir / "slice-result.json").write_text("{}")
    (job.dir / "slice-progress.json").write_text("{}")
    submit_slice(job, request())
    assert json.loads((job.dir / "slice-request.json").read_text()) == {
        "model": "source/m.stl", "machine": "/data/m.json", "process": "/data/p.json",
        "filaments": ["/data/f.json"],
    }  # fmt: skip
    assert read_progress(job) is None and read_result(job) is None
    assert not list(job.dir.glob(".*.tmp"))


def test_worker_status_needs_fresh_heartbeat(tmp_path: Path) -> None:
    assert worker_status(tmp_path) is None
    beat = tmp_path / "slicer-worker.json"
    beat.write_text(json.dumps({"pid": 1, "ts": time.time() - 60}))
    assert worker_status(tmp_path) is None
    beat.write_text(json.dumps({"pid": 1, "ts": time.time()}))
    assert worker_status(tmp_path) == {"pid": 1, "ts": pytest.approx(time.time(), abs=5)}


@pytest.mark.anyio
async def test_watch_publishes_changes_then_returns_result(tmp_path: Path) -> None:
    job = create_job(tmp_path)
    bus = EventBus()

    def progress(**kw: object) -> None:
        (job.dir / "slice-progress.json").write_text(
            json.dumps({"job_id": job.id, "updated_at": "t", **kw})
        )

    async with bus.subscribe() as sub:
        task = asyncio.create_task(watch_slice(job, bus, interval_s=0.01))
        progress(state="queued", queue_position=2, percent=0)
        assert (await sub.get()).data["queue_position"] == 2  # type: ignore[union-attr]
        progress(state="running", queue_position=0, percent=30)
        assert (await sub.get()).data["percent"] == 30  # type: ignore[union-attr]
        progress(state="done", queue_position=0, percent=100)
        (job.dir / "slice-result.json").write_text(json.dumps({"ok": True, "job_id": job.id}))
        last = await sub.get()
        result = await task
    assert last is not None and last.type == "slice.progress"
    assert last.data["state"] == "done" and last.data["ok"] is True
    assert result.ok
