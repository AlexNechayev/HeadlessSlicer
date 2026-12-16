"""Job directories: ``$HS_DATA_DIR/jobs/<job_id>/``.

Layout::

    jobs/<job_id>/
      source/        model files: plain uploads, and ZIP contents under <zip stem>/
      ingest.json    the IngestResult (see load_result)
      incoming/      transient, only while ingest() runs

Later stages (slicing, HS-20 cleanup) add their own entries next to ``source/``.
"""

import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True)
class Job:
    id: str
    dir: Path

    @property
    def source_dir(self) -> Path:
        return self.dir / "source"


def jobs_root(data_dir: Path) -> Path:
    return data_dir / "jobs"


def create_job(data_dir: Path) -> Job:
    """Create a new, empty job directory with a fresh random id."""
    job_id = uuid.uuid4().hex
    job = Job(job_id, jobs_root(data_dir) / job_id)
    job.source_dir.mkdir(parents=True)
    return job


def get_job(data_dir: Path, job_id: str) -> Job:
    """Return the job for ``job_id``. Raises ``ValueError`` for a malformed id (path safety)
    and ``FileNotFoundError`` when the job doesn't exist."""
    if not JOB_ID_RE.fullmatch(job_id):
        raise ValueError(f"invalid job id: {job_id!r}")
    job = Job(job_id, jobs_root(data_dir) / job_id)
    if not job.dir.is_dir():
        raise FileNotFoundError(job.dir)
    return job


def delete_job(job: Job) -> None:
    shutil.rmtree(job.dir, ignore_errors=True)
