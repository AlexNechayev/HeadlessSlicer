"""ingest(): store uploads in a job directory, extract ZIPs, list the candidate models."""

import hashlib
import logging
import re
import shutil
import zipfile
import zlib
from collections.abc import Iterable
from pathlib import Path

from headlessslicer.ingest.archive import Budget, extract_zip, is_junk
from headlessslicer.ingest.detect import (
    NON_MODEL_EXTENSIONS,
    SUPPORTED_EXTENSIONS,
    UNSUPPORTED_EXTENSIONS,
    Inspection,
    inspect_file,
)
from headlessslicer.ingest.errors import (
    FileTooLargeError,
    TooManyFilesError,
    UnsupportedUploadError,
)
from headlessslicer.ingest.jobs import Job
from headlessslicer.ingest.models import (
    IncomingFile,
    IngestLimits,
    IngestResult,
    MiB,
    ModelFile,
)

log = logging.getLogger(__name__)

RESULT_FILE = "ingest.json"
ACCEPTED_UPLOAD_EXTENSIONS = SUPPORTED_EXTENSIONS + tuple(UNSUPPORTED_EXTENSIONS)
_UNSAFE_CHARS = re.compile(r"[\x00-\x1f\x7f/\\]")


def check_upload_name(filename: str) -> None:
    """Reject uploads that are clearly not models (PDF, image, ...) before storing them.

    STEP/F3D/SCAD pass so they can be listed as "not supported yet" (PRD §7).
    """
    ext = Path(_safe_name(filename)).suffix.lower()
    if ext not in ACCEPTED_UPLOAD_EXTENSIONS:
        kind = "an image or PDF" if ext in NON_MODEL_EXTENSIONS else "not a model file"
        raise UnsupportedUploadError(
            f"{filename!r} is {kind}. Supported: STL, 3MF, OBJ and ZIP.", filename=filename
        )


def ingest(
    job: Job, incoming: Iterable[IncomingFile], limits: IngestLimits | None = None
) -> IngestResult:
    """Store ``incoming`` under ``job.source_dir``, extract ZIPs and classify every file.

    Synchronous and blocking (disk IO, decompression): call it from a worker thread in async
    code. Raises an :class:`IngestError` subclass when a limit is exceeded or an archive is
    malicious; the job directory may then hold partial output, so delete the job. Writes the
    result to ``<job>/ingest.json``. Call once per job.
    """
    limits = limits or IngestLimits()
    budget = Budget(files_left=limits.max_files, bytes_left=limits.max_extract_bytes)
    staging = job.dir / "incoming"
    staging.mkdir(parents=True, exist_ok=True)
    job.source_dir.mkdir(parents=True, exist_ok=True)
    files: list[ModelFile] = []
    ignored: list[str] = []
    try:
        for upload in incoming:
            name = _safe_name(upload.filename)
            if is_junk((name,)):
                ignored.append(name)
                continue
            if budget.files_left <= 0:
                raise TooManyFilesError(
                    f"more than {limits.max_files} files in this job", filename=name
                )
            budget.files_left -= 1
            staged = staging / _unique(staging, name)
            _store(upload, staged, name, limits)
            files.extend(_process_upload(job, staged, name, limits, budget, ignored))
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    result = IngestResult(job_id=job.id, files=files, ignored=ignored)
    (job.dir / RESULT_FILE).write_text(result.model_dump_json(indent=2))
    log.info(
        "ingest finished",
        extra={
            "job_id": job.id,
            "files": len(files),
            "supported": len(result.supported),
            "ignored": len(ignored),
        },
    )
    return result


def load_result(job: Job) -> IngestResult:
    """Read the result ``ingest()`` saved for ``job``."""
    return IngestResult.model_validate_json((job.dir / RESULT_FILE).read_text())


def _store(upload: IncomingFile, target: Path, name: str, limits: IngestLimits) -> None:
    written = 0
    with target.open("xb") as out:
        while chunk := upload.file.read(1024 * 1024):
            written += len(chunk)
            if written > limits.max_upload_bytes:
                raise FileTooLargeError(
                    f"{name} is larger than {limits.max_upload_bytes // MiB} MB", filename=name
                )
            out.write(chunk)


def _process_upload(
    job: Job, staged: Path, name: str, limits: IngestLimits, budget: Budget, ignored: list[str]
) -> list[ModelFile]:
    found = inspect_file(staged, limits)
    if found.type != "zip" or not found.supported or staged.suffix.lower() == ".3mf":
        target = job.source_dir / _unique(job.source_dir, name)
        staged.replace(target)
        return [_model(job, target, name, None, found)]

    dest = job.source_dir / _unique(job.source_dir, Path(name).stem or "archive")
    try:
        members, junk = extract_zip(staged, dest, name, limits, budget)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, OSError) as exc:
        shutil.rmtree(dest, ignore_errors=True)
        log.info("archive damaged", extra={"job_id": job.id, "archive": name, "error": str(exc)})
        size = staged.stat().st_size
        return [
            ModelFile(
                id=_id(name),
                name=name,
                path=name,
                type="zip",
                size=size,
                supported=False,
                reason_code="corrupt",
                reason="The ZIP file is damaged.",
            )
        ]
    finally:
        staged.unlink(missing_ok=True)
    ignored.extend(f"{name}/{j}" for j in junk)
    out = []
    for member, path in sorted(members):
        inner = inspect_file(path, limits)
        if inner.type == "zip" and inner.supported:
            inner = Inspection(
                "zip",
                reason_code="nested_archive",
                reason="Archives inside archives are not extracted; unzip it and upload the files.",
            )
        out.append(_model(job, path, member, name, inner))
    return out


def _model(job: Job, path: Path, name: str, archive: str | None, found: Inspection) -> ModelFile:
    rel = path.relative_to(job.source_dir).as_posix()
    return ModelFile(
        id=_id(rel),
        name=name,
        archive=archive,
        path=rel,
        type=found.type,
        size=path.stat().st_size,
        supported=found.supported,
        reason_code=found.reason_code,
        reason=found.reason,
        stl=found.stl,
        obj=found.obj,
        three_mf=found.three_mf,
    )


def _id(rel: str) -> str:
    return hashlib.sha256(rel.encode()).hexdigest()[:16]


def _safe_name(filename: str) -> str:
    """Base name only, without control characters; never empty."""
    base = re.split(r"[/\\]", filename)[-1]
    base = _UNSAFE_CHARS.sub("", base).strip()
    return base if base not in ("", ".", "..") else "upload"


def _unique(directory: Path, name: str) -> str:
    """``name``, or ``stem (2).ext`` etc. if it is taken in ``directory``."""
    if not (directory / name).exists():
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 2
    while (directory / f"{stem} ({n}){suffix}").exists():
        n += 1
    return f"{stem} ({n}){suffix}"
