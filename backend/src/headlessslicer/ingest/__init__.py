"""Model file ingest: uploaded files -> job directory + list of printable models.

Usage (HS-23)::

    job = create_job(settings.data_dir)
    result = ingest(job, [IncomingFile(u.filename, u.file) for u in uploads],
                    IngestLimits.from_settings(settings))

See ``backend/README.md`` ("Model ingest") for the job layout and the limits.
"""

from headlessslicer.ingest.core import check_upload_name, ingest, load_result
from headlessslicer.ingest.errors import (
    CompressionRatioError,
    ExtractTooLargeError,
    FileTooLargeError,
    IngestError,
    LimitExceededError,
    TooManyFilesError,
    UnsafeArchiveError,
    UnsupportedUploadError,
)
from headlessslicer.ingest.jobs import Job, create_job, delete_job, get_job, jobs_root
from headlessslicer.ingest.models import (
    IncomingFile,
    IngestLimits,
    IngestResult,
    ModelFile,
    ObjInfo,
    Plate,
    StlInfo,
    ThreeMfInfo,
)

__all__ = [
    "CompressionRatioError",
    "ExtractTooLargeError",
    "FileTooLargeError",
    "IncomingFile",
    "IngestError",
    "IngestLimits",
    "IngestResult",
    "Job",
    "LimitExceededError",
    "ModelFile",
    "ObjInfo",
    "Plate",
    "StlInfo",
    "ThreeMfInfo",
    "TooManyFilesError",
    "UnsafeArchiveError",
    "UnsupportedUploadError",
    "check_upload_name",
    "create_job",
    "delete_job",
    "get_job",
    "ingest",
    "jobs_root",
    "load_result",
]
