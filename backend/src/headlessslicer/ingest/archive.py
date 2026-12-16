"""Safe ZIP extraction.

Guards: zip-slip and absolute paths, symlinks and duplicate entries (``UnsafeArchiveError``);
total extracted size, file count and per-entry compression ratio (``LimitExceededError``
subclasses). Nested archives are not extracted (one level only): a ZIP inside a ZIP is
written as a plain file and listed as unsupported. Junk (``__MACOSX``, hidden files such as
``.DS_Store``, ``Thumbs.db``, ``desktop.ini``) is skipped.
"""

import shutil
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from headlessslicer.ingest.errors import (
    CompressionRatioError,
    ExtractTooLargeError,
    TooManyFilesError,
    UnsafeArchiveError,
)
from headlessslicer.ingest.models import IngestLimits, MiB

_JUNK_NAMES = {"__macosx", "thumbs.db", "desktop.ini"}
# Raw entry cap (junk included), checked before the central directory is parsed so a ZIP
# with millions of tiny entries can't exhaust memory.
_RAW_ENTRY_FACTOR = 10


@dataclass
class Budget:
    """What is left of the job's limits; shared by all uploads of one ingest."""

    files_left: int
    bytes_left: int


def is_junk(parts: tuple[str, ...]) -> bool:
    return any(p.startswith(".") or p.lower() in _JUNK_NAMES for p in parts)


def safe_parts(name: str, archive: str) -> tuple[str, ...]:
    """Validate a member name and split it into path components."""
    name = name.replace("\\", "/")
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        raise UnsafeArchiveError(f"{archive}: absolute path {name!r}", filename=archive)
    parts = tuple(p for p in PurePosixPath(name).parts if p not in ("", "."))
    if ".." in parts:
        raise UnsafeArchiveError(f"{archive}: path escapes the archive {name!r}", filename=archive)
    return parts


def check_archive_limits(zf: zipfile.ZipFile, archive: str, limits: IngestLimits) -> None:
    """Total uncompressed size and per-entry ratio, from the central directory."""
    total = 0
    for info in zf.infolist():
        total += info.file_size
        if info.file_size > limits.ratio_min_bytes and info.file_size > limits.max_ratio * max(
            info.compress_size, 1
        ):
            raise CompressionRatioError(
                f"{archive}: {info.filename!r} compresses more than {limits.max_ratio}:1",
                filename=archive,
            )
    if total > limits.max_extract_bytes:
        raise ExtractTooLargeError(
            f"{archive} extracts to more than {limits.max_extract_bytes // MiB} MB",
            filename=archive,
        )


def _raw_entry_count(path: Path) -> int | None:
    try:
        with path.open("rb") as f:
            rec = zipfile._EndRecData(f)  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        return None
    return rec[4] if rec else None


def extract_zip(
    path: Path, dest: Path, archive: str, limits: IngestLimits, budget: Budget
) -> tuple[list[tuple[str, Path]], list[str]]:
    """Extract ``path`` into ``dest``. Returns ``([(member name, file path)], ignored)``.

    Raises ``zipfile.BadZipFile`` (and friends) for a damaged archive; ``dest`` may then
    hold partial output, which the caller removes.
    """
    raw = _raw_entry_count(path)
    if raw is not None and raw > _RAW_ENTRY_FACTOR * limits.max_files:
        raise TooManyFilesError(f"{archive} has {raw} entries", filename=archive)

    extracted: list[tuple[str, Path]] = []
    ignored: list[str] = []
    with zipfile.ZipFile(path) as zf:
        check_archive_limits(zf, archive, limits)
        plan: list[tuple[zipfile.ZipInfo, tuple[str, ...]]] = []
        seen: set[str] = set()
        for info in zf.infolist():
            parts = safe_parts(info.filename, archive)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise UnsafeArchiveError(f"{archive}: symlink {info.filename!r}", filename=archive)
            if info.is_dir() or not parts:
                continue
            if is_junk(parts):
                ignored.append("/".join(parts))
                continue
            key = "/".join(parts).lower()
            if key in seen:
                raise UnsafeArchiveError(
                    f"{archive}: duplicate entry {info.filename!r}", filename=archive
                )
            seen.add(key)
            plan.append((info, parts))

        if len(plan) > budget.files_left:
            raise TooManyFilesError(
                f"{archive}: more than {limits.max_files} files in this job", filename=archive
            )
        need = sum(info.file_size for info, _ in plan)
        if need > budget.bytes_left:
            raise ExtractTooLargeError(
                f"{archive}: extracted files exceed {limits.max_extract_bytes // MiB} MB",
                filename=archive,
            )
        budget.files_left -= len(plan)
        budget.bytes_left -= need

        root = dest.resolve()
        for info, parts in plan:
            target = dest.joinpath(*parts)
            if not target.resolve().is_relative_to(root):
                raise UnsafeArchiveError(f"{archive}: unsafe path {info.filename!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            # ZipExtFile never yields more than the declared file_size (already budgeted).
            with zf.open(info) as src, target.open("xb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
            extracted.append(("/".join(parts), target))
    return extracted, ignored
