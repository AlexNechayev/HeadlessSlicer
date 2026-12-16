"""Turn whatever the user pasted into a Printables model id."""

import re
from urllib.parse import urlsplit

from headlessslicer.printables.errors import PrintablesError

MAX_INPUT_LENGTH = 2048

_HOSTS = frozenset({"printables.com", "www.printables.com"})
_BARE_ID = re.compile(r"^\d{1,12}$")
# /model/123456-slug, optionally behind a locale (/de/, /pt-br/) and followed by a tab
# such as /files or /comments.
_MODEL_PATH = re.compile(r"^(?:/[a-z]{2}(?:-[a-z]{2})?)?/model/(\d{1,12})(?:[-/]|$)", re.I)


def parse_model_id(raw: str) -> str:
    """Return the numeric model id from a Printables model URL or a bare id.

    Accepts ``https://www.printables.com/model/123456-slug``, locale prefixes
    (``/de/model/...``), query strings and fragments, trailing tabs (``/files``), a missing
    scheme (``printables.com/model/123``) and a bare id (``123456``). Raises
    :class:`PrintablesError` with code ``invalid_url`` for anything else.
    """
    text = raw.strip()
    if not text or len(text) > MAX_INPUT_LENGTH:
        raise _invalid()

    if _BARE_ID.match(text):
        return _normalise(text)

    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower()
    except ValueError as exc:
        raise _invalid() from exc

    if parts.scheme.lower() not in ("http", "https") or host not in _HOSTS:
        raise _invalid()
    match = _MODEL_PATH.match(parts.path)
    if not match:
        raise _invalid()
    return _normalise(match.group(1))


def _normalise(model_id: str) -> str:
    value = int(model_id)
    if value <= 0:
        raise _invalid()
    return str(value)


def _invalid() -> PrintablesError:
    return PrintablesError(
        "invalid_url",
        "Not a Printables model link. Paste a link like "
        "https://www.printables.com/model/123456-name, or the model number.",
    )
