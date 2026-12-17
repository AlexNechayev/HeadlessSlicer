"""Safe ZIP reading for profile uploads.

Guards: absolute paths and ``..`` (zip-slip), symlinks, encrypted entries, entry count,
and the real number of bytes read (a lying header cannot defeat the size cap). Junk
(``__MACOSX``, hidden files) is skipped.
"""

import stat
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from headlessslicer.profiles.errors import (
    InvalidBundleError,
    LimitExceededError,
    UnsafeArchiveError,
)

_CHUNK = 1024 * 1024
_JUNK = {"__macosx", "thumbs.db", "desktop.ini"}


@dataclass(frozen=True)
class ZipLimits:
    max_bytes: int
    """Most bytes all entries may extract to in total."""
    max_files: int
    """Most entries in the archive (junk included)."""


def open_zip(path: Path, limits: ZipLimits) -> zipfile.ZipFile:
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise InvalidBundleError(f"{path.name} is not a ZIP file") from exc
    if len(zf.infolist()) > limits.max_files:
        zf.close()
        raise LimitExceededError(f"{path.name} has more than {limits.max_files} entries")
    return zf


def entry_parts(name: str, archive: str) -> tuple[str, ...]:
    """Validate an entry name and split it into path components."""
    name = name.replace("\\", "/")
    if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
        raise UnsafeArchiveError(f"{archive}: absolute path {name!r}")
    parts = tuple(p for p in PurePosixPath(name).parts if p not in ("", "."))
    if ".." in parts:
        raise UnsafeArchiveError(f"{archive}: path escapes the archive {name!r}")
    return parts


def _is_junk(parts: tuple[str, ...]) -> bool:
    return any(p.startswith(".") or p.lower() in _JUNK for p in parts)


def safe_entries(
    zf: zipfile.ZipFile, archive: str, limits: ZipLimits
) -> Iterator[tuple[zipfile.ZipInfo, tuple[str, ...]]]:
    """Checked file entries with their path parts; directories and junk are skipped."""
    declared = 0
    for info in zf.infolist():
        parts = entry_parts(info.filename, archive)
        if info.flag_bits & 0x1:
            raise UnsafeArchiveError(f"{archive}: encrypted entry {info.filename!r}")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise UnsafeArchiveError(f"{archive}: symlink {info.filename!r}")
        if info.is_dir() or not parts or _is_junk(parts):
            continue
        declared += info.file_size
        if declared > limits.max_bytes:
            raise LimitExceededError(f"{archive} extracts to more than {limits.max_bytes} bytes")
        yield info, parts


def _copy_limited(src, dst, budget: list[int], archive: str) -> None:  # noqa: ANN001
    while chunk := src.read(_CHUNK):
        budget[0] -= len(chunk)
        if budget[0] < 0:
            raise LimitExceededError(f"{archive} extracts to more than the size limit")
        dst.write(chunk)


def read_members(path: Path, limits: ZipLimits, suffix: str = ".json") -> dict[str, bytes]:
    """The checked entries ending in ``suffix``, by their ``/``-joined path."""
    out: dict[str, bytes] = {}
    budget = [limits.max_bytes]
    with open_zip(path, limits) as zf:
        for info, parts in safe_entries(zf, path.name, limits):
            if not parts[-1].lower().endswith(suffix):
                continue
            with zf.open(info) as src:
                data = bytearray()
                while chunk := src.read(_CHUNK):
                    budget[0] -= len(chunk)
                    if budget[0] < 0:
                        raise LimitExceededError(f"{path.name} extracts to more than the limit")
                    data += chunk
            out["/".join(parts)] = bytes(data)
    return out


def extract_json(path: Path, dest: Path, limits: ZipLimits) -> int:
    """Extract the ``.json`` entries below ``dest`` (other files are not needed). Returns count."""
    budget = [limits.max_bytes]
    count = 0
    dest_root = dest.resolve()
    with open_zip(path, limits) as zf:
        for info, parts in safe_entries(zf, path.name, limits):
            if not parts[-1].lower().endswith(".json"):
                continue
            target = dest.joinpath(*parts)
            if not target.resolve().is_relative_to(dest_root):
                raise UnsafeArchiveError(f"{path.name}: path escapes the folder {info.filename!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                _copy_limited(src, dst, budget, path.name)
            count += 1
    return count


def save_upload(src, dest: Path, max_bytes: int, what: str) -> None:  # noqa: ANN001
    """Copy an uploaded file to ``dest``, refusing more than ``max_bytes``."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    budget = [max_bytes]
    try:
        with open(dest, "wb") as dst:
            _copy_limited(src, dst, budget, what)
    except LimitExceededError:
        dest.unlink(missing_ok=True)
        raise LimitExceededError(
            f"{what} is larger than {max_bytes // (1024 * 1024)} MiB"
        ) from None
