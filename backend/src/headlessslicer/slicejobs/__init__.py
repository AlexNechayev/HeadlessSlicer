"""Slice jobs (HS-20): turn an uploaded job into a slice request, follow it, clean up.

queued = submit_job(job, SliceJobRequest(...), profile_set, settings)   # blocking
status = load_status(job)                                                # progress or result
background = JobBackground(settings, bus); await background.start()      # watchers + cleanup
"""

from headlessslicer.slicejobs.background import JobBackground, SliceTracker, cleanup_jobs
from headlessslicer.slicejobs.errors import SliceJobError
from headlessslicer.slicejobs.models import SliceJobRequest, SliceStatus, SliceSubmitted
from headlessslicer.slicejobs.service import load_status, submit_job

__all__ = [
    "JobBackground",
    "SliceJobError",
    "SliceJobRequest",
    "SliceStatus",
    "SliceSubmitted",
    "SliceTracker",
    "cleanup_jobs",
    "load_status",
    "submit_job",
]
