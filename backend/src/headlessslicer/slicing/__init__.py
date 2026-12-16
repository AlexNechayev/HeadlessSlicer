"""API-side client of the slicer worker (HS-18).

The worker runs in the ``slicer`` container and talks to us through files in the job
directory on the shared data volume (the contract is documented in
``slicer/worker/hs_slicer_worker.py``)::

    submit_slice(job, SliceRequest(...))         # queue it; returns immediately
    read_progress(job) / read_result(job)         # current state / final outcome (or None)
    await watch_slice(job, bus)                   # publish slice.progress events until done
    worker_status(data_dir)                       # is the worker alive?

HS-20 calls ``submit_slice`` from its slice endpoint and runs ``watch_slice`` as a background task.
"""

from .client import (
    SliceRequest,
    SliceResult,
    read_progress,
    read_result,
    submit_slice,
    watch_slice,
    worker_status,
)

__all__ = [
    "SliceRequest",
    "SliceResult",
    "read_progress",
    "read_result",
    "submit_slice",
    "watch_slice",
    "worker_status",
]
