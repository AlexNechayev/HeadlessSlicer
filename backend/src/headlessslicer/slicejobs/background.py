"""Background work owned by the app: slice watchers and the hourly job-directory cleanup."""

import asyncio
import contextlib
import logging
import shutil
import time
from collections.abc import Callable
from pathlib import Path

from headlessslicer.config import Settings
from headlessslicer.events import EventBus
from headlessslicer.ingest.jobs import JOB_ID_RE, Job, jobs_root
from headlessslicer.slicejobs.service import is_in_flight, load_status
from headlessslicer.slicing import watch_slice
from headlessslicer.slicing.client import PROGRESS, REQUEST, RESULT

log = logging.getLogger(__name__)

SWEEP_INTERVAL_S = 3600
_ACTIVITY_FILES = ("ingest.json", REQUEST, PROGRESS, RESULT)


class SliceTracker:
    """One ``watch_slice`` task per slice in flight; publishes ``slice.progress`` (via
    ``watch_slice``) and a final ``slice.done`` or ``slice.failed``."""

    def __init__(self, bus: EventBus, *, interval_s: float = 0.5) -> None:
        self.bus = bus
        self.interval_s = interval_s
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def watch(self, job: Job) -> None:
        """Start following ``job``'s slice (no-op if it is already followed)."""
        task = self._tasks.get(job.id)
        if task is not None and not task.done():
            return
        self._tasks[job.id] = asyncio.create_task(self._run(job), name=f"slice-watch-{job.id}")

    def watching(self) -> set[str]:
        return {i for i, t in self._tasks.items() if not t.done()}

    def recover(self, data_dir: Path) -> int:
        """Follow slices that were in flight when the app stopped (the worker keeps going)."""
        root = jobs_root(data_dir)
        if not root.is_dir():
            return 0
        count = 0
        for d in root.iterdir():
            if JOB_ID_RE.fullmatch(d.name) and d.is_dir() and is_in_flight(d):
                self.watch(Job(d.name, d))
                count += 1
        return count

    async def _run(self, job: Job) -> None:
        try:
            result = await watch_slice(job, self.bus, interval_s=self.interval_s)
            status = await asyncio.to_thread(load_status, job)
            if status is not None:
                self.bus.publish("slice.done" if result.ok else "slice.failed", status)
        except FileNotFoundError:
            log.info("slice job deleted while watched", extra={"job_id": job.id})
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("slice watcher failed", extra={"job_id": job.id})
        finally:
            if self._tasks.get(job.id) is asyncio.current_task():
                del self._tasks[job.id]

    async def close(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()


def _last_activity(job_dir: Path) -> float:
    times = [job_dir.stat().st_mtime]
    for name in _ACTIVITY_FILES:
        with contextlib.suppress(OSError):
            times.append((job_dir / name).stat().st_mtime)
    return max(times)


def cleanup_jobs(data_dir: Path, ttl_s: float, clock: Callable[[], float] = time.time) -> list[str]:
    """Delete job directories idle for more than ``ttl_s``, except queued or running slices.
    Returns the deleted job ids. Blocking."""
    root = jobs_root(data_dir)
    if not root.is_dir():
        return []
    now = clock()
    deleted: list[str] = []
    for d in root.iterdir():
        try:
            if not (JOB_ID_RE.fullmatch(d.name) and d.is_dir() and not d.is_symlink()):
                continue
            if now - _last_activity(d) > ttl_s and not is_in_flight(d, now):
                shutil.rmtree(d)
                deleted.append(d.name)
        except OSError:
            log.warning("job cleanup failed", extra={"job_id": d.name}, exc_info=True)
    if deleted:
        log.info("old jobs deleted", extra={"count": len(deleted)})
    return deleted


class JobBackground:
    """Owns the tracker and the cleanup loop; ``start()`` and ``close()`` in the lifespan."""

    def __init__(
        self,
        settings: Settings,
        bus: EventBus,
        *,
        clock: Callable[[], float] = time.time,
        sweep_interval_s: float = SWEEP_INTERVAL_S,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.sweep_interval_s = sweep_interval_s
        self.tracker = SliceTracker(bus)
        self._cleanup: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self.tracker.recover(self.settings.data_dir)
        self._cleanup = asyncio.create_task(self._cleanup_loop(), name="job-cleanup")

    async def _cleanup_loop(self) -> None:
        ttl_s = self.settings.job_ttl_hours * 3600
        while True:
            try:
                await asyncio.to_thread(cleanup_jobs, self.settings.data_dir, ttl_s, self.clock)
            except Exception:
                log.exception("job cleanup failed")
            await asyncio.sleep(self.sweep_interval_s)

    async def close(self) -> None:
        if self._cleanup is not None:
            self._cleanup.cancel()
            await asyncio.gather(self._cleanup, return_exceptions=True)
        await self.tracker.close()
