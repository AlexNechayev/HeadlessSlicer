"""Bounded, validated access to the members of an untrusted 3MF."""

import stat
import zipfile
from pathlib import Path

from headlessslicer.ingest.archive import check_archive_limits, safe_parts
from headlessslicer.ingest.errors import ExtractTooLargeError, UnsafeArchiveError
from headlessslicer.ingest.models import IngestLimits, MiB
from headlessslicer.threemf.errors import ThreeMfError

CONFIG_LIMIT = 32 * MiB
"""Cap for JSON/XML config members; meshes may be as large as ``max_extract_bytes``."""
THUMBNAIL_LIMIT = 16 * MiB


def open_3mf(path: Path, limits: IngestLimits) -> zipfile.ZipFile:
    """Open ``path`` and validate every member name, size and the compression ratio.

    Raises ``ThreeMfError`` if it is not a ZIP, :class:`UnsafeArchiveError` for absolute or
    ``..`` paths, symlinks and duplicate names, and ``LimitExceededError`` subclasses.
    """
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ThreeMfError(f"not a valid 3MF (ZIP) file: {exc}", filename=path.name) from exc
    try:
        check_archive_limits(zf, path.name, limits)
        seen: set[str] = set()
        for info in zf.infolist():
            parts = safe_parts(info.filename, path.name)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise UnsafeArchiveError(f"{path.name}: symlink {info.filename!r}")
            key = "/".join(parts).lower()
            if key in seen:
                raise UnsafeArchiveError(f"{path.name}: duplicate entry {info.filename!r}")
            seen.add(key)
    except BaseException:
        zf.close()
        raise
    return zf


def read_member(zf: zipfile.ZipFile, name: str, limit: int) -> bytes:
    """Read a member, never more than ``limit`` bytes whatever its header claims."""
    try:
        info = zf.getinfo(name)
        if info.file_size > limit:
            raise ExtractTooLargeError(f"{name} is larger than {limit // MiB} MB")
        with zf.open(info) as f:
            data = f.read(limit + 1)
    except (zipfile.BadZipFile, KeyError, EOFError, OSError, NotImplementedError) as exc:
        raise ThreeMfError(f"cannot read {name}: {exc}") from exc
    if len(data) > limit:
        raise ExtractTooLargeError(f"{name} is larger than {limit // MiB} MB")
    return data
