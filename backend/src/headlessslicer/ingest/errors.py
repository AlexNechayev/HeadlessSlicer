"""Typed errors raised by :func:`headlessslicer.ingest.ingest`.

Problems with a single file (corrupt, unsupported type, 3MF without a model) are *not*
errors: the file is listed with ``supported=False`` and a reason. These exceptions abort
the whole ingest: a limit was exceeded or an archive is malicious.
"""


class IngestError(Exception):
    """Base class. ``code`` is a stable machine-readable identifier for API responses."""

    code = "ingest_error"

    def __init__(self, message: str, *, filename: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.filename = filename


class LimitExceededError(IngestError):
    """A configured limit was exceeded (map to HTTP 413)."""

    code = "limit_exceeded"


class FileTooLargeError(LimitExceededError):
    """An uploaded file is larger than ``HS_MAX_UPLOAD_MB``."""

    code = "file_too_large"


class ExtractTooLargeError(LimitExceededError):
    """Archives extract to more than ``HS_MAX_EXTRACT_MB`` (or a 3MF is that large inside)."""

    code = "extract_too_large"


class TooManyFilesError(LimitExceededError):
    """The job would hold more than ``HS_MAX_FILES_PER_JOB`` files."""

    code = "too_many_files"


class CompressionRatioError(LimitExceededError):
    """An archive entry compresses suspiciously well (zip bomb)."""

    code = "compression_ratio"


class UnsafeArchiveError(IngestError):
    """An archive entry escapes the target directory, is a symlink or is duplicated."""

    code = "unsafe_archive"


class UnsupportedUploadError(IngestError):
    """The upload's file name is not a type the server accepts (see ``check_upload_name``)."""

    code = "unsupported_upload"
